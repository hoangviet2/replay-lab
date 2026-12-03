"""Live Coinbase collector: trades + 1 s book-top snapshots to minute Parquet files.

One websocket to the Coinbase Exchange public feed (no auth) carries two
channels for BTC-USD and ETH-USD: `matches` (every trade) and `ticker` (best
bid/ask with sizes). Files (zstd Parquet, UTC dates and times; SYMBOL is the
Coinbase product id, e.g. BTC-USD):

    <root>/{SYMBOL}/trades/{YYYY-MM-DD}/{HHMM}.parquet   bucketed by ts_recv
    <root>/{SYMBOL}/quotes/{YYYY-MM-DD}/{HHMM}.parquet   bucketed by ts
    <root>/gaps.jsonl                                    one line per outage and stream

trades: symbol Utf8, trade_id Int64, price Decimal(38, 8), qty Decimal(38, 8),
        buyer_is_maker Boolean, ts_trade Int64, ts_recv Int64
quotes: symbol Utf8, ts Int64, bid_price, bid_qty, ask_price, ask_qty
        Decimal(38, 8), update_id Int64 (ticker sequence), ts_recv Int64

All timestamps are integer nanoseconds since the Unix epoch, UTC. ts_trade is
the exchange's match time; ts_recv is when this process received the message.

Why snapshot the book top every second: the book top changes many times a
second. Storing a snapshot on a fixed 1 s grid keeps the files small but still
fine enough for realistic fills (a 30 s grid was too coarse). Each snapshot at
second T holds the latest update received at or before T, so it never contains
information from after T. Caveat: Coinbase sends `ticker` only when a trade
happens, so between trades the stored book top can lag the real one.

Why gaps matter: while the socket is down we miss trades and book changes. A
backtest over that stretch would see a market that looks calmer than it was, so
every outage is written to gaps.jsonl and windows that overlap a gap are never
used for scoring.
"""

import argparse
import asyncio
import contextlib
import json
import logging
import os
import signal
import time
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Protocol

import polars as pl
from websockets.asyncio.client import connect as ws_connect

log = logging.getLogger("collector.live")

SYMBOLS = ("BTC-USD", "ETH-USD")
KINDS = ("trades", "quotes")
FEED_URL = "wss://ws-feed.exchange.coinbase.com"
SUBSCRIBE = json.dumps(
    {"type": "subscribe", "product_ids": SYMBOLS, "channels": ["matches", "ticker"]}
)
# Not data: the subscribe ack, and the one old trade Coinbase replays on
# subscribe (it may predate this connection or duplicate one already stored).
IGNORED_TYPES = ("subscriptions", "last_match")

SEC_NS = 1_000_000_000
MINUTE_NS = 60 * SEC_NS
TICK_S = 1.0
MAX_BACKOFF_S = 60.0

PRICE = pl.Decimal(38, 8)
SCHEMAS: dict[str, dict[str, Any]] = {
    "trades": {
        "symbol": pl.Utf8,
        "trade_id": pl.Int64,
        "price": PRICE,
        "qty": PRICE,
        "buyer_is_maker": pl.Boolean,
        "ts_trade": pl.Int64,
        "ts_recv": pl.Int64,
    },
    "quotes": {
        "symbol": pl.Utf8,
        "ts": pl.Int64,
        "bid_price": PRICE,
        "bid_qty": PRICE,
        "ask_price": PRICE,
        "ask_qty": PRICE,
        "update_id": pl.Int64,
        "ts_recv": pl.Int64,
    },
}
SORT_COL = {"trades": "ts_recv", "quotes": "ts"}

Row = dict[str, Any]


def _dec(value: object) -> Decimal:
    """Parse a decimal string exactly; refuse anything Decimal(38, 8) would round."""
    if not isinstance(value, str):
        raise ValueError(f"expected a decimal string, got {value!r}")
    try:
        d = Decimal(value)
    except InvalidOperation:
        raise ValueError(f"not a decimal: {value!r}") from None
    exp = d.as_tuple().exponent
    if not d.is_finite() or not isinstance(exp, int) or exp < -8:
        raise ValueError(f"more than 8 decimals or not finite: {value!r}")
    return d


