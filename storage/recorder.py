from __future__ import annotations
from dataclasses import dataclass

import pandas as pd

from models.order import Order

# What can happen to an order after it is submitted
PENDING, FILLED, REJECTED, CANCELLED = "pending", "filled", "rejected", "cancelled"


@dataclass
class OrderRecord:
    id: int
    date: pd.Timestamp
    symbol: str
    side: str
    strategy: str
    type: str
    status: str = PENDING
    reason: str | None = None


@dataclass
class FillRecord:
    order_id: int
    date: pd.Timestamp
    price: float
    shares: float


class RunRecorder:
    def __init__(self):
        self.orders: list[OrderRecord] = []
        self.fills: list[FillRecord] = []
        self._by_order: dict[int, OrderRecord] = {}

    def _record_for(self, order: Order) -> OrderRecord:
        return self._by_order[id(order)]

    def on_submit(self, order: Order) -> int:
        """A new order went to the broker. Returns the id it is stored under."""
        record = OrderRecord(
            id=len(self.orders) + 1,
            date=order.date,
            symbol=order.symbol,
            side=order.side,
            strategy=order.strategy,
            type=order.type,
        )
        self.orders.append(record)
        self._by_order[id(order)] = record
        return record.id

    def on_fill(self, order: Order, date: pd.Timestamp, price: float, shares: float) -> None:
        """The broker filled the order and the portfolio traded `shares` at `price`."""
        record = self._record_for(order)
        record.status = FILLED
        self.fills.append(FillRecord(order_id=record.id, date=date, price=price, shares=shares))

    def on_reject(self, order: Order, reason: str) -> None:
        """The broker filled the order, but nothing was traded (the RiskManager or the cash left said no)."""
        record = self._record_for(order)
        record.status = REJECTED
        record.reason = reason

    def on_cancel(self, order: Order, reason: str = "no later bar to fill at") -> None:
        """The order never filled (still pending at the end of the data, or the kill switch)."""
        record = self._record_for(order)
        record.status = CANCELLED
        record.reason = reason
