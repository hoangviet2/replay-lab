"""Live Binance collector: trades + 1 s book-top snapshots to minute Parquet files.

One websocket carries four streams: BTCUSDT and ETHUSDT, each `@trade` and
`@bookTicker`. Files (zstd Parquet, UTC dates and times):

    <root>/{SYMBOL}/trades/{YYYY-MM-DD}/{HHMM}.parquet   bucketed by ts_recv
    <root>/{SYMBOL}/quotes/{YYYY-MM-DD}/{HHMM}.parquet   bucketed by ts
    <root>/gaps.jsonl                                    one line per outage and stream

trades: symbol Utf8, trade_id Int64, price Decimal(38, 8), qty Decimal(38, 8),
        buyer_is_maker Boolean, ts_trade Int64, ts_event Int64, ts_recv Int64
quotes: symbol Utf8, ts Int64, bid_price, bid_qty, ask_price, ask_qty
        Decimal(38, 8), update_id Int64, ts_recv Int64

All timestamps are integer nanoseconds since the Unix epoch, UTC.

Why snapshot the book top every second: `@bookTicker` fires on every change
of the best bid/ask, often hundreds of times a second. Storing a snapshot on a
fixed 1 s grid keeps the files small but still fine enough for realistic fills
(a 30 s grid was too coarse). Each snapshot at second T holds the latest update
received at or before T, so it never contains information from after T.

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
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Protocol

import polars as pl
from websockets.asyncio.client import connect as ws_connect

log = logging.getLogger("collector.live")

SYMBOLS = ("BTCUSDT", "ETHUSDT")
KINDS = ("trades", "quotes")
STREAM_URL = "wss://stream.binance.com:9443/stream?streams=" + "/".join(
    f"{s.lower()}@{k}" for s in SYMBOLS for k in ("trade", "bookTicker")
)

SEC_NS = 1_000_000_000
MINUTE_NS = 60 * SEC_NS
MS_NS = 1_000_000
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
        "ts_event": pl.Int64,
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
    """Parse a Binance decimal string exactly; refuse anything Decimal(38, 8) would round."""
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


def _symbol(data: dict[str, Any]) -> str:
    sym = data["s"]
    if sym not in SYMBOLS:
        raise ValueError(f"unexpected symbol {sym!r}")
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
            stream, data = msg["stream"], msg["data"]
            if stream.endswith("@trade"):
                if not isinstance(data["m"], bool):
                    raise ValueError(f"bad buyer_is_maker {data['m']!r}")
                row = {
                    "symbol": _symbol(data),
                    "trade_id": int(data["t"]),
                    "price": _dec(data["p"]),
                    "qty": _dec(data["q"]),
                    "buyer_is_maker": data["m"],
                    "ts_trade": int(data["T"]) * MS_NS,
                    "ts_event": int(data["E"]) * MS_NS,
                    "ts_recv": recv_ns,
                }
                self._add("trades", row, recv_ns)
            elif stream.endswith("@bookTicker"):
                self._books[_symbol(data)] = {
                    "bid_price": _dec(data["b"]),
                    "bid_qty": _dec(data["B"]),
                    "ask_price": _dec(data["a"]),
                    "ask_qty": _dec(data["A"]),
                    "update_id": int(data["u"]),
                    "ts_recv": recv_ns,
                }
            else:
                raise ValueError(f"unknown stream {stream!r}")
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


def connect_binance() -> AbstractAsyncContextManager[Connection]:
    return ws_connect(STREAM_URL)


async def run(
    core: Collector,
    clock: Callable[[], int] = time.time_ns,
    connect: Callable[[], AbstractAsyncContextManager[Connection]] = connect_binance,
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
    parser = argparse.ArgumentParser(description="Record Binance trades and book tops.")
    parser.add_argument("--root", type=Path, default=Path("/data/market"))
    args = parser.parse_args()
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s"
    )
    asyncio.run(_main(args.root))


if __name__ == "__main__":
    main()
