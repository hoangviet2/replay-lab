# Replay Lab bot template. Copy this file, fill in the handlers, upload it.
#
# Bot rules:
# - Exactly one .py file, at most 200 KB.
# - Keep the class names BotStrategy and BotConfig (one of each).
# - Instruments: BTCUSDT.SIM and ETHUSDT.SIM (spot, our simulated venue).
# - You start with 100,000 USDT. No leverage and no shorting: you can only
#   sell what you hold.
# - At most 2 open orders per instrument, at most 10 orders per second.
# - Allowed imports: math, statistics, collections, dataclasses, datetime,
#   decimal, numpy, pandas, nautilus_trader. Anything else is rejected.
# - No file, socket or process access. The sandbox blocks it anyway.

from decimal import Decimal

from nautilus_trader.config import StrategyConfig
from nautilus_trader.model.data import QuoteTick, TradeTick
from nautilus_trader.model.identifiers import InstrumentId
from nautilus_trader.trading.strategy import Strategy


class BotConfig(StrategyConfig, frozen=True):
    # The runner sets instrument_id. Every other field needs a default.
    instrument_id: InstrumentId
    trade_size: Decimal = Decimal("0.001")


class BotStrategy(Strategy):
    def __init__(self, config: BotConfig) -> None:
        super().__init__(config)
        # Set up your state here (rolling windows, counters, ...).

    def on_start(self) -> None:
        self.subscribe_quote_ticks(self.config.instrument_id)
        self.subscribe_trade_ticks(self.config.instrument_id)

    def on_quote_tick(self, tick: QuoteTick) -> None:
        # Top of book changed: tick.bid_price, tick.ask_price, tick.bid_size,
        # tick.ask_size. Your logic here.
        pass

    def on_trade_tick(self, tick: TradeTick) -> None:
        # A trade printed: tick.price, tick.size, tick.aggressor_side.
        # Your logic here.
        pass

    def on_stop(self) -> None:
        self.cancel_all_orders(self.config.instrument_id)
