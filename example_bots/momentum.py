# Long-only momentum bot, built from templates/bot_template.py.
#
# Momentum bets that a move continues: when the last trade price is clearly
# above its recent average, buy; when it drops back below the average, sell
# back to flat. It holds at most one position and one open order.

import statistics
from collections import deque
from decimal import Decimal

from nautilus_trader.config import StrategyConfig
from nautilus_trader.model.data import TradeTick
from nautilus_trader.model.enums import OrderSide
from nautilus_trader.model.identifiers import InstrumentId
from nautilus_trader.trading.strategy import Strategy


class BotConfig(StrategyConfig, frozen=True):
    instrument_id: InstrumentId
    trade_size: Decimal = Decimal("0.01")
    # Number of recent trade prices in the rolling mean.
    window: int = 200
    # Buy when price is this fraction above the mean (0.0005 = 5 bps).
    threshold: float = 0.0005


class BotStrategy(Strategy):
    def __init__(self, config: BotConfig) -> None:
        super().__init__(config)
        self.prices: deque[float] = deque(maxlen=config.window)

    def on_start(self) -> None:
        self.instrument = self.cache.instrument(self.config.instrument_id)
        self.subscribe_trade_ticks(self.config.instrument_id)

    def on_trade_tick(self, tick: TradeTick) -> None:
        price = float(tick.price)
        self.prices.append(price)
        if len(self.prices) < self.config.window:
            return
        instrument_id = self.config.instrument_id
        # Wait until the previous order is done (including one still in flight
        # to the venue), so there is never more than one open order.
        if self.cache.orders_open(instrument_id=instrument_id):
            return
        if self.cache.orders_inflight(instrument_id=instrument_id):
            return

        mean = statistics.fmean(self.prices)
        held = self.portfolio.net_position(instrument_id)
        if held == 0 and price > mean * (1 + self.config.threshold):
            self.submit_order(
                self.order_factory.market(
                    instrument_id=instrument_id,
                    order_side=OrderSide.BUY,
                    quantity=self.instrument.make_qty(self.config.trade_size),
                )
            )
        elif held > 0 and price < mean:
            # Sell exactly what we hold: never more, so never short.
            self.submit_order(
                self.order_factory.market(
                    instrument_id=instrument_id,
                    order_side=OrderSide.SELL,
                    quantity=self.instrument.make_qty(held),
                )
            )

    def on_stop(self) -> None:
        self.cancel_all_orders(self.config.instrument_id)
