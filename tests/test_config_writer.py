"""save_config (M3 step 2): the UI writes autotrade.yaml without losing your comments or layout."""
import dataclasses
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # project root
from tests._helpers import *
from models.app_config import StrategyConfig
from utils.config_loader import ConfigError, config_to_dict, load_config, save_config

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

COMMENTED = """\
# AutoTrade settings
mode: backtest            # backtest | paper | live
portfolio:
  initial_cash: 100000
  commission: 0.0         # per trade, $
  slippage_bps: 5
risk:
  target_volatility: 0.25
  limits:
    max_positions: 10
    max_order_pct: 0.30   # written as 0.30, not 0.3
data:
  source: yfinance
  interval: 1d
  period: 5y
strategies:
  # trend followers first: they get cash first
  - class: SmaCrossoverStrategy
    enabled: true
    params: {fast: 10, slow: 30}
    symbols: [AAPL, MSFT]
    max_capital: 0.4      # share of equity
  - class: RsiStrategy
    symbols: [NVDA]
broker:
  name: null
"""


def temp_copy(text):
    folder = tempfile.mkdtemp()
    path = os.path.join(folder, "autotrade.yaml")
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    return path


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def change(config, **sections):
    return dataclasses.replace(config, **sections)


# ------------------------------------------------------------- round trips
def test_saving_unchanged_config_leaves_file_identical():
    path = temp_copy(COMMENTED)
    save_config(load_config(path), path)
    assert read(path) == COMMENTED


def test_real_autotrade_yaml_round_trips_unchanged():
    path = temp_copy(read(os.path.join(ROOT, "autotrade.yaml")))
    before = read(path)
    save_config(load_config(path), path)
    assert read(path) == before


def test_new_file_loads_back_equal():
    config = load_config(temp_copy(COMMENTED))
    path = os.path.join(tempfile.mkdtemp(), "fresh.yaml")
    save_config(config, path)
    assert load_config(path) == config


def test_new_file_leaves_out_defaults():
    config = load_config(temp_copy(COMMENTED))
    path = os.path.join(tempfile.mkdtemp(), "fresh.yaml")
    save_config(config, path)
    text = read(path)
    assert "commission" not in text and "enabled" not in text and "interval: null" not in text


# ------------------------------------------------------------- edits keep the rest of the file
def test_changed_value_keeps_comments():
    path = temp_copy(COMMENTED)
    config = load_config(path)
    save_config(change(config, portfolio=dataclasses.replace(config.portfolio, initial_cash=50_000.0)), path)
    text = read(path)
    assert "initial_cash: 50000\n" in text
    assert "# AutoTrade settings" in text and "# per trade, $" in text and "# trend followers first" in text
    assert "max_order_pct: 0.30" in text                      # untouched values keep their spelling
    assert load_config(path).portfolio.initial_cash == 50_000.0


def test_changed_params_and_symbols_stay_on_one_line():
    path = temp_copy(COMMENTED)
    config = load_config(path)
    sma = dataclasses.replace(config.strategies[0], params={"fast": 20, "slow": 50}, symbols=["AAPL", "MSFT", "GOOG"])
    save_config(change(config, strategies=[sma, config.strategies[1]]), path)
    text = read(path)
    assert "params: {fast: 20, slow: 50}" in text and "symbols: [AAPL, MSFT, GOOG]" in text
    assert "max_capital: 0.4      # share of equity" in text


def test_added_and_removed_strategies():
    path = temp_copy(COMMENTED)
    config = load_config(path)
    macd = StrategyConfig(class_name="MacdStrategy", symbols=["SPY"], max_capital=0.2)
    save_config(change(config, strategies=[config.strategies[0], macd]), path)
    loaded = load_config(path)
    assert [s.class_name for s in loaded.strategies] == ["SmaCrossoverStrategy", "MacdStrategy"]
    assert loaded.strategies[1].max_capital == 0.2 and "RsiStrategy" not in read(path)


