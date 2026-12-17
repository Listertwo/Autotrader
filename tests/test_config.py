"""autotrade.yaml -> AppConfig -> Assignments, and the strategy registry."""
import inspect
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # project root
from tests._helpers import *
from backtest.engine import BacktestEngine
from models.app_config import AppConfig, StrategyConfig
from strategies.base import Strategy
from strategies.registry import STRATEGIES, build_strategy
from utils.config_loader import ConfigError, assignments_from, load_config

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

STRATEGIES_YAML = """
strategies:
  - class: SmaCrossoverStrategy
    params: {fast: 10, slow: 30}
    symbols: [AAA, BBB]
    max_capital: 0.4
  - class: RsiStrategy
    enabled: false
    symbols: [CCC]
  - class: MacdStrategy
    symbols: [DDD]
    max_capital: 0.3
"""


def write(text):
    f = tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False, encoding="utf-8")
    f.write(text)
    f.close()
    return f.name


def load(text):
    return load_config(write(text))


def fails(text, *fragments):
    """Loading `text` must raise ConfigError whose message contains every fragment."""
    try:
        load(text)
    except ConfigError as e:
        message = str(e)
        for fragment in fragments:
            assert fragment in message, f"{fragment!r} not in error: {message}"
        return message
    raise AssertionError(f"expected ConfigError containing {fragments}")


# ------------------------------------------------------------- a valid file
def test_full_file_loads():
    c = load("""
mode: backtest
portfolio: {initial_cash: 25000, commission: 1, slippage_bps: 5}
risk: {target_risk: 0.03, min_allocation: 0, max_allocation: 0.5, max_volatility: 1, lookback: 60}
data: {source: yfinance, interval: 1d, period: 2y}
broker: {name: null}
""" + STRATEGIES_YAML)
    assert c.mode == "backtest"
    assert c.portfolio.initial_cash == 25000.0 and c.portfolio.commission == 1.0 and c.portfolio.slippage_bps == 5.0
    assert c.risk.target_risk == 0.03 and c.risk.max_allocation == 0.5 and c.risk.lookback == 60
    assert c.data.period == "2y"
    assert [s.class_name for s in c.strategies] == ["SmaCrossoverStrategy", "RsiStrategy", "MacdStrategy"]


def test_missing_sections_use_defaults():
    c = load(STRATEGIES_YAML)
    assert c.mode == "backtest"
    assert c.portfolio.initial_cash == 10_000.0 and c.portfolio.commission == 0.0
    assert c.risk.max_allocation == 0.25 and c.risk.lookback is None
    assert c.data.interval == "1d" and c.data.source == "yfinance"
    assert c.broker.name is None


def test_whole_numbers_become_floats():
    """YAML reads 0 as an int; the Allocator only accepts floats."""
    c = load("risk: {min_allocation: 0, max_allocation: 1, max_volatility: 2, target_risk: 1}\n" + STRATEGIES_YAML)
    for value in (c.risk.min_allocation, c.risk.max_allocation, c.risk.max_volatility, c.risk.target_risk):
        assert isinstance(value, float)
    BacktestEngine.from_config(c)                          # the Allocator accepts them


def test_config_is_read_only():
    c = load(STRATEGIES_YAML)
    try:
        c.portfolio.commission = 5.0
        raise AssertionError("expected the config to be frozen")
    except AttributeError:                                 # dataclasses.FrozenInstanceError
        pass


# ------------------------------------------------------------- config -> assignments
def test_assignments_skip_disabled_entries_and_keep_file_order():
    a = assignments_from(load(STRATEGIES_YAML))
    assert [x.strategy.label for x in a] == ["SmaCrossoverStrategy(10,30)", MacdStrategy().label]
    assert [x.symbols for x in a] == [["AAA", "BBB"], ["DDD"]]


