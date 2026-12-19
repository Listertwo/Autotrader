import pandas as pd

from backtest.portfolio import Portfolio
from broker.base import Broker
from data.feed import DataFeed
from models.assignment import Assignment
from models.order import Order
from risk.allocation import Allocator
from risk.manager import RiskLimits, RiskManager
from risk.riskclass import Risk
from storage.recorder import RunRecorder

class TradingLoop:
    """
    One bar at a time: fill ealier orders at today's open, value the portfolio at the close,
    then turn today's signals into orders for the next bar. Backtest, paper and live differ
    only in the feed and broker they are given.
    """

    def __init__(self, feed: DataFeed, broker: Broker, portfolio: Portfolio, risk: Risk, allocator: Allocator,
             manager: RiskManager | None = None, recorder: RunRecorder | None = None):
        self.feed = feed
        self.broker = broker
        self.portfolio = portfolio
        self.risk = risk
        self.allocator = allocator
        self.manager = manager or RiskManager(RiskLimits(max_positions=None, max_order_pct=None, max_price_move=None, daily_loss=None, max_drawdown=None, max_errors=None))
        self.recorder = recorder or RunRecorder()

    def _shares(self, symbol: str) -> float:
        return self.portfolio.positions.get(symbol, {}).get("shares", 0)

    def _submit(self, order: Order) -> None:
        self.broker.submit(order)
        self.recorder.on_submit(order)

    @staticmethod
    def _slice(assignment):
        """Share of equity one symbol may use: its strategy's budget split equally, or None (no budget)."""
        if assignment.max_capital is None:
            return None
        return assignment.max_capital / len(assignment.symbols)

    def run(self, by_symbol: dict[str, Assignment], rank: dict[str, tuple[int, int]], signals: dict[str, pd.Series], budgets: dict[str, float | None] | None = None) -> Portfolio:
        budgets = budgets or {}
        last_prices: dict[str, float] = {}
        last_date = None

        for date in self.feed.dates():
            bars = self.feed.bars(date)

            # 1. Fill orders from earlier bars at today's open: sells first, then buys in config order.
            fills = self.broker.process(date, bars)
            for fill in fills:
                if fill.order.side == "sell":
                    shares = self._shares(fill.order.symbol)
                    self.portfolio.sell(fill.order.symbol, date, fill.price)
                    self.recorder.on_fill(fill.order, date, fill.price, shares)

            buy_fills = sorted((f for f in fills if f.order.side =="buy"), key=lambda f: rank[f.order.symbol])
            for fill in buy_fills:
                symbol = fill.order.symbol
                volatility = self.risk.volatility(self.feed.history(symbol, date), date)
                allocation = self.allocator.calculate(volatility, self._slice(by_symbol[symbol]))
                equity = self.portfolio.equity()
                label = fill.order.strategy
                value, reason = self.manager.size_buy(
                    target_value=equity * allocation,
                    fill_price=fill.price,
                    last_close=last_prices.get(symbol),
                    equity=equity,
                    strategy_exposure=self.portfolio.strategy_exposure(label, last_prices),
                    strategy_budget=budgets.get(label),
                )
                self.portfolio.buy(symbol, date, fill.price, allocation, label, value)
                shares = self._shares(symbol)
                if shares > 0:
                    self.recorder.on_fill(fill.order, date, fill.price, shares)
                else:
                    self.recorder.on_reject(fill.order, reason or "nothing to buy (allocation or cash)")

            # 2. Value at the close
            for symbol, bar in bars.items():
                last_prices[symbol] = bar["Close"]
            self.portfolio.snapshot(date, last_prices)
            last_date = date
            self.manager.on_close(date, self.portfolio.equity())

            # 3. Today's signals become orders for the next bar (only orders that can act)
            open_positions = sum(1 for p in self.portfolio.positions.values() if p.get("shares", 0) > 0)
            pending_buys = sum(1 for o in self.broker.pending if o.side == "buy")
            for symbol in sorted(bars, key=lambda s: rank[s]):
                signal = signals[symbol].get(date, 0)
                holding = self.portfolio.positions.get(symbol, {}).get("shares", 0) > 0
                label = by_symbol[symbol].label
                if signal == -1 and holding and self.manager.can_sell()[0]:
                    self._submit(Order(symbol=symbol, side="sell", strategy=label, date=date))
                elif signal == 1 and not holding:
                    allowed, _ = self.manager.can_open(open_positions, pending_buys)
                    if allowed:
                        self._submit(Order(symbol=symbol, side="buy", strategy=label, date=date))
                        pending_buys += 1

        for order in self.broker.cancel_all():
            self.recorder.on_cancel(order)
        if last_date is not None:
            self.portfolio.close(last_date, last_prices)

        return self.portfolio
