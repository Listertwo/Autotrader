import pandas as pd

from broker.base import Broker
from models.order import Order, Fill
from utils.logger import logger


class SimBroker(Broker):
    """
    Backtest broker. An order submitted on bar t fills at the open of that symbol's
    next bar, moved against the order by slippage. Sells fill before buys; within each
    side, orders fill in the order they were submitted (the loop submits buys in
    config-priority order).
    """

    def __init__(self, slippage_bps: float = 0.0):
        self.slippage_bps = slippage_bps
        self._pending: list[Order] = []

    @property
    def pending(self) -> list[Order]:
        return list(self._pending)

    def submit(self, order: Order) -> None:
        if order.side not in ("buy", "sell"):
            raise ValueError(f"unknown order side {order.side!r}")
        if order.type != "market":
            raise ValueError(f"SimBroker only fills market orders, got {order.type!r}")
        self._pending.append(order)

    def fill_price(self, open_price: float, side: str) -> float:
        slip = self.slippage_bps / 10_000
        return open_price * (1 + slip) if side == "buy" else open_price * (1 - slip)

    def process(self, date: pd.Timestamp, bars: dict[str, pd.Series]) -> list[Fill]:
        fillable, still_pending = [], []
        for order in self._pending:
            if order.symbol in bars and order.date < date:
                fillable.append(order)
            else:
                still_pending.append(order)     # no bar for this symbol today: wait for its next one
        self._pending = still_pending

        ordered = [o for o in fillable if o.side == "sell"] + [o for o in fillable if o.side == "buy"]
        return [
            Fill(order=o, date=date, price=self.fill_price(bars[o.symbol]["Open"], o.side))
            for o in ordered
        ]

    def cancel_all(self) -> list[Order]:
        cancelled, self._pending = self._pending, []
        for order in cancelled:
            logger.info("Cancelling unfilled %s %s from %s (%s): no later bar to fill at",
                        order.side, order.symbol, order.date.date(), order.strategy)
        return cancelled