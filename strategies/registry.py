from strategies.base import Strategy
from strategies.crossover import SmaCrossoverStrategy, EmaCrossoverStrategy
from strategies.trend import GoldenCrossStrategy
from strategies.momentum import (
    RsiStrategy, RsiCenterlineStrategy,
    MacdStrategy, MacdZeroLineStrategy, MacdHistogramStrategy,
    StochasticStrategy, StochasticLevelStrategy, StochasticFilteredStrategy, StochasticCenterlineStrategy,
)

STRATEGIES: dict[str, type[Strategy]] = {
    cls.__name__: cls
    for cls in (
        SmaCrossoverStrategy, EmaCrossoverStrategy, GoldenCrossStrategy,
        RsiStrategy, RsiCenterlineStrategy,
        MacdStrategy, MacdZeroLineStrategy, MacdHistogramStrategy,
        StochasticStrategy, StochasticLevelStrategy, StochasticFilteredStrategy, StochasticCenterlineStrategy,
    )
}

def build_strategy(name: str, params: dict | None = None) -> Strategy:
    """Create a strategy from its class name and params, e.g. build_strategy("RsiStrategy", {"period": 7})."""
    if name not in STRATEGIES:
        raise ValueError(f"unknown strategy {name!r}; known strategies: {', '.join(sorted(STRATEGIES))}")
    return STRATEGIES[name](**(params or {}))