def test_assignments_carry_interval_and_budget():
    a = assignments_from(load("data: {interval: 1d}\n" + STRATEGIES_YAML))
    assert all(x.interval == "1d" for x in a)
    assert [x.max_capital for x in a] == [0.4, 0.3]
    assert a[0].label == "SmaCrossoverStrategy(10,30)@1d"


def test_assignments_build_fresh_strategies_with_params():
    a = assignments_from(load(STRATEGIES_YAML))
    assert a[0].strategy.params == {"fast": 10, "slow": 30}


def test_disabled_entry_may_reuse_a_symbol():
    """Only enabled entries compete for symbols."""
    load("""
strategies:
  - class: RsiStrategy
    symbols: [AAA]
  - class: MacdStrategy
    enabled: false
    symbols: [AAA]
""")


def test_engine_from_config_passes_every_setting():
    c = load("portfolio: {initial_cash: 5000, commission: 2, slippage_bps: 7}\n"
             "risk: {target_risk: 0.05, max_allocation: 0.4, max_volatility: 0.9, lookback: 40}\n" + STRATEGIES_YAML)
    e = BacktestEngine.from_config(c)
    assert e.initial_cash == 5000 and e.commission == 2 and e.slippage_bps == 7
    assert e.allocator.target_risk == 0.05 and e.allocator.max_allocation == 0.4 and e.allocator.max_volatility == 0.9
    assert e.risk.lookback == 40


def test_config_runs_end_to_end():
    c = load("portfolio: {slippage_bps: 5}\nrisk: {max_volatility: 5}\n" + STRATEGIES_YAML)
    data = make_universe(["AAA", "BBB", "CCC", "DDD"], bars=300)
    results = BacktestEngine.from_config(c).run(assignments_from(c), data)
    assert set(results.by_strategy) <= {"SmaCrossoverStrategy(10,30)@1d", MacdStrategy().label + "@1d"}
    assert sorted(results.benchmark.symbols) == ["AAA", "BBB", "DDD"]      # CCC's entry is disabled


# ------------------------------------------------------------- the real file
def test_project_autotrade_yaml_loads():
    path = os.path.join(ROOT, "autotrade.yaml")
    c = load_config(path)
    a = assignments_from(c)
    assert a, "autotrade.yaml has no enabled strategies"
    BacktestEngine.from_config(c)


# ------------------------------------------------------------- errors: structure
def test_missing_file():
    try:
        load_config(os.path.join(ROOT, "no_such_file.yaml"))
        raise AssertionError("expected ConfigError")
    except ConfigError as e:
        assert "no_such_file.yaml" in str(e)


def test_empty_file():
    fails("", "strategies")


def test_file_that_is_not_a_mapping():
    fails("- just\n- a list\n")


def test_unknown_section():
    fails("portfoilo: {initial_cash: 1}\n" + STRATEGIES_YAML, "portfoilo")


def test_unknown_key_names_the_section_and_the_allowed_keys():
    fails("portfolio: {comission: 1}\n" + STRATEGIES_YAML, "portfolio", "comission", "commission")


def test_section_that_is_not_a_mapping():
    fails("risk: 0.02\n" + STRATEGIES_YAML, "risk")


def test_non_numeric_number():
    fails("portfolio: {commission: one dollar}\n" + STRATEGIES_YAML, "portfolio.commission")


def test_bad_value_in_a_section():
    fails("portfolio: {initial_cash: -5}\n" + STRATEGIES_YAML, "portfolio", "initial_cash")


def test_unknown_mode():
    fails("mode: yolo\n" + STRATEGIES_YAML, "mode", "yolo")


def test_missing_strategies():
    fails("mode: backtest\n", "strategies")


# ------------------------------------------------------------- errors: strategies
def test_strategy_without_class():
    fails("strategies:\n  - symbols: [AAA]\n", "strategies[0]", "class")


def test_unknown_strategy_class():
    fails("strategies:\n  - class: MoonStrategy\n    symbols: [AAA]\n", "MoonStrategy")


