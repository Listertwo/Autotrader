from __future__ import annotations

from dataclasses import fields
from pathlib import Path

import yaml

from models.app_config import AppConfig, BrokerConfig, DataConfig, PortfolioConfig, RiskConfig, StrategyConfig
from models.assignment import Assignment
from strategies.registry import build_strategy
from risk.manager import RiskLimits

SECTIONS = {"mode", "portfolio", "risk", "data", "strategies", "broker"}

class ConfigError(ValueError):
    """Anything wrong with autotrade.yaml. The message says where."""

def _build(cls, raw, where: str, floats: tuple[str, ...] =()):
    """Turn one YAML mapping into one config dataclass, with errors that name the section."""
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ConfigError(f"{where} must be a set of key: value lines")

    values = dict(raw)
    for key in floats:
        if values.get(key) is not None:
            try:
                values[key] = float(values[key])
            except (TypeError, ValueError):
                raise ConfigError(f"{where}.{key} must be a number, got {values[key]!r}") from None

    try:
        return cls(**values)
    except TypeError as e:
        allowed = ", ".join(f.name for f in fields(cls))
        raise ConfigError(f"{where}: {e}. Allowed keys: {allowed}") from None
    except ValueError as e:
        raise ConfigError(f"{where}: {e}") from None

def _strategy(raw, i: int) -> StrategyConfig:
    where = f"strategies[{i}]"
    if not isinstance(raw, dict):
        raise ConfigError(f"{where} must be a set of key: value lines")
    values = dict(raw)
    if "class" not in values:
        raise ConfigError(f"{where}: missing 'class'")
    values["class_name"] = values.pop("class")
    where = f"{where} ({values['class_name']})"

    if not isinstance(values.get("symbols"), list):
        raise ConfigError(f"{where}: symbols must be a list, e.g. symbols: [AAPL, MSFT]")
    values["params"] = dict(values.get("params") or {})
    return _build(StrategyConfig, values, where, floats=("max_capital",))

def _risk(raw) -> RiskConfig:
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ConfigError("risk must be a set of key: value pairs")
    values = dict(raw)
    if "limits" in values:
        values["limits"] = _build(RiskLimits, values["limits"], "risk.limits", floats=("max_order_pct", "max_price_move", "daily_loss", "max_drawdown"))
    return _build(RiskConfig, values, "risk", floats=("target_risk", "min_allocation", "max_allocation", "max_volatility", "target_volatility"))

def load_config(path: str | Path) -> AppConfig:
    path = Path(path)
    if not path.exists():
        raise ConfigError(f"config file not found in {path}")
    with path.open(encoding="utf-8") as f:
        raw = yaml.safe_load(f) or {}
    if not isinstance(raw, dict):
        raise ConfigError(f"{path} must start with sections like 'mode:' and 'strategies:'")

    unknown = set(raw) - SECTIONS
    if unknown:
        raise ConfigError(f"unknown section(s) {sorted(unknown)}; allowed: {sorted(SECTIONS)}")
    if not raw.get("strategies"):
        raise ConfigError("'strategies' is missing or empty")

    strategies = [_strategy(entry, i) for i, entry in enumerate(raw["strategies"])]

    try:
        config = AppConfig(
            strategies=strategies,
            mode=raw.get("mode", "backtest"),
            portfolio=_build(PortfolioConfig, raw.get("portfolio"), "portfolio", floats=("initial_cash", "commission", "slippage_bps")),
            risk=_risk(raw.get("risk")),
            data=_build(DataConfig, raw.get("data"), "data"),
            broker=_build(BrokerConfig, raw.get("broker"), "broker"),
        )
    except ConfigError:
        raise
    except ValueError as e:
        raise ConfigError(str(e)) from None

    for s in config.strategies:
        if s.interval is not None and s.interval != config.data.interval:
            raise ConfigError(f"{s.class_name}: interval {s.interval!r} differs from data.interval {config.data.interval!r}; mixed intervals aren't supported yet")
        try:
            build_strategy(s.class_name, s.params)
        except (TypeError, ValueError) as e:
            raise ConfigError(f"{s.class_name}: {e}") from None

    return config

def assignments_from(config: AppConfig) -> list[Assignment]:
    """Enabled entries, in file order (= cash priority), as the engine's Assignments."""
    
    return[
        Assignment(
            build_strategy(s.class_name, s.params),
            list(s.symbols),
            interval=s.interval or config.data.interval,
            max_capital=s.max_capital,
        )
        for s in config.strategies
        if s.enabled
    ]