def test_optional_key_set_back_to_none():
    path = temp_copy(COMMENTED)
    config = load_config(path)
    sma = dataclasses.replace(config.strategies[0], max_capital=None)
    save_config(change(config, strategies=[sma, config.strategies[1]]), path)
    assert load_config(path).strategies[0].max_capital is None


def test_limit_switched_off_is_written_as_null():
    path = temp_copy(COMMENTED)
    config = load_config(path)
    limits = dataclasses.replace(config.risk.limits, daily_loss=None)
    save_config(change(config, risk=dataclasses.replace(config.risk, limits=limits)), path)
    assert "daily_loss: null" in read(path)
    assert load_config(path).risk.limits.daily_loss is None


def test_disabling_a_strategy():
    path = temp_copy(COMMENTED)
    config = load_config(path)
    rsi = dataclasses.replace(config.strategies[1], enabled=False)
    save_config(change(config, strategies=[config.strategies[0], rsi]), path)
    assert load_config(path).strategies[1].enabled is False


# ------------------------------------------------------------- tickers YAML 1.1 would misread
def test_tickers_that_look_like_booleans_stay_text():
    path = temp_copy(COMMENTED.replace("symbols: [NVDA]", "symbols: [ON, NO, Y]"))
    config = load_config(path)
    assert config.strategies[1].symbols == ["ON", "NO", "Y"]
    save_config(config, path)
    assert load_config(path).strategies[1].symbols == ["ON", "NO", "Y"]


# ------------------------------------------------------------- safety
def test_failed_write_keeps_the_old_file():
    path = temp_copy(COMMENTED)
    config = load_config(path)
    sma = dataclasses.replace(config.strategies[0], params={"fast": object()})   # can't be written as YAML
    bad = change(config, strategies=[sma, config.strategies[1]])
    try:
        save_config(bad, path)
        raise AssertionError("expected the save to fail")
    except Exception as e:
        assert not isinstance(e, AssertionError)
    assert read(path) == COMMENTED
    assert [f for f in os.listdir(os.path.dirname(path)) if f.endswith(".tmp")] == []


def test_config_to_dict_uses_file_names():
    d = config_to_dict(load_config(temp_copy(COMMENTED)))
    assert list(d) == ["mode", "portfolio", "risk", "data", "strategies", "broker", "service"]
    assert d["strategies"][0]["class"] == "SmaCrossoverStrategy" and "class_name" not in d["strategies"][0]


def test_reordered_strategies_carry_their_own_comments():
    path = temp_copy(COMMENTED)
    config = load_config(path)
    save_config(change(config, strategies=[config.strategies[1], config.strategies[0]]), path)
    text = read(path)
    assert text.index("RsiStrategy") < text.index("SmaCrossoverStrategy")
    assert "max_capital: 0.4      # share of equity" in text                 # stays with the SMA entry
    assert [s.class_name for s in load_config(path).strategies] == ["RsiStrategy", "SmaCrossoverStrategy"]


def test_strategy_matched_by_class_when_symbols_change():
    path = temp_copy(COMMENTED)
    config = load_config(path)
    sma = dataclasses.replace(config.strategies[0], symbols=["GOOG"])
    save_config(change(config, strategies=[config.strategies[1], sma]), path)
    assert "max_capital: 0.4      # share of equity" in read(path)
    assert load_config(path).strategies[1].symbols == ["GOOG"]


def test_new_keys_are_placed_with_their_neighbours():
    path = temp_copy(COMMENTED)
    config = load_config(path)
    risk = dataclasses.replace(config.risk, max_allocation=0.2)
    save_config(change(config, risk=risk), path)
    text = read(path)
    assert text.index("max_allocation: 0.2") < text.index("target_volatility")
    assert text.index("max_allocation") > text.index("risk:")


if __name__ == "__main__":
    sys.exit(1 if run_tests(globals(), "config writer") else 0)
