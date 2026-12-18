import pandas as pd

from itertools import groupby

from backtest.benchmark import buy_and_hold
from backtest.portfolio import Portfolio
from backtest.loop import TradingLoop
from risk.allocation import Allocator
from risk.manager import RiskLimits, RiskManager
from risk.riskclass import Risk
from models.results import RunResults
from models.assignment import Assignment
from broker.sim import SimBroker
from data.feed import HistoricalFeed
from utils.logger import logger
from utils.intervals import periods_per_year


class BacktestEngine:
	def __init__(
		self,
		initial_cash: float = 10000,
		commission: float = 0.0,
		slippage_bps: float = 0.0,
		target_risk: float = 0.02,
		min_allocation: float = 0.0,
		max_allocation: float = 0.25,
		max_volatility: float = 0.50,
		target_volatility: float = 0.25,
		risk_limits: RiskLimits | None = None,
		annualize: bool = True,
		trading_periods: int | None = None,
		interval: str = "1d",
		lookback: int | None = None
	):
		
		self.initial_cash = initial_cash
		self.commission = commission
		self.slippage_bps = slippage_bps
		self.risk_limits = risk_limits

		self.allocator = Allocator(target_risk=target_risk, min_allocation=min_allocation, max_allocation=max_allocation, max_volatility=max_volatility, target_volatility=target_volatility)
		self.interval = interval
		self.trading_periods = trading_periods if trading_periods is not None else periods_per_year(interval)
		self.risk = Risk(annualize=annualize, trading_periods=self.trading_periods, lookback=lookback)

	@classmethod
	def from_config(cls, config) -> "BacktestEngine":
		p, r = config.portfolio, config.risk
		return cls(
			initial_cash=p.initial_cash,
			commission=p.commission,
			slippage_bps=p.slippage_bps,
			target_risk=r.target_risk,
			min_allocation=r.min_allocation,
			max_allocation=r.max_allocation,
			max_volatility=r.max_volatility,
			target_volatility=r.target_volatility,
			risk_limits=r.limits,
			lookback=r.lookback,
			interval=config.data.interval
		)

	@staticmethod
	def _budgets(assignments) -> dict[str, float | None]:
		"""Each label's share of equity: summed over merged entries; None if any entry has no budget."""
		budgets: dict[str, float | None] = {}
		for a in assignments:
			if a.label not in budgets:
				budgets[a.label] = a.max_capital
			elif budgets[a.label] is None or a.max_capital is None:
				budgets[a.label] = None
			else:
				budgets[a.label] += a.max_capital
		return budgets

	@staticmethod
	def _first_tradeable(by_symbol, data) -> dict:
	    """
	    The first date each symbol could hold a position: a signal needs `warmup` bars, and fills on the next bar.
	    So with warmup = 31 the earliest fill is bar 31 (counting from 0). Short data falls back to its last bar.
	    """
	    ready = {}
	    for symbol, a in by_symbol.items():
	        index = data[symbol].index
	        ready[symbol] = index[min(a.strategy.warmup, len(index) - 1)]
	    return ready
	
	def _index_assignments(self, assignments, data):
		by_symbol = {}
		rank = {}
		for i, a in enumerate(assignments):
			for j, symbol in enumerate(a.symbols):
				if symbol in by_symbol:
					raise ValueError(f"{symbol} is assigned to more than one strategy")
				if symbol not in data:
					raise ValueError(f"no data for {symbol} ({a.strategy.label})")
				by_symbol[symbol] = a
				rank[symbol] = (i, j)
		return by_symbol, rank

	def run(self, assignments: list[Assignment], data: dict[str, pd.DataFrame]):
		if not isinstance(assignments, list) or not all(isinstance(a, Assignment) for a in assignments):
			raise TypeError("assignments must be a list of Assignment(strategy, list[symbols])")
		if not isinstance(data, dict):
			raise TypeError("data must be a dictionary")
		else:
			for symbol in data:
				if not isinstance(symbol, str):
					raise TypeError(f"symbol {symbol} must be a string")
				if not isinstance(data[symbol], pd.DataFrame):
					raise TypeError(f"The data for data[{symbol}] must be a pandas DataFrame")
		
		logger.info("Starting backtest | strategies=%s | symbols=%s | initial_cash=$%.2f | commission=$%.2f", ", ".join(a.strategy.label for a in assignments), ", ".join(data), self.initial_cash, self.commission)

		by_symbol, rank = self._index_assignments(assignments, data)

		signals = {}
		for symbol, a in by_symbol.items():
			df = data[symbol]
			df, buy, sell = a.strategy.generate_signals(df)
			signals[symbol] = a.strategy.apply_signals(df, buy, sell)
			logger.info("Signals for %s: %d buy, %d sell (%d bars)", symbol, (signals[symbol]["Signal"] == 1).sum(), (signals[symbol]["Signal"] == -1).sum(), len(signals[symbol]))

		feed = HistoricalFeed({symbol: data[symbol] for symbol in by_symbol})
		broker = SimBroker(self.slippage_bps)
		portfolio = Portfolio(self.initial_cash, self.commission)
		budgets = self._budgets(assignments)
		manager = RiskManager(self.risk_limits) if self.risk_limits is not None else None
		loop = TradingLoop(feed, broker, portfolio, self.risk, self.allocator, manager)
		portfolio = loop.run(by_symbol, rank, {symbol: df["Signal"] for symbol, df in signals.items()}, budgets if self.risk_limits is not None else None)

		ready = self._first_tradeable(by_symbol, data)
		benchmark = buy_and_hold(data, list(by_symbol), self.initial_cash, self.commission, self.slippage_bps, start=min(ready.values()))

		symbols_by_label = {}
		for a in assignments:
			symbols_by_label.setdefault(a.label, []).extend(a.symbols)

		strategy_benchmarks = {
			label: buy_and_hold(data, symbols, self.initial_cash * (budgets[label] or 1.0), self.commission, self.slippage_bps, min(ready[s] for s in symbols))
			for label, symbols in symbols_by_label.items()
		}
		
		logger.info("Backtest finished | %d bars | %d trade(s) | final cash=$%.2f", len(portfolio.history), len(portfolio.trades), portfolio.cash)

		return RunResults.from_portfolio(portfolio, benchmark, strategy_benchmarks, budgets, loop.manager.events, self.trading_periods, loop.recorder)
