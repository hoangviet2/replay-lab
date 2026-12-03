"""The simulated SIM venue every bot trades on.

All venue rules live here as named constants so tests can pin them down and
every run uses the same fees, latency and fill rules (Golden rules 3 and 4).
"""

import random
from decimal import Decimal

from nautilus_trader.backtest.engine import BacktestEngine
from nautilus_trader.backtest.models import FillModel, LatencyModel
from nautilus_trader.model.currencies import BTC, ETH, USD
from nautilus_trader.model.enums import AccountType, OmsType
from nautilus_trader.model.identifiers import InstrumentId, Symbol, Venue
from nautilus_trader.model.instruments import CurrencyPair
from nautilus_trader.model.objects import Money, Price, Quantity

VENUE_NAME = "SIM"
# NETTING: one position per instrument (buys and sells net out), like a spot
# wallet. CASH: you can only spend what you hold, so no leverage.
OMS_TYPE = OmsType.NETTING
ACCOUNT_TYPE = AccountType.CASH
STARTING_BALANCE_USD = 100_000

# Fees as a fraction of order value (0.001 = 10 bps = 0.1%). A maker adds
# liquidity with a resting limit order; a taker removes it by crossing the
# spread (market orders, marketable limits). We charge both the same flat
# rate.
MAKER_FEE = Decimal("0.001")
TAKER_FEE = Decimal("0.001")

# Latency is the delay between a bot sending an order and the venue seeing it.
# The price moves in the meantime, so a strategy that only works with instant
# fills is not a real strategy.
BASE_LATENCY_MS = 50
LATENCY_JITTER_MAX_MS = 20

# A resting limit order whose price is only touched (not crossed) fills with
# this probability. In reality you are in a queue behind other orders at that
# price, so touching your price does not mean you traded. 1.0 would be the
# optimistic "touch = fill" bug.
PROB_FILL_ON_LIMIT = 0.5

# Coinbase Exchange quote_increment (tick = smallest price step) and
# base_increment (step = smallest size step), the same for BTC-USD and ETH-USD:
# https://api.exchange.coinbase.com/products/BTC-USD (and .../ETH-USD).
PRICE_PRECISION = 2
TICK = "0.01"
SIZE_PRECISION = 8
STEP = "0.00000001"


def make_instruments(
    maker_fee: Decimal = MAKER_FEE, taker_fee: Decimal = TAKER_FEE
) -> list[CurrencyPair]:
    venue = Venue(VENUE_NAME)
    # Symbols are Coinbase product ids, as recorded by collector/live.py.
    specs = [("BTC-USD", BTC), ("ETH-USD", ETH)]
    return [
        CurrencyPair(
            instrument_id=InstrumentId(Symbol(symbol), venue),
            raw_symbol=Symbol(symbol),
            base_currency=base,
            quote_currency=USD,
            price_precision=PRICE_PRECISION,
            size_precision=SIZE_PRECISION,
            price_increment=Price.from_str(TICK),
            size_increment=Quantity.from_str(STEP),
            ts_event=0,
            ts_init=0,
            maker_fee=maker_fee,
            taker_fee=taker_fee,
        )
        for symbol, base in specs
    ]


def make_fill_model(seed: int) -> FillModel:
    return FillModel(prob_fill_on_limit=PROB_FILL_ON_LIMIT, random_seed=seed)


def make_latency_model(seed: int) -> LatencyModel:
    # NautilusTrader's LatencyModel is fixed for the whole run, so the jitter is
    # drawn once per run from the seed: same seed, same latency.
    jitter_ms = random.Random(seed).randint(0, LATENCY_JITTER_MAX_MS)
    return LatencyModel(base_latency_nanos=(BASE_LATENCY_MS + jitter_ms) * 1_000_000)


def build_engine(
    seed: int, maker_fee: Decimal = MAKER_FEE, taker_fee: Decimal = TAKER_FEE
) -> BacktestEngine:
    engine = BacktestEngine()
    # No leverage and allow_cash_borrowing stays False: a bot can't sell what
    # it doesn't hold, so no shorting.
    engine.add_venue(
        Venue(VENUE_NAME),
        OMS_TYPE,
        ACCOUNT_TYPE,
        [Money(STARTING_BALANCE_USD, USD)],
        base_currency=None,
        fill_model=make_fill_model(seed),
        latency_model=make_latency_model(seed),
    )
    for instrument in make_instruments(maker_fee, taker_fee):
        engine.add_instrument(instrument)
    return engine
