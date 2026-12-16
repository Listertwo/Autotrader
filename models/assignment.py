from dataclasses import dataclass, field
from strategies.base import Strategy

@dataclass
class Assignment:
	strategy: Strategy
	symbols: list[str] = field(default_factory=list)
	interval: str = "1d"
	max_capital: float | None = None

	@property
	def label(self) -> str:
		return f"{self.strategy.label}@{self.interval}"
