from __future__ import annotations

from dataclasses import dataclass, field

from config import VALID_PERIODS
from risk.manager import RiskLimits
from utils.intervals import PERIODS_PER_YEAR

PERIODS_IN_ORDER = ("1d", "5d", "1mo", "3mo", "6mo", "1y", "2y", "5y", "10y", "max")

MODES = ("backtest", "paper", "live")

@dataclass(frozen=True)
class PortfolioConfig:
    initial_cash: float = 10_000.0
    commission: float = 0.0
    slippage_bps: float = 0.0

    def __post_init__(self):
        if self.initial_cash <= 0:
            raise ValueError("initial_cash must be more than 0")
        if self.commission < 0 or self.slippage_bps < 0:
            raise ValueError("commission and slippage_bps can't be negative")

@dataclass(frozen=True)
class RiskConfig:
    target_risk: float = 0.02
    min_allocation: float = 0.0
    max_allocation: float = 0.25
    max_volatility: float = 0.5
    target_volatility: float = 0.25
    limits: RiskLimits = field(default_factory=RiskLimits)
    lookback: int | None = None

    def __post_init__(self):
        """The same rules the Allocator applies, checked when the settings are loaded or saved, not mid-backtest."""
        for name in ("target_risk", "max_volatility", "target_volatility"):
            if getattr(self, name) <= 0:
                raise ValueError(f"{name} must be more than 0")
        if not 0 < self.max_allocation <= 1:
            raise ValueError(f"max_allocation must be more than 0 and at most 1 (100% of equity), got {self.max_allocation:g}")
        if not 0 <= self.min_allocation < self.max_allocation:
            raise ValueError(f"min_allocation must be at least 0 and less than max_allocation, got {self.min_allocation:g}")
        if self.lookback is not None and (not isinstance(self.lookback, int) or isinstance(self.lookback, bool)
                                          or self.lookback < 2):
            raise ValueError("lookback must be a whole number of at least 2, or left out")

@dataclass(frozen=True)
class DataConfig:
    source: str = "yfinance"
    interval: str = "1d"
    period: str = "5y"

    def __post_init__(self):
        if self.source != "yfinance":
            raise ValueError(f"source must be yfinance (the only data source so far), got {self.source!r}")
        if self.interval not in PERIODS_PER_YEAR:
            raise ValueError(f"interval must be one of {', '.join(PERIODS_PER_YEAR)}, got {self.interval!r}")
        if self.period not in VALID_PERIODS:
            raise ValueError(f"period must be one of {', '.join(p for p in PERIODS_IN_ORDER if p in VALID_PERIODS)}, got {self.period!r}")

@dataclass(frozen=True)
class StrategyConfig:
    class_name: str
    symbols: list[str]
    params: dict = field(default_factory=dict)
    enabled: bool = True
    max_capital: float | None = None
    interval: str | None = None

    def __post_init__(self):
        if not self.symbols:
            raise ValueError(f"{self.class_name}: symbols can't be empty")
        if self.max_capital is not None and not 0 < self.max_capital <= 1:
            raise ValueError(f"{self.class_name}: max_capital must be between 0 and 1")

@dataclass(frozen=True)
class BrokerConfig:
    name: str | None = None

LOCAL_HOSTS = ("127.0.0.1", "localhost")

@dataclass(frozen=True)
class ServiceConfig:
    """Where the engine service and the UI listen. Local only: neither has a login."""
    host: str = "127.0.0.1"
    port: int = 8765
    ui_port: int = 8080

    def __post_init__(self):
        if self.host not in LOCAL_HOSTS:
            raise ValueError(f"host must be one of {LOCAL_HOSTS}: the service has no login, so it only listens on this computer")
        for name in ("port", "ui_port"):
            value = getattr(self, name)
            if not isinstance(value, int) or isinstance(value, bool) or not 1024 <= value <= 65535:
                raise ValueError(f"{name} must be a whole number from 1024 to 65535, got {value!r}")
        if self.port == self.ui_port:
            raise ValueError("port and ui_port must be different")

@dataclass(frozen=True)
class AppConfig:
    strategies: list[StrategyConfig]
    mode: str = "backtest"
    portfolio: PortfolioConfig = field(default_factory=PortfolioConfig)
    risk: RiskConfig = field(default_factory=RiskConfig)
    data: DataConfig = field(default_factory=DataConfig)
    broker: BrokerConfig = field(default_factory=BrokerConfig)
    service: ServiceConfig = field(default_factory=ServiceConfig)

    def __post_init__(self):
        if self.mode not in MODES:
            raise ValueError(f"mode must be one of {MODES}, got {self.mode!r}")

        enabled = [s for s in self.strategies if s.enabled]
        if not enabled:
            raise ValueError("no enabled strategies")

        seen: dict[str, str] = {}
        for s in enabled:
            for symbol in s.symbols:
                if symbol in seen:
                    raise ValueError(f"{symbol} is on both {seen[symbol]} and {s.class_name}")
                seen[symbol] = s.class_name

        budgets = [s.max_capital for s in enabled if s.max_capital is not None]
        if sum(budgets) > 1 + 1e-9:
            raise ValueError(f"max_capital adds up to {sum(budgets):.2f}; it can be at most 1")
