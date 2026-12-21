"""Settings screen (M3 step 8a): mode, data defaults and ports, plus DataConfig's own checks."""
import asyncio
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # project root
import httpx

from tests._helpers import *
from models.app_config import DataConfig
from service.app import create_app
from storage.run_store import RunStore
from ui.api import EngineClient, ServiceError
from ui.settings import config_from_form, form_from_config, has_changes, mode_options, restart_needed
from utils.config_loader import ConfigError, load_config

FILE = """\
mode: backtest            # backtest | paper | live
data:
  interval: 1d
  period: 5y
strategies:
  - class: RsiStrategy
    symbols: [AAA]
"""


def setup(text=FILE):
    folder = tempfile.mkdtemp()
    path = os.path.join(folder, "autotrade.yaml")
    with open(path, "w") as f:
        f.write(text)
    app = create_app(config_path=path, store=RunStore(os.path.join(folder, "t.db")), log_dir=folder)
    engine = EngineClient("http://service", transport=httpx.ASGITransport(app=app))
    return engine, path, asyncio.run(engine.get_config())


def read(path):
    with open(path) as f:
        return f.read()


# ------------------------------------------------------------- the form
def test_form_round_trip():
    _, _, config = setup()
    form = form_from_config(config)
    assert form == {"mode": "backtest", "period": "5y", "interval": "1d", "port": 8765, "ui_port": 8080}
    assert config_from_form(config, form) == config and not has_changes(config, form)


def test_ports_become_whole_numbers():
    _, _, config = setup()
    form = form_from_config(config)
    form["ui_port"] = 8081.0                                        # ui.number gives floats
    updated = config_from_form(config, form)
    assert updated["service"]["ui_port"] == 8081 and isinstance(updated["service"]["ui_port"], int)
    form["ui_port"] = 80.5
    assert has_changes(config, form)                               # half-typed: unsaved, not a crash


def test_only_backtest_mode_can_be_picked_for_now():
    assert list(mode_options("backtest")) == ["backtest"]
    assert list(mode_options("paper")) == ["backtest", "paper"]   # a hand-set mode still shows


def test_restart_needed_only_for_ports():
    _, _, config = setup()
    form = form_from_config(config)
    form["period"] = "2y"
    assert not restart_needed(config, config_from_form(config, form))
    form["ui_port"] = 8081
    assert restart_needed(config, config_from_form(config, form))


# ------------------------------------------------------------- saving through the service
def test_save_changes_only_the_edited_lines():
    engine, path, config = setup()
    form = form_from_config(config)
    form["period"], form["ui_port"] = "2y", 8081
    asyncio.run(engine.save_config(config_from_form(config, form)))
    text = read(path)
    assert "period: 2y" in text and "mode: backtest            # backtest | paper | live" in text
    assert text.endswith("service:\n  ui_port: 8081\n")            # only the changed port is added
    assert load_config(path).service.ui_port == 8081


def test_clashing_ports_refused_with_a_clean_message():
    engine, path, config = setup()
    form = form_from_config(config)
    form["ui_port"] = 8765
    try:
        asyncio.run(engine.save_config(config_from_form(config, form)))
        raise AssertionError("expected a refusal")
    except ServiceError as e:
        assert str(e) == "service: port and ui_port must be different"
    assert read(path) == FILE


# ------------------------------------------------------------- DataConfig's own checks
def test_data_config_checks():
    DataConfig()
    for interval in ("1d", "1h", "1wk"):
        DataConfig(interval=interval)
    bad = [dict(interval="90m"), dict(interval="daily"), dict(period="3y"), dict(source="alpaca")]
    for kwargs in bad:
        try:
            DataConfig(**kwargs)
            raise AssertionError(f"expected {kwargs} to be refused")
        except ValueError:
            pass


def test_data_errors_read_cleanly_from_the_file():
    path = os.path.join(tempfile.mkdtemp(), "autotrade.yaml")
    with open(path, "w") as f:
        f.write("data:\n  period: 3y\nstrategies:\n  - class: RsiStrategy\n    symbols: [AAA]\n")
    try:
        load_config(path)
        raise AssertionError("expected ConfigError")
    except ConfigError as e:
        assert str(e) == "data: period must be one of 1d, 5d, 1mo, 3mo, 6mo, 1y, 2y, 5y, 10y, max, got '3y'"


def test_section_errors_dont_repeat_the_section_name():
    for extra in ("portfolio:\n  initial_cash: 0\n", "service:\n  port: 8080\n", "risk:\n  max_allocation: 3\n"):
        path = os.path.join(tempfile.mkdtemp(), "autotrade.yaml")
        with open(path, "w") as f:
            f.write(extra + "strategies:\n  - class: RsiStrategy\n    symbols: [AAA]\n")
        try:
            load_config(path)
            raise AssertionError(f"expected ConfigError for {extra!r}")
        except ConfigError as e:
            section = extra.split(":")[0]
            assert str(e).startswith(section + ": ") and f"{section}." not in str(e) and f"{section}: {section}" not in str(e)


if __name__ == "__main__":
    sys.exit(1 if run_tests(globals(), "UI settings") else 0)