def _ts_ns(value: object) -> int:
    """Exact ns from an RFC 3339 UTC time like 2026-12-03T08:45:04.146485Z (no floats)."""
    if not isinstance(value, str) or not value.endswith("Z"):
        raise ValueError(f"expected a UTC time string, got {value!r}")
    whole, _, frac = value[:-1].partition(".")
    if len(frac) > 9 or (frac and not frac.isdigit()):
        raise ValueError(f"bad fractional seconds: {value!r}")
    secs = int(datetime.fromisoformat(whole).replace(tzinfo=UTC).timestamp())
    return secs * SEC_NS + int(frac.ljust(9, "0") or 0)


def _symbol(data: dict[str, Any]) -> str:
    sym = data["product_id"]
    if sym not in SYMBOLS:
        raise ValueError(f"unexpected product {sym!r}")
    return str(sym)


class Collector:
    """Synchronous core: never reads the clock or touches a socket.

    Every method that needs the time takes `now_ns` (or `recv_ns`).
    """

    def __init__(self, root: Path) -> None:
        self.root = root
        self._books: dict[str, Row] = {}  # latest book top per symbol
        self._snap_ns = 0  # last snapshot boundary handled
        self._rows: dict[tuple[str, str, int], list[Row]] = {}
        self._last_msg_ns: int | None = None
        self._gap: tuple[int, str] | None = None  # (start_ns, reason) while down

    def on_message(self, raw: str | bytes, recv_ns: int) -> None:
        self._last_msg_ns = recv_ns
        # Boundaries strictly before this message use the book as it was, so a
        # snapshot at T only reflects updates received at or before T.
        self._snapshot(recv_ns - 1)
        try:
            msg = json.loads(raw)
            kind = msg["type"]
            if kind == "match":
                # Coinbase `side` is the maker's side: "buy" means the buyer
                # was the resting order, i.e. the taker sold (a down-tick).
                if msg["side"] not in ("buy", "sell"):
                    raise ValueError(f"bad side {msg['side']!r}")
                row = {
                    "symbol": _symbol(msg),
                    "trade_id": int(msg["trade_id"]),
                    "price": _dec(msg["price"]),
                    "qty": _dec(msg["size"]),
                    "buyer_is_maker": msg["side"] == "buy",
                    "ts_trade": _ts_ns(msg["time"]),
                    "ts_recv": recv_ns,
                }
                self._add("trades", row, recv_ns)
            elif kind == "ticker":
                symbol = _symbol(msg)
                book = {
                    "bid_price": _dec(msg["best_bid"]),
                    "bid_qty": _dec(msg["best_bid_size"]),
                    "ask_price": _dec(msg["best_ask"]),
                    "ask_qty": _dec(msg["best_ask_size"]),
                    "update_id": int(msg["sequence"]),
                    "ts_recv": recv_ns,
                }
                old = self._books.get(symbol)
                if old is not None and book["update_id"] < old["update_id"]:
                    raise ValueError("out-of-order ticker (older sequence)")
                self._books[symbol] = book
            elif kind not in IGNORED_TYPES:
                raise ValueError(f"unexpected message type {kind!r}")
        except (ValueError, KeyError, TypeError) as e:
            log.warning("skipping bad message %r: %s", raw[:200], e)

    def tick(self, now_ns: int) -> None:
        """Emit snapshots for boundaries <= now_ns and write finished minutes."""
        self._snapshot(now_ns)
        self.flush(now_ns)

    def on_connect(self, now_ns: int) -> None:
        if self._gap is not None:
            self._write_gap(now_ns)
        self._last_msg_ns = None

    def on_disconnect(self, now_ns: int, reason: str) -> None:
        # Stale book tops must never be snapshotted across an outage.
        self._books.clear()
        if self._gap is None:
            start = self._last_msg_ns if self._last_msg_ns is not None else now_ns
            self._gap = (start, reason)

    def close(self, now_ns: int) -> None:
        """Shutdown: close any open gap and write every row still in memory."""
        if self._gap is not None:
            self._write_gap(now_ns)
        self.flush(None)

    def flush(self, now_ns: int | None) -> None:
        """Write minutes that ended at or before now_ns (all minutes if None)."""
        for key in sorted(self._rows):
            symbol, kind, minute = key
            if now_ns is not None and minute + MINUTE_NS > now_ns:
                continue
            self._write(symbol, kind, minute, self._rows[key])
            del self._rows[key]  # only after a successful write

    def _snapshot(self, upto_ns: int) -> None:
        last = upto_ns - upto_ns % SEC_NS
        if not self._books:
            self._snap_ns = max(self._snap_ns, last)
            return
        while self._snap_ns < last:
            self._snap_ns += SEC_NS
            for symbol, book in self._books.items():
                self._add(
                    "quotes",
                    {"symbol": symbol, "ts": self._snap_ns, **book},
                    self._snap_ns,
                )

    def _add(self, kind: str, row: Row, ts: int) -> None:
        key = (row["symbol"], kind, ts - ts % MINUTE_NS)
        self._rows.setdefault(key, []).append(row)

    def _write(self, symbol: str, kind: str, minute: int, rows: list[Row]) -> None:
        dt = datetime.fromtimestamp(minute // SEC_NS, UTC)
        path = self.root / symbol / kind / f"{dt:%Y-%m-%d}" / f"{dt:%H%M}.parquet"
        path.parent.mkdir(parents=True, exist_ok=True)
        df = pl.DataFrame(rows, schema=SCHEMAS[kind])
        if path.exists():  # e.g. restarted within the same minute: keep the old rows
            df = pl.concat([pl.read_parquet(path), df])
        df = df.sort(SORT_COL[kind], maintain_order=True)
        # Dot-prefixed temp file so *.parquet globs never see a half-written file.
        tmp = path.with_name(f".{path.name}.tmp")
        df.write_parquet(tmp, compression="zstd")
        os.replace(tmp, path)

    def _write_gap(self, end_ns: int) -> None:
        assert self._gap is not None
        start, reason = self._gap
        self.root.mkdir(parents=True, exist_ok=True)
        with open(self.root / "gaps.jsonl", "a") as f:
            for symbol in SYMBOLS:
                for kind in KINDS:
                    line = {
                        "symbol": symbol,
                        "kind": kind,
                        "start_ns": start,
                        "end_ns": end_ns,
                        "reason": reason,
                    }
                    f.write(json.dumps(line) + "\n")
        log.warning("gap %d..%d recorded: %s", start, end_ns, reason)
        self._gap = None


class Connection(Protocol):
    async def recv(self) -> str | bytes: ...


@asynccontextmanager
async def connect_coinbase() -> AsyncIterator[Connection]:
    async with ws_connect(FEED_URL) as ws:
        await ws.send(SUBSCRIBE)
        yield ws


async def run(
    core: Collector,
    clock: Callable[[], int] = time.time_ns,
    connect: Callable[[], AbstractAsyncContextManager[Connection]] = connect_coinbase,
    sleep: Callable[[float], Any] = asyncio.sleep,
) -> None:
    """Keep the stream open forever; reconnect with backoff; flush on cancel."""
    delay = 1.0
    try:
        while True:
            try:
                async with connect() as conn:
                    core.on_connect(clock())
                    log.info("connected")
                    delay = 1.0
                    while True:
                        try:
                            raw = await asyncio.wait_for(conn.recv(), TICK_S)
                        except TimeoutError:
                            pass  # quiet market: still tick at least every second
                        else:
                            core.on_message(raw, clock())
                        core.tick(clock())
            except Exception as e:
                reason = f"{type(e).__name__}: {e}"
                core.on_disconnect(clock(), reason)
                log.warning("disconnected (%s); retrying in %.0f s", reason, delay)
            await sleep(delay)
            delay = min(delay * 2, MAX_BACKOFF_S)
    finally:
        core.close(clock())


async def _main(root: Path) -> None:
    task = asyncio.current_task()
    assert task is not None
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, task.cancel)
    with contextlib.suppress(asyncio.CancelledError):
        await run(Collector(root))
    log.info("stopped")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Record Coinbase trades and book tops."
    )
    parser.add_argument("--root", type=Path, default=Path("/data/market"))
    args = parser.parse_args()
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s"
    )
    asyncio.run(_main(args.root))


if __name__ == "__main__":
    main()
