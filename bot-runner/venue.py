"""The simulated SIM venue every bot trades on.

All venue rules live here as named constants so tests can pin them down and
every run uses the same fees, latency and fill rules (Golden rules 3 and 4).
"""

import random
from decimal import Decimal

from nautilus_trader.backtest.engine import BacktestEngine
from nautilus_trader.backtest.models import FillModel, LatencyModel
from nautilus_trader.model.currencies import BTC, ETH, USDT
from nautilus_trader.model.enums import AccountType, OmsType
from nautilus_trader.model.identifiers import InstrumentId, Symbol, Venue
from nautilus_trader.model.instruments import CurrencyPair
from nautilus_trader.model.objects import Money, Price, Quantity

VENUE_NAME = "SIM"
# NETTING: one position per instrument (buys and sells net out), like a spot
# wallet. CASH: you can only spend what you hold, so no leverage.
OMS_TYPE = OmsType.NETTING
ACCOUNT_TYPE = AccountType.CASH
STARTING_BALANCE_USDT = 100_000

# Fees as a fraction of order value (0.001 = 10 bps = 0.1%). A maker adds
# liquidity with a resting limit order; a taker removes it by crossing the
# spread (market orders, marketable limits). Binance's base tier charges both
# the same.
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

# Binance spot filters: tick = smallest price step, step = smallest size step.
BTCUSDT_PRICE_PRECISION = 2
BTCUSDT_TICK = "0.01"
BTCUSDT_SIZE_PRECISION = 5
BTCUSDT_STEP = "0.00001"
ETHUSDT_PRICE_PRECISION = 2
ETHUSDT_TICK = "0.01"
ETHUSDT_SIZE_PRECISION = 4
ETHUSDT_STEP = "0.0001"


def make_instruments(
    maker_fee: Decimal = MAKER_FEE, taker_fee: Decimal = TAKER_FEE
) -> list[CurrencyPair]:
    venue = Venue(VENUE_NAME)
    specs = [
        (
            "BTCUSDT",
            BTC,
            BTCUSDT_PRICE_PRECISION,
            BTCUSDT_TICK,
            BTCUSDT_SIZE_PRECISION,
            BTCUSDT_STEP,
        ),
        (
            "ETHUSDT",
            ETH,
            ETHUSDT_PRICE_PRECISION,
            ETHUSDT_TICK,
            ETHUSDT_SIZE_PRECISION,
            ETHUSDT_STEP,
        ),
    ]
    return [
        CurrencyPair(
            instrument_id=InstrumentId(Symbol(symbol), venue),
            raw_symbol=Symbol(symbol),
            base_currency=base,
            quote_currency=USDT,
            price_precision=price_precision,
            size_precision=size_precision,
            price_increment=Price.from_str(tick),
            size_increment=Quantity.from_str(step),
            ts_event=0,
            ts_init=0,
            maker_fee=maker_fee,
            taker_fee=taker_fee,
        )
        for symbol, base, price_precision, tick, size_precision, step in specs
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
        [Money(STARTING_BALANCE_USDT, USDT)],
        base_currency=None,
        fill_model=make_fill_model(seed),
        latency_model=make_latency_model(seed),
    )
    for instrument in make_instruments(maker_fee, taker_fee):
        engine.add_instrument(instrument)
    return engine
