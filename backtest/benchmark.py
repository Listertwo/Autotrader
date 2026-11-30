from __futures__ import dataclass

import pandas as pd

@dataclass
class Benchmark:
	symbols: list[str]
	equity: pd.Series
	total_return: float
	cagr: float
	max_drawdown: float

def buy_and_hold(data, symbols, initial_cash, commission=0.0, slippage_bps=0.0) -> Benchmark:
	if not symbols:
	    raise ValueError("buy_and_hold needs at least one symbol")
	for symbol in symbols:
	    if data[symbol].empty:
	        raise ValueError(f"no data for {symbol}")
	
	start = max(data[symbol].index[0] for symbol in symbols)

	for symbol in symbols:
		df = data[symbol].loc[start:]
		if df.empty:
			raise ValueError(f"{symbol} has no data on or after {start}")
		entry_date = df.index[0]
		entry_open = df["Open"].iloc[0]