def test_base_classes_are_not_strategies():
    fails("strategies:\n  - class: BaseRsiStrategy\n    symbols: [AAA]\n", "BaseRsiStrategy")


def test_unknown_strategy_param():
    fails("strategies:\n  - class: RsiStrategy\n    params: {perod: 7}\n    symbols: [AAA]\n", "RsiStrategy", "perod")


def test_invalid_strategy_param_value():
    fails("strategies:\n  - class: RsiStrategy\n    params: {oversold: 80, overbought: 20}\n    symbols: [AAA]\n", "RsiStrategy")


def test_locked_preset_rejects_changes():
    fails("strategies:\n  - class: GoldenCrossStrategy\n    params: {fast: 20}\n    symbols: [SPY]\n", "GoldenCrossStrategy")


def test_symbols_must_be_a_list():
    fails("strategies:\n  - class: RsiStrategy\n    symbols: AAA\n", "strategies[0]", "list")


def test_empty_symbols():
    fails("strategies:\n  - class: RsiStrategy\n    symbols: []\n", "RsiStrategy", "symbols")


def test_symbol_in_two_enabled_entries():
    fails("""
strategies:
  - class: RsiStrategy
    symbols: [AAA, BBB]
  - class: MacdStrategy
    symbols: [BBB]
""", "BBB", "RsiStrategy", "MacdStrategy")


def test_budgets_over_100_percent():
    fails("""
strategies:
  - class: RsiStrategy
    symbols: [AAA]
    max_capital: 0.6
  - class: MacdStrategy
    symbols: [BBB]
    max_capital: 0.5
""", "max_capital")


def test_budget_out_of_range():
    fails("strategies:\n  - class: RsiStrategy\n    symbols: [AAA]\n    max_capital: 1.5\n", "max_capital")


def test_no_enabled_strategies():
    fails("strategies:\n  - class: RsiStrategy\n    enabled: false\n    symbols: [AAA]\n", "enabled")


def test_mixed_intervals_rejected_for_now():
    fails("data: {interval: 1d}\nstrategies:\n  - class: RsiStrategy\n    interval: 1h\n    symbols: [AAA]\n", "interval")


def test_config_error_is_a_value_error():
    assert issubclass(ConfigError, ValueError)


# ------------------------------------------------------------- the registry
def _concrete_strategies():
    """Every Strategy subclass in strategies/ that can generate signals by itself."""
    import strategies.crossover, strategies.momentum, strategies.trend      # noqa: F401  (load them all)
    found, todo = set(), [Strategy]
    while todo:
        for sub in todo.pop().__subclasses__():
            todo.append(sub)
            if sub.__module__.startswith("strategies.") and not inspect.isabstract(sub) \
                    and not sub.__name__.startswith("Base"):
                found.add(sub)
    return found


def test_every_concrete_strategy_is_registered():
    missing = sorted(c.__name__ for c in _concrete_strategies() if STRATEGIES.get(c.__name__) is not c)
    assert not missing, f"add to strategies/registry.py: {missing}"


def test_registry_holds_only_complete_strategies():
    for name, cls in STRATEGIES.items():
        assert name == cls.__name__
        assert not name.startswith("Base"), name
        cls()                                              # defaults are valid


def test_build_strategy():
    s = build_strategy("RsiStrategy", {"period": 7})
    assert isinstance(s, RsiStrategy) and s.params["period"] == 7
    assert build_strategy("MacdStrategy").params == MacdStrategy().params
    try:
        build_strategy("Nope")
        raise AssertionError("expected ValueError")
    except ValueError as e:
        assert "Nope" in str(e) and "RsiStrategy" in str(e)                # lists the known names


from strategies.momentum import MacdStrategy, RsiStrategy  # noqa: E402  (used above)


if __name__ == "__main__":
    sys.exit(1 if run_tests(globals(), "Config") else 0)
