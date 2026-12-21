from __future__ import annotations

import os
import tempfile
from dataclasses import asdict, fields
from pathlib import Path

from ruamel.yaml import YAML
from ruamel.yaml.comments import CommentedMap, CommentedSeq

from models.app_config import AppConfig, BrokerConfig, DataConfig, PortfolioConfig, RiskConfig, ServiceConfig, StrategyConfig
from models.assignment import Assignment
from strategies.registry import build_strategy
from risk.manager import RiskLimits

SECTIONS = {"mode", "portfolio", "risk", "data", "strategies", "broker", "service"}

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
        raw = YAML(typ="safe").load(f) or {}
    return parse_config(raw, source=str(path))

def parse_config(raw, source: str = "the config") -> AppConfig:
    """Check and convert settings in autotrade.yaml's shape (a dict) into an AppConfig: from the file, or from the UI."""
    if not isinstance(raw, dict):
        raise ConfigError(f"{source} must start with sections like 'mode:' and 'strategies:'")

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
            service=_build(ServiceConfig, raw.get("service"), "service"),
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
    
def config_to_dict(config: AppConfig) -> dict:
    """The config in autotrade.yaml's shape: same sections, same order, 'class' instead of class_name."""
    raw = asdict(config)
    strategies = []
    for s in raw.pop("strategies"):
        strategies.append({"class": s["class_name"], "enabled": s["enabled"], "params": s["params"],
                           "symbols": s["symbols"], "max_capital": s["max_capital"], "interval": s["interval"]})
    return {"mode": raw["mode"], "portfolio": raw["portfolio"], "risk": raw["risk"],
            "data": raw["data"], "strategies": strategies, "broker": raw["broker"], "service": raw["service"]}


def _defaults() -> dict:
    """The value every optional key has when it's left out of the file."""
    return {
        "mode": "backtest",
        "portfolio": asdict(PortfolioConfig()),
        "risk": {**asdict(RiskConfig()), "limits": asdict(RiskLimits())},
        "data": asdict(DataConfig()),
        "strategies": None,                                # always written
        "broker": asdict(BrokerConfig()),
        "service": asdict(ServiceConfig()),
        "strategy": {"params": {}, "enabled": True, "max_capital": None, "interval": None},   # one entry
    }


def _tidy(value):
    """100000.0 -> 100000, so saved numbers look like the ones you typed."""
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


def _flow(items, cls):
    """A short list or dict written on one line, like symbols: [AAPL, MSFT]."""
    node = cls(items)
    node.fa.set_flow_style()
    return node


def _merge(target: CommentedMap, new: dict, defaults: dict) -> None:
    """
    Write `new` into the file's own mapping, keeping its comments and layout.
    Keys already in the file are always updated; a missing key is added only when its value
    differs from the default; keys that are no longer in `new` are removed.
    """
    for key in [k for k in target if k not in new]:
        del target[key]
    for key, value in new.items():
        default = defaults.get(key)
        if key not in target and value == default:
            continue
        added = key not in target
        if key == "strategies":
            if not isinstance(target.get(key), CommentedSeq):
                target[key] = CommentedSeq()
            _merge_strategies(target[key], value, defaults["strategy"])
        elif isinstance(value, dict) and isinstance(target.get(key), CommentedMap):
            _merge(target[key], value, default or {})
        elif key == "params":
            target[key] = _flow({k: _tidy(v) for k, v in value.items()}, CommentedMap)
        elif isinstance(value, dict):
            target[key] = _fresh(value, default or {})
        elif isinstance(value, list) and isinstance(target.get(key), CommentedSeq):
            if list(target[key]) != value:
                target[key][:] = value                     # in place: keeps the one-line [A, B] style
        elif isinstance(value, list):
            target[key] = _flow(value, CommentedSeq)
        elif key not in target or target[key] != value:
            target[key] = _tidy(value)                     # only when changed: keeps 0.30 written as 0.30
        if added:
            _place(target, key, list(new))

def _place(target: CommentedMap, key: str, order: list) -> None:
    """Move a newly added key next to its neighbours (the dataclass's order), not to the end of its section."""
    keys_before = set(order[:order.index(key)])
    position = sum(1 for k in target if k in keys_before)
    value = target.pop(key)
    target.insert(position, key, value)

def _fresh(value: dict, defaults: dict) -> CommentedMap:
    node = CommentedMap()
    _merge(node, value, defaults)
    return node


def _find_entry(old: list, used: set, entry: dict):
    """The file's own entry for this strategy: same class and symbols, else same class. None if it's new."""
    rules = (
        lambda node: node.get("class") == entry["class"] and list(node.get("symbols") or []) == list(entry["symbols"]),
        lambda node: node.get("class") == entry["class"],
    )
    for rule in rules:
        for i, node in enumerate(old):
            if i not in used and isinstance(node, CommentedMap) and rule(node):
                used.add(i)
                return node
    return None

def _merge_strategies(target: CommentedSeq, entries: list[dict], defaults: dict) -> None:
    """
    Each entry is written into the file's own entry for that strategy, so its lines and comments move
    with it when the list is reordered. Strategies not in the file are added; ones no longer saved are dropped.
    """
    old, used, nodes = list(target), set(), []
    for entry in entries:
        node = _find_entry(old, used, entry)
        if node is None:
            nodes.append(_fresh(entry, defaults))
        else:
            _merge(node, entry, defaults)
            nodes.append(node)
    target[:] = nodes                                  # in place: the list keeps its own layout
    
def _write_null(representer, _):
    return representer.represent_scalar("tag:yaml.org,2002:null", "null")

def save_config(config: AppConfig, path: str | Path) -> None:
    """
    Write config to path, keeping the comments, key order and layout already in the file.
    The write is atomic: the new text goes to a temporary file that then replaces the old one,
    so a crash part-way never leaves a half-written autotrade.yaml.
    """
    path = Path(path)
    yaml = YAML()                                          # round-trip mode: keeps comments
    yaml.indent(mapping=2, sequence=4, offset=2)
    yaml.width = 120
    yaml.representer.add_representer(type(None), _write_null)   # null, not an empty value

    doc = CommentedMap()
    if path.exists():
        with path.open(encoding="utf-8") as f:
            doc = yaml.load(f) or CommentedMap()

    _merge(doc, config_to_dict(config), _defaults())

    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            yaml.dump(doc, f)
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise
