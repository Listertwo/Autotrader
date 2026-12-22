from __future__ import annotations
from dataclasses import dataclass, field
import math

import pandas as pd

from backtest.benchmark import Benchmark
from models.trade import Trade
from models.trade_stats import TradeStats
from backtest.portfolio import Portfolio

def _number(value) -> float | None:
	"""A plain float for JSON, or None when there's no number (None, NaN, or infinite like a profit factor with no losses)."""
	if value is None:
		return None
	value = float(value)
	return value if math.isfinite(value) else None

@dataclass
class RunResults:
	@classmethod
	def from_portfolio(
		cls,
		portfolio: Portfolio,
		benchmark: Benchmark | None = None,
		strategy_benchmarks: dict[str, Benchmark] | None = None,
		budgets: dict[str, float | None] | None = None,
		risk_events: list | None = None,
		trading_periods: int = 252,
		recorder = None
	) -> RunResults:
		
		trades = portfolio.trades
		cash = portfolio.cash
		returns = pd.Series(portfolio.returns())

		grouped: dict[str, list[Trade]] = {}
		for trade in portfolio.trades:
			grouped.setdefault(trade.strategy, []).append(trade)

		pnl_curves = {label: cls.calculate_pnl_curve(portfolio, label) for label in grouped}

		symbol_pnl_curves = {
			(label, symbol): cls.calculate_pnl_curve(portfolio, label, symbol)
			for label, label_trades in grouped.items()
			for symbol in dict.fromkeys(t.symbol for t in label_trades)   # each symbol once, in the order it first traded
		}
		
		sharpe_ratio, sharpe_rating = cls.calculate_sharpe(returns, trading_periods)
		
		return cls(
			initial_cash = portfolio.initial_cash,
			final_cash = cash,
			stats = TradeStats.from_trades(portfolio.trades),
			by_strategy = {label: TradeStats.from_trades(trades) for label, trades in grouped.items()},
			pnl_curves = pnl_curves,
			symbol_pnl_curves = symbol_pnl_curves,
			pnl_drawdowns = {label: cls.calculate_pnl_drawdown(c) for label, c in pnl_curves.items()},
			cagr = cls.calculate_cagr(portfolio),
			volatility = cls.calculate_volatility(returns, trading_periods),
			sharpe_ratio = sharpe_ratio,
			sharpe_rating = sharpe_rating,
			sortino_ratio = cls.calculate_sortino(returns, trading_periods),
			drawdown = portfolio.drawdowns(),
			max_drawdown = portfolio.max_drawdown(),
			calmar_ratio = cls.calculate_calmar(portfolio),
			exposure = cls.calculate_exposure(portfolio),
			recovery = cls.calculate_recovery(portfolio),
			benchmark = benchmark,
			strategy_benchmarks = strategy_benchmarks or {},
			budgets = budgets or {},
			risk_events = list(risk_events or []),
			trading_periods = trading_periods,
			history = list(portfolio.history),
			orders = list(recorder.orders) if recorder else [],
			fills = list(recorder.fills) if recorder else []
		)

	@staticmethod
	def calculate_cagr(portfolio: Portfolio) -> float:
		if len(portfolio.history) < 2 or portfolio.initial_cash <= 0:
			return 0.0

		first_date = portfolio.history[0].date
		last_date = portfolio.history[-1].date
		years = (last_date - first_date).days / 365.25

		if years <= 0:
			return 0.0
		
		return (portfolio.final_equity() / portfolio.initial_cash) ** (1/years) - 1

	@staticmethod
	def calculate_volatility(returns: pd.Series, trading_periods: int = 252) -> float:
		if len(returns) < 2:
			return 0.0

		std = returns.std()

		return 0.0 if pd.isna(std) else std * (trading_periods ** 0.5)

	@staticmethod
	def calculate_sharpe(returns: pd.Series, trading_periods: int = 252) -> tuple[float, str]:
		trading_sqrt = trading_periods ** 0.5
		
		if len(returns) < 2 or pd.isna(returns.std()) or returns.std() == 0:
			return 0.0, "N/A"

		ratio = trading_sqrt * returns.mean() / (returns.std())

		if ratio < 1:
			rating = "Mediocre"
		elif ratio < 2:
			rating = "Good"
		elif ratio < 3:
			rating = "Excellent"
		else:
			rating = "Exceptional"
		
		return ratio, rating

	@staticmethod
	def calculate_sortino(returns: pd.Series, trading_periods: int = 252) -> float:
		trading_sqrt = trading_periods ** 0.5

		if len(returns) < 2:
			return 0.0

		downside_deviation = (returns.clip(upper=0) ** 2).mean() ** 0.5

		if downside_deviation == 0:
			return 0.0

		return trading_sqrt * (returns.mean() / downside_deviation)

	@staticmethod
	def calculate_calmar(portfolio: Portfolio) -> float:
		cagr = RunResults.calculate_cagr(portfolio)

		max_drawdown = abs(portfolio.max_drawdown())

		if max_drawdown == 0:
			return 0.0

		return cagr / max_drawdown

	@staticmethod
	def calculate_exposure(portfolio: Portfolio) -> float:
		"""Average share of equity invested in positions across all snapshots."""
		if not portfolio.history:
			return 0.0

		deployed = [
			snapshot.market_value / snapshot.equity
			for snapshot in portfolio.history
			if snapshot.equity > 0
		]

		return sum(deployed) / len(deployed) if deployed else 0.0

	@staticmethod
	def calculate_recovery(portfolio: Portfolio) -> float:
		max_drawdown = abs(portfolio.max_drawdown())

		if max_drawdown == 0 or portfolio.initial_cash <= 0:
			return 0.0

		net_return = portfolio.final_equity() / portfolio.initial_cash - 1

		return net_return / max_drawdown

	@staticmethod
	def calculate_pnl_curve(portfolio: Portfolio, label: str, symbol: str | None = None) -> pd.Series:
		"""Profit so far, bar by bar, for one strategy, or for one symbol within it: closed trades plus open positions."""
		trades = [t for t in portfolio.trades if t.strategy == label and (symbol is None or t.symbol == symbol)]
		dates, values = [], []

		for snap in portfolio.history:
			open_positions = {
				sym: pos for sym, pos in snap.positions.items()
				if pos.get("strategy") == label and pos.get("shares", 0) > 0 and (symbol is None or sym == symbol)
			}
			still_open = {(sym, pos["entry_date"]) for sym, pos in open_positions.items()}

			realised = sum(
				t.profit for t in trades
				if t.exit_date <= snap.date and (t.symbol, t.entry_date) not in still_open
			)
			unrealised = sum(
				pos["shares"] * snap.prices[sym] - (pos["shares"] * pos["entry_price"] + pos.get("purchase_fee", 0))
				for sym, pos in open_positions.items()
			)

			dates.append(snap.date)
			values.append(realised + unrealised)

		return pd.Series(values, index=dates, dtype=float)

	@staticmethod
	def calculate_pnl_drawdown(curve: pd.Series) -> float:
		if curve.empty:
			return 0.0
		peak = curve.cummax().clip(lower=0)
		return float((curve - peak).min())

	def __str__(self) -> str:
		s = self.stats
		
		return (
			f"\n"
			f"{'=' * 60}\n"
			f"BACKTEST RESULTS\n"
			f"{'=' * 60}\n"
			f"Initial Cash:      ${self.initial_cash:,.2f}\n"
			f"Final Cash:        ${self.final_cash:,.2f}\n"
			f"Net Profit:        ${s.total_return:,.2f}\n"
			f"Average Trade:     ${s.average_return:,.2f}\n"
			f"\n"
			f"Trades:            {s.trade_count}\n"
			f"Wins:              {s.wins}\n"
			f"Losses:            {s.losses}\n"
			f"Win Rate:          {s.win_rate:.2%}\n"
			f"\n"
			f"Largest Win:       ${s.largest_win:,.2f}\n"
			f"Largest Loss:      ${s.largest_loss:,.2f}\n"
			f"Average Win:       ${s.average_win:,.2f}\n"
			f"Average Loss:      ${s.average_loss:,.2f}\n"
			f"\n"
			f"Profit Factor:     {s.profit_factor:.2f}, {s.profit_rating}\n"
			f"Sharpe Ratio:      {self.sharpe_ratio:.2f}, {self.sharpe_rating}\n"
			f"Sortino Ratio:     {self.sortino_ratio:.2f}\n"
			f"Calmar Ratio:      {self.calmar_ratio:.2f}\n"
			f"\n"
			f"CAGR:              {self.cagr:.2%}\n"
			f"Volatility:        {self.volatility:.2%}\n"
			f"Max Drawdown:      {self.max_drawdown:.2%}\n"
			f"Exposure:          {self.exposure:.2%}\n"
			f"Recovery Factor:   {self.recovery:.2f}\n"
			f"\n"
			f"Buy and Hold:      {self.benchmark_line()}\n"
			f"{'=' * 60}\n"
			f"BY STRATEGY\n"
			f"{self.strategy_table()}\n"
			f"{self.risk_summary()}\n"
			f"{'=' * 60}"
		)

	def strategy_table(self) -> str:
		header = f"{'Strategy':<32}{'Trades':>7}{'Win %':>8}{'Net P&L':>13}{'Budget':>8}{'PF':>7}{'Expect.':>10}{'Max DD $':>11}{'B&H %':>10}"
		rows = [header, "-" * len(header)]
		for label, s in self.by_strategy.items():
			b = self.strategy_benchmarks.get(label)
			bh = f"{b.total_return:>10.2%}" if b else f"{'n/a':>10}"
			bu = self.budget_return(label)
			bud = f"{bu:>8.1%}" if bu is not None else f"{'n/a':>8}"
			rows.append(f"{label:<32}{s.trade_count:>7}{s.win_rate:>8.1%}{s.total_return:>13,.2f}{bud}"
						f"{s.profit_factor:>7.2f}{s.expectancy:>10,.2f}{self.pnl_drawdowns.get(label, 0.0):>11,.2f}{bh}")
		return "\n".join(rows)
	
	def benchmark_line(self) -> str:
		if self.benchmark is None:
			return ""
		b = self.benchmark
		return f"{b.total_return:.2%} | CAGR {b.cagr:.2%} | Max DD {b.max_drawdown:.2%}"

	def budget_return(self, label: str) -> float | None:
		budget = self.budgets.get(label)
		if not budget or label not in self.by_strategy:
			return None
		return self.by_strategy[label].total_return / (budget * self.initial_cash)

	def risk_summary(self, show: int = 10) -> str:
		if not self.risk_events:
			return ""
		counts: dict[str, int] = {}
		for _, limit, _ in self.risk_events:
			kind = limit.split(" ")[0] if limit.startswith(("daily", "max", "order")) else limit
			counts[kind] = counts.get(kind, 0) + 1
		lines = [f"{'=' * 60}", f"RISK EVENTS ({len(self.risk_events)}): " + ", ".join(f"{k} {n}" for k, n in counts.items())]
		for date, limit, what in self.risk_events[-show:]:
			day = date.date() if date is not None else "-"
			lines.append(f"  {day}  {limit}: {what}")
		return "\n".join(lines) + "\n"

	def summary(self) -> dict:
		"""Headline numbers as plain JSON values: what the run list, the Dashboard and the API show."""
		s = self.stats
		b = self.benchmark
		final_equity = self.history[-1].equity if self.history else self.final_cash
		return {
			"total_return": _number(final_equity / self.initial_cash - 1),
			"net_profit": _number(s.total_return),
			"cagr": _number(self.cagr),
			"volatility": _number(self.volatility),
			"sharpe_ratio": _number(self.sharpe_ratio),
			"sharpe_rating": self.sharpe_rating,
			"sortino_ratio": _number(self.sortino_ratio),
			"calmar_ratio": _number(self.calmar_ratio),
			"max_drawdown": _number(self.max_drawdown),
			"exposure": _number(self.exposure),
			"recovery": _number(self.recovery),
			"trades": s.trade_count,
			"win_rate": _number(s.win_rate),
			"profit_factor": _number(s.profit_factor),
			"expectancy": _number(s.expectancy),
			"benchmark_return": _number(b.total_return) if b else None,
			"benchmark_cagr": _number(b.cagr) if b else None,
			"benchmark_max_drawdown": _number(b.max_drawdown) if b else None,
			"risk_events": len(self.risk_events),
			"by_strategy": {
				label: {
					"trades": st.trade_count,
					"win_rate": _number(st.win_rate),
					"net_profit": _number(st.total_return),
					"budget_return": _number(self.budget_return(label)),
					"profit_factor": _number(st.profit_factor),
					"max_drawdown_dollars": _number(self.pnl_drawdowns.get(label, 0.0)),
					"benchmark_return": _number(self.strategy_benchmarks[label].total_return) if label in self.strategy_benchmarks else None,
				}
				for label, st in self.by_strategy.items()
			},
		}
	
	def print_trades(self):
		print("\nTrades")
		print("=" * 60)

		for trade in self.stats.trades:
			print(trade)
	
	initial_cash: float
	final_cash: float

	stats: TradeStats
	by_strategy: dict[str, TradeStats]

	pnl_curves: dict[str, pd.Series]
	pnl_drawdowns: dict[str, float]

	cagr: float

	volatility: float

	sharpe_ratio: float
	sharpe_rating: str

	sortino_ratio: float

	drawdown: float
	max_drawdown: float

	calmar_ratio: float

	exposure: float

	recovery: float

	benchmark: Benchmark | None = None
	strategy_benchmarks: dict[str, Benchmark] = field(default_factory=dict)
	budgets: dict[str, float | None] = field(default_factory=dict)
	risk_events: list[tuple] = field(default_factory=list)

	trading_periods: int = 252

	history: list = field(default_factory=list)
	orders: list = field(default_factory=list)
	fills: list = field(default_factory=list)
	symbol_pnl_curves: dict = field(default_factory=dict)

BacktestResults = RunResults
