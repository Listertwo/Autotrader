from dataclasses import dataclass
import pandas as pd

@dataclass
class Order:
	symbol: str
	side: str
	strategy: str
	date: pd.Timestamp
	allocation: float = 0.0
	type: str = "market"

@dataclass
class Fill:
	order: Order
	date: pd.Timestamp
	price: float
