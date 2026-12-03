import importlib.metadata
import re
from decimal import Decimal
from pathlib import Path

import venue
from nautilus_trader.model.currencies import USD
from nautilus_trader.model.enums import AccountType, OmsType
from nautilus_trader.model.identifiers import InstrumentId, Venue
from nautilus_trader.model.objects import Money

MS = 1_000_000
DOCKERFILE = Path(__file__).resolve().parent.parent / "bot-runner" / "Dockerfile"


def test_constants() -> None:
    assert venue.VENUE_NAME == "SIM"
    assert venue.OMS_TYPE == OmsType.NETTING
    assert venue.ACCOUNT_TYPE == AccountType.CASH
    assert venue.STARTING_BALANCE_USD == 100_000
    assert venue.MAKER_FEE == Decimal("0.001")
    assert venue.TAKER_FEE == Decimal("0.001")
    assert venue.BASE_LATENCY_MS == 50
    assert venue.LATENCY_JITTER_MAX_MS == 20
    assert 0 < venue.PROB_FILL_ON_LIMIT < 1


def test_instruments() -> None:
    by_id = {str(i.id): i for i in venue.make_instruments()}
    assert set(by_id) == {"BTC-USD.SIM", "ETH-USD.SIM"}

    btc, eth = by_id["BTC-USD.SIM"], by_id["ETH-USD.SIM"]
    assert (str(btc.base_currency), str(btc.quote_currency)) == ("BTC", "USD")
    assert (str(eth.base_currency), str(eth.quote_currency)) == ("ETH", "USD")
    for instrument in by_id.values():
        assert str(instrument.raw_symbol) == instrument.id.symbol.value
        assert (instrument.price_precision, str(instrument.price_increment)) == (
            2,
            "0.01",
        )
        assert (instrument.size_precision, str(instrument.size_increment)) == (
            8,
            "0.00000001",
        )
        assert instrument.maker_fee == Decimal("0.001")
        assert instrument.taker_fee == Decimal("0.001")


def test_instruments_custom_fees() -> None:
    for instrument in venue.make_instruments(Decimal("0.0002"), Decimal("0.0005")):
        assert instrument.maker_fee == Decimal("0.0002")
        assert instrument.taker_fee == Decimal("0.0005")


def _fill_draws(seed: int) -> list[bool]:
    model = venue.make_fill_model(seed)
    return [model.is_limit_filled() for _ in range(64)]


def test_fill_model_seeded() -> None:
    assert venue.make_fill_model(1).prob_fill_on_limit == venue.PROB_FILL_ON_LIMIT
    assert _fill_draws(7) == _fill_draws(7)
    assert _fill_draws(7) != _fill_draws(8)


def test_latency_model_seeded() -> None:
    lo, hi = 50 * MS, (50 + venue.LATENCY_JITTER_MAX_MS) * MS
    latencies = [venue.make_latency_model(s).base_latency_nanos for s in range(5)]
    assert all(lo <= ns <= hi for ns in latencies)
    assert len(set(latencies)) >= 2
    for seed in range(5):
        assert venue.make_latency_model(seed).base_latency_nanos == latencies[seed]


def test_build_engine() -> None:
    engine = venue.build_engine(1)
    assert Venue("SIM") in engine.list_venues()
    ids = {i.id for i in engine.cache.instruments()}
    assert ids == {
        InstrumentId.from_str("BTC-USD.SIM"),
        InstrumentId.from_str("ETH-USD.SIM"),
    }


def test_starting_balance_is_usd() -> None:
    engine = venue.build_engine(1)
    # The SIM account is only registered once the engine runs; no data is
    # loaded, so this just opens the account with its starting balance.
    engine.run()
    account = engine.cache.account_for_venue(Venue("SIM"))
    assert account.starting_balances() == {USD: Money(100_000, USD)}


def test_dockerfile_pin_matches_host() -> None:
    match = re.search(r"nautilus_trader==([\w.]+)", DOCKERFILE.read_text())
    assert match is not None
    assert match.group(1) == importlib.metadata.version("nautilus_trader")
