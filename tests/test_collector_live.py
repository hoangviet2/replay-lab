import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from decimal import Decimal
from pathlib import Path
from typing import Any

import polars as pl
import pyarrow.parquet as pq  # type: ignore[import-untyped]
import pytest

from collector.live import MINUTE_NS, SCHEMAS, SEC_NS, Collector, _ts_ns, run

T0 = 1_735_732_800 * SEC_NS  # 2025-01-01 12:00:00 UTC
MS = 1_000_000


def trade(
    sym: str,
    tid: int,
    price: str = "97123.45",
    qty: str = "0.00100000",
    **extra: str,
) -> str:
    msg = {
        "type": "match",
        "trade_id": tid,
        "maker_order_id": "a",
        "taker_order_id": "b",
        "side": "buy",
        "size": qty,
        "price": price,
        "product_id": sym,
        "sequence": 1,
        "time": "2025-01-01T12:00:00.120456Z",
    }
    return json.dumps(msg | extra)


def book(sym: str, seq: int, bid: str = "100.00", ask: str = "100.01") -> str:
    msg = {
        "type": "ticker",
        "sequence": seq,
        "product_id": sym,
        "price": bid,
        "best_bid": bid,
        "best_bid_size": "1.5",
        "best_ask": ask,
        "best_ask_size": "2.25",
        "side": "sell",
        "time": "2025-01-01T12:00:00.120456Z",
        "trade_id": 1,
        "last_size": "0.1",
    }
    return json.dumps(msg)


def read(root: Path, sym: str, kind: str, hhmm: str) -> pl.DataFrame:
    return pl.read_parquet(root / sym / kind / "2025-01-01" / f"{hhmm}.parquet")


def test_trade_row_types_values_and_zstd(tmp_path: Path) -> None:
    c = Collector(tmp_path)
    recv = T0 + 500 * MS
    c.on_message(trade("BTC-USD", 42), recv)
    c.flush(T0 + MINUTE_NS)

    path = tmp_path / "BTC-USD" / "trades" / "2025-01-01" / "1200.parquet"
    df = pl.read_parquet(path)
    assert df.schema == pl.Schema(SCHEMAS["trades"])
    assert df.rows(named=True) == [
        {
            "symbol": "BTC-USD",
            "trade_id": 42,
            "price": Decimal("97123.45"),
            "qty": Decimal("0.00100000"),
            "buyer_is_maker": True,
            "ts_trade": T0 + 120_456_000,
            "ts_recv": recv,
        }
    ]
    meta = pq.ParquetFile(path).metadata.row_group(0)
    assert all(meta.column(i).compression == "ZSTD" for i in range(meta.num_columns))
    assert [p.name for p in path.parent.iterdir()] == ["1200.parquet"]
    assert _ts_ns("2025-01-01T12:00:00.123456789Z") == T0 + 123_456_789


def test_quotes_one_row_per_second_with_latest_book(tmp_path: Path) -> None:
    c = Collector(tmp_path)
    c.on_message(book("BTC-USD", 1, bid="100.00"), T0 - 500 * MS)
    c.on_message(book("ETH-USD", 1, bid="3000.00"), T0 - 400 * MS)
    for i in range(61):
        now = T0 + i * SEC_NS
        if i == 10:
            # Arrives between the ticks at 10 s and 11 s.
            c.on_message(book("BTC-USD", 2, bid="101.00"), T0 + 10_500 * MS)
        if i == 20:
            # Arrives exactly on the 20 s boundary: that snapshot must include it.
            c.on_message(book("ETH-USD", 2, bid="3001.00"), now)
        if i == 30:
            # An older ticker sequence arriving late must not replace the book.
            c.on_message(book("BTC-USD", 1, bid="99.00"), T0 + 30_500 * MS)
        c.tick(now)

    btc = read(tmp_path, "BTC-USD", "quotes", "1200")
    eth = read(tmp_path, "ETH-USD", "quotes", "1200")
    for df in (btc, eth):
        assert df.schema == pl.Schema(SCHEMAS["quotes"])
        assert df["ts"].to_list() == [T0 + i * SEC_NS for i in range(60)]
        assert all(ts % SEC_NS == 0 for ts in df["ts"])
        assert (df["ts_recv"] <= df["ts"]).all()
    assert btc["update_id"].to_list() == [1] * 11 + [2] * 49
    assert btc["bid_price"][10] == Decimal("100.00")
    assert btc["bid_price"][11] == Decimal("101.00")
    assert eth["update_id"].to_list() == [1] * 20 + [2] * 40
    assert eth["bid_price"][20] == Decimal("3001.00")
    assert not (
        tmp_path / "BTC-USD" / "quotes" / "2025-01-01" / "1159.parquet"
    ).exists()


