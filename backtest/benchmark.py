from dataclasses import dataclass

import pandas as pd

@dataclass
class Benchmark:
	symbols: list[str]
	equity: pd.Series
	total_return: float
	cagr: float
	max_drawdown: float

def buy_and_hold(data, symbols, initial_cash, commission=0.0, slippage_bps=0.0, start = None) -> Benchmark:
	if not symbols:
		raise ValueError("buy_and_hold needs at least one symbol")
	for symbol in symbols:
		if data[symbol].empty:
			raise ValueError(f"no data for {symbol}")

	common = max(data[symbol].index[0] for symbol in symbols)
	start = common if start is None else max(common, start)
	cash_each = initial_cash / len(symbols)
	shares, entry_price = {}, {}

	for symbol in symbols:
		df = data[symbol].loc[start:]
		if df.empty:
			raise ValueError(f"{symbol} has no data on or after {start}")
		entry_price[symbol] = df["Open"].iloc[0] * (1 + slippage_bps / 10000)
		shares[symbol] = (cash_each - commission) / entry_price[symbol]

	closes = pd.concat({symbol: data[symbol]["Close"].loc[start:] for symbol in symbols}, axis=1, sort=True)
	closes = closes.ffill()

	values = closes * pd.Series(shares)

	leftover_cash = initial_cash - sum(shares[s] * entry_price[s] + commission for s in symbols)

	equity = values.sum(axis=1) + leftover_cash

	final_value = equity.iloc[-1] - commission * len(symbols)
	total_return = (final_value / initial_cash) - 1

	return Benchmark(
			symbols=symbols,
			equity=equity,
			total_return=total_return,
			cagr=calculate_cagr(initial_cash, final_value, equity.index[0], equity.index[-1]),
			max_drawdown=calculate_max_drawdown(equity)
		)


def calculate_cagr(start_value: float, end_value: float, first_date, last_date) -> float:
    years = (last_date - first_date).days / 365.25
    if years <= 0 or start_value <= 0 or end_value <= 0:
        return 0.0
    return (end_value / start_value) ** (1 / years) - 1

def calculate_max_drawdown(equity: pd.Series) -> float:
    if equity.empty:
        return 0.0
    return float((equity / equity.cummax() - 1).min())
