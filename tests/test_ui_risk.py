"""Portfolio & Risk screen (M3 step 7b): units, switched-off limits, saving, and RiskConfig's own checks."""
import asyncio
import dataclasses
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # project root
import httpx

from tests._helpers import *
from models.app_config import RiskConfig
from service.app import create_app
from storage.run_store import RunStore
from ui.api import EngineClient, ServiceError
from ui.risk import config_from_form, form_from_config, from_screen, has_changes, to_screen
from utils.config_loader import ConfigError, load_config, save_config

FILE = """\
portfolio:
  initial_cash: 100000
  commission: 0.0         # per trade, $
  slippage_bps: 5
risk:
  target_volatility: 0.25
  limits:
    max_positions: 10
    max_order_pct: 0.30   # written as 0.30
    max_price_move: 0.05
    daily_loss: 0.03
    max_drawdown: 0.15
strategies:
  - class: RsiStrategy
    symbols: [AAA]
"""


def setup():
    folder = tempfile.mkdtemp()
    path = os.path.join(folder, "autotrade.yaml")
    with open(path, "w") as f:
        f.write(FILE)
    app = create_app(config_path=path, store=RunStore(os.path.join(folder, "t.db")), log_dir=folder)
    engine = EngineClient("http://service", transport=httpx.ASGITransport(app=app))
    return engine, path, asyncio.run(engine.get_config())


def read(path):
    with open(path) as f:
        return f.read()


# ------------------------------------------------------------- units
def test_percent_round_trip_is_exact():
    for value in (0.3, 0.05, 0.03, 0.15, 0.25, 0.333, 0.1):
        assert from_screen(to_screen(value, "pct"), "pct") == value      # 0.3 -> 30 -> 0.3, never 0.30000000000000004


def test_screen_units():
    assert to_screen(0.25, "pct") == 25 and to_screen(5.0, "bps") == 5.0 and to_screen(None, "pct") is None
    assert from_screen(12, "pct") == 0.12 and from_screen(10.0, "count") == 10 and isinstance(from_screen(10.0, "count"), int)
    assert from_screen(None, "money") is None and from_screen("", "pct") is None


def test_counts_must_be_whole():
    try:
        from_screen(2.5, "count")
        raise AssertionError("expected ValueError")
    except ValueError as e:
        assert "whole number" in str(e)


# ------------------------------------------------------------- the form
def test_form_shows_percents_and_limits():
    _, _, config = setup()
    form = form_from_config(config)
    assert form["portfolio"]["initial_cash"] == 100000 and form["portfolio"]["slippage_bps"] == 5
    assert form["sizing"]["target_volatility"] == 25 and form["sizing"]["max_allocation"] == 25
    assert form["limits"]["max_order_pct"] == {"on": True, "value": 30}
    assert form["limits"]["max_errors"] == {"on": True, "value": 3}


def test_unchanged_form_is_the_saved_config():
    _, _, config = setup()
    form = form_from_config(config)
    assert config_from_form(config, form) == config and not has_changes(config, form)


def test_switched_off_limit_is_null_and_comes_back_with_its_default():
    _, _, config = setup()
    form = form_from_config(config)
    form["limits"]["daily_loss"]["on"] = False
    off = config_from_form(config, form)
    assert off["risk"]["limits"]["daily_loss"] is None
    again = form_from_config(off)
    assert again["limits"]["daily_loss"] == {"on": False, "value": 3}    # the ADD value, ready to switch back on


def test_half_typed_number_counts_as_a_change():
    _, _, config = setup()
    form = form_from_config(config)
    form["limits"]["max_positions"]["value"] = 2.5
    assert has_changes(config, form)


# ------------------------------------------------------------- saving through the service
def test_save_changes_only_the_edited_lines():
    engine, path, config = setup()
    form = form_from_config(config)
    form["portfolio"]["commission"] = 1
    form["sizing"]["max_allocation"] = 20
    form["limits"]["daily_loss"]["on"] = False
    form["limits"]["max_drawdown"]["value"] = 12
    saved = asyncio.run(engine.save_config(config_from_form(config, form)))
    text = read(path)
    commission = next(line for line in text.splitlines() if "commission" in line)
    assert commission.split("#")[0].strip() == "commission: 1" and "# per trade, $" in commission   # comment kept
    assert "max_order_pct: 0.30   # written as 0.30" in text
    assert "daily_loss: null" in text and "max_drawdown: 0.12" in text
    assert text.index("max_allocation: 0.2") < text.index("target_volatility")   # placed with its neighbours
    assert not has_changes(saved, form_from_config(saved))
    loaded = load_config(path)
    assert loaded.risk.max_allocation == 0.2 and loaded.risk.limits.daily_loss is None


def test_bad_values_are_refused_and_the_file_kept():
    engine, path, config = setup()
    cases = [("sizing", "max_allocation", 150, "max_allocation"),
             ("sizing", "target_volatility", 0, "target_volatility"),
             ("sizing", "min_allocation", 30, "min_allocation"),
             ("portfolio", "initial_cash", 0, "initial_cash")]
    for section, key, value, words in cases:
        form = form_from_config(config)
        form[section][key] = value
        try:
            asyncio.run(engine.save_config(config_from_form(config, form)))
            raise AssertionError(f"expected {key}={value} to be refused")
        except ServiceError as e:
            assert e.status == 422 and words in str(e), (key, str(e))
    form = form_from_config(config)
    form["limits"]["max_order_pct"]["value"] = 150
    try:
        asyncio.run(engine.save_config(config_from_form(config, form)))
        raise AssertionError("expected a refusal")
    except ServiceError as e:
        assert "max_order_pct" in str(e)
    assert read(path) == FILE


# ------------------------------------------------------------- RiskConfig's own checks
def test_risk_config_checks():
    RiskConfig()                                                         # the defaults are valid
    bad = [dict(target_risk=0), dict(max_volatility=-1), dict(target_volatility=0), dict(max_allocation=1.5),
           dict(max_allocation=0), dict(min_allocation=0.3), dict(min_allocation=-0.1),
           dict(lookback=1), dict(lookback=2.5), dict(lookback=True)]
    for kwargs in bad:
        try:
            RiskConfig(**kwargs)
            raise AssertionError(f"expected {kwargs} to be refused")
        except ValueError:
            pass
    assert RiskConfig(lookback=60).lookback == 60


def test_risk_config_errors_read_cleanly_from_the_file():
    path = os.path.join(tempfile.mkdtemp(), "autotrade.yaml")
    with open(path, "w") as f:
        f.write("risk:\n  max_allocation: 3\nstrategies:\n  - class: RsiStrategy\n    symbols: [AAA]\n")
    try:
        load_config(path)
        raise AssertionError("expected ConfigError")
    except ConfigError as e:
        assert str(e).startswith("risk: max_allocation") and "risk: risk" not in str(e)


if __name__ == "__main__":
    sys.exit(1 if run_tests(globals(), "UI risk") else 0)