def test_trades_split_on_minute_boundary_and_sorted(tmp_path: Path) -> None:
    c = Collector(tmp_path)
    c.on_message(trade("BTC-USD", 1), T0 + 30 * SEC_NS)
    c.on_message(trade("BTC-USD", 2), T0 + MINUTE_NS - MS // 1000)  # 12:00:59.999999999
    c.on_message(trade("BTC-USD", 3), T0 + MINUTE_NS)  # 12:01:00.000
    c.on_message(trade("BTC-USD", 4, side="sell"), T0 + MINUTE_NS + SEC_NS)
    c.flush(T0 + 2 * MINUTE_NS)

    first = read(tmp_path, "BTC-USD", "trades", "1200")
    second = read(tmp_path, "BTC-USD", "trades", "1201")
    assert first["trade_id"].to_list() == [1, 2]
    assert second["trade_id"].to_list() == [3, 4]
    assert second["buyer_is_maker"].to_list() == [True, False]
    for df in (first, second):
        assert df["ts_recv"].is_sorted()


def test_flush_merges_with_existing_file(tmp_path: Path) -> None:
    old = Collector(tmp_path)
    old.on_message(trade("BTC-USD", 2), T0 + 20 * SEC_NS)
    old.on_message(trade("BTC-USD", 4), T0 + 40 * SEC_NS)
    old.close(T0 + 45 * SEC_NS)

    new = Collector(tmp_path)  # e.g. restarted within the same minute
    new.on_message(trade("BTC-USD", 1), T0 + 10 * SEC_NS)
    new.on_message(trade("BTC-USD", 3), T0 + 30 * SEC_NS)
    new.flush(T0 + MINUTE_NS)

    df = read(tmp_path, "BTC-USD", "trades", "1200")
    assert df["trade_id"].to_list() == [1, 2, 3, 4]
    assert df["ts_recv"].is_sorted()
    assert not [p for p in (tmp_path / "BTC-USD").rglob(".*")]


def test_bad_messages_are_skipped(tmp_path: Path) -> None:
    c = Collector(tmp_path)
    c.on_message("not json", T0)
    c.on_message(json.dumps({"type": "match"}), T0)
    c.on_message(json.dumps({"type": "error", "message": "Failed to subscribe"}), T0)
    c.on_message(json.dumps({"type": "subscriptions", "channels": []}), T0)
    c.on_message(trade("BTC-USD", 9, type="last_match"), T0)
    c.on_message(trade("BTC-USD", 4, side="up"), T0)
    c.on_message(trade("BTC-USD", 5, time="2025-01-01 12:00:00"), T0)
    c.on_message(trade("BTC-USD", 1, price="97123.450000001"), T0)
    c.on_message(trade("BTC-USD", 2, qty="abc"), T0)
    c.on_message(trade("DOGE-USD", 3), T0)
    c.on_message(book("BTC-USD", 1, bid="1.123456789"), T0)
    c.tick(T0 + 5 * SEC_NS)
    c.close(T0 + MINUTE_NS)
    assert not tmp_path.exists() or not any(tmp_path.iterdir())


class FakeExchange:
    """Scripted connections; every step sets the fake clock before it happens."""

    def __init__(self, script: list[Any]) -> None:
        self.now = 0
        self.script = script
        self.idle = asyncio.Event()
        self.sleeps: list[float] = []

    def clock(self) -> int:
        return self.now

    async def sleep(self, delay: float) -> None:
        self.sleeps.append(delay)

    def connect(self) -> Any:
        @asynccontextmanager
        async def conn() -> AsyncIterator[Any]:
            kind, t, value = self.script.pop(0)
            self.now = t
            if kind == "fail":
                raise OSError(value)
            yield _Conn(self, value)

        return conn()


class _Conn:
    def __init__(self, ex: FakeExchange, events: list[tuple[int, Any]]) -> None:
        self.ex, self.events = ex, list(events)

    async def recv(self) -> str:
        if not self.events:
            self.ex.idle.set()
            await asyncio.Event().wait()
        t, value = self.events.pop(0)
        self.ex.now = t
        if isinstance(value, Exception):
            raise value
        return str(value)


def s(seconds: float) -> int:
    return T0 + int(seconds * SEC_NS)


def test_runner_reconnects_records_gaps_and_flushes_on_cancel(tmp_path: Path) -> None:
    ex = FakeExchange(
        [
            (
                "ok",
                s(0.1),
                [
                    (s(0.2), book("BTC-USD", 1)),
                    (s(0.3), book("ETH-USD", 1)),
                    (s(1.5), trade("BTC-USD", 1)),
                    (s(2.7), ConnectionError("boom")),
                ],
            ),
            ("fail", s(5), "refused 1"),
            ("fail", s(8), "refused 2"),
            (
                "ok",
                s(20),
                [
                    (s(20.4), book("BTC-USD", 2)),
                    (s(21.2), trade("ETH-USD", 2)),
                    (s(22.5), book("ETH-USD", 2)),
                    (s(23.4), trade("BTC-USD", 3)),
                    (s(24.0), ConnectionError("again")),
                ],
            ),
            ("ok", s(30), [(s(30.5), trade("BTC-USD", 4))]),
        ]
    )

    async def main() -> None:
        task = asyncio.create_task(
            run(Collector(tmp_path), ex.clock, ex.connect, ex.sleep)
        )
        await ex.idle.wait()
        ex.now = s(31)
        # Nothing for the current minute is on disk until shutdown.
        assert not (tmp_path / "BTC-USD").exists()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(main())

    # Backoff: 1, 2, 4 while failing; reset to 1 after the successful reconnect.
    assert ex.sleeps == [1.0, 2.0, 4.0, 1.0]

    gaps = [
        json.loads(line) for line in (tmp_path / "gaps.jsonl").read_text().splitlines()
    ]
    streams = [
        (sym, kind) for sym in ("BTC-USD", "ETH-USD") for kind in ("trades", "quotes")
    ]
    assert [(g["symbol"], g["kind"]) for g in gaps] == streams * 2
    assert all((g["start_ns"], g["end_ns"]) == (s(1.5), s(20)) for g in gaps[:4])
    assert all(g["reason"] == "ConnectionError: boom" for g in gaps[:4])
    assert all((g["start_ns"], g["end_ns"]) == (s(23.4), s(30)) for g in gaps[4:])
    assert all(g["reason"] == "ConnectionError: again" for g in gaps[4:])

    # Partial minute was flushed on cancel, including post-reconnect trades.
    btc_trades = read(tmp_path, "BTC-USD", "trades", "1200")
    assert btc_trades["trade_id"].to_list() == [1, 3, 4]
    assert read(tmp_path, "ETH-USD", "trades", "1200")["trade_id"].to_list() == [2]

    btc_q = read(tmp_path, "BTC-USD", "quotes", "1200")
    eth_q = read(tmp_path, "ETH-USD", "quotes", "1200")
    outages = [(s(1.5), s(20)), (s(23.4), s(30))]
    for df in (btc_q, eth_q):
        assert not any(a <= ts <= b for ts in df["ts"] for a, b in outages)
    # Before the first drop both symbols had a book; afterwards only fresh books count.
    assert btc_q.select("ts", "update_id").rows() == [
        (s(1), 1),
        (s(21), 2),
        (s(22), 2),
        (s(23), 2),
    ]
    assert eth_q.select("ts", "update_id").rows() == [(s(1), 1), (s(23), 2)]


def test_cancel_flushes_partial_minute(tmp_path: Path) -> None:
    ex = FakeExchange([("ok", s(1), [(s(2), trade("ETH-USD", 9))])])

    async def main() -> None:
        task = asyncio.create_task(
            run(Collector(tmp_path), ex.clock, ex.connect, ex.sleep)
        )
        await ex.idle.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(main())
    assert read(tmp_path, "ETH-USD", "trades", "1200")["trade_id"].to_list() == [9]
    assert not (tmp_path / "gaps.jsonl").exists()
