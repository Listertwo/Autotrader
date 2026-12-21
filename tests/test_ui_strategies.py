"""Strategies screen (M3 step 7a): editing strategies and saving them to autotrade.yaml."""
import asyncio
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # project root
import httpx

from tests._helpers import *
from service.app import create_app
from storage.run_store import RunStore
from ui.api import EngineClient, ServiceError
from ui.strategies import (budget_summary, change_class, config_with_strategies, editor_from_config, has_changes,
                           move, new_entry, strategies_for_save)
from utils.config_loader import load_config, parse_config

FILE = """\
portfolio:
  initial_cash: 100000
strategies:
  - class: SmaCrossoverStrategy
    enabled: true
    params: {fast: 10, slow: 30}   # tuned by hand
    symbols: [AAPL, MSFT, NVDA]
    max_capital: 0.33
  - class: GoldenCrossStrategy
    enabled: true
    symbols: [SPY]                 # the index
    max_capital: 0.33
"""


def service():
    folder = tempfile.mkdtemp()
    path = os.path.join(folder, "autotrade.yaml")
    with open(path, "w") as f:
        f.write(FILE)
    app = create_app(config_path=path, store=RunStore(os.path.join(folder, "t.db")), log_dir=folder)
    return EngineClient("http://service", transport=httpx.ASGITransport(app=app)), path


def setup():
    engine, path = service()

    async def load():
        return await engine.get_config(), {s["name"]: s for s in await engine.strategies()}
    config, catalog = asyncio.run(load())
    return engine, path, config, catalog


def read(path):
    with open(path) as f:
        return f.read()


# ------------------------------------------------------------- the editor's logic
def test_editor_shows_every_param_and_budgets_as_percent():
    _, _, config, catalog = setup()
    sma, golden = editor_from_config(config, catalog)
    assert sma["params"] == {"fast": 10, "slow": 30} and sma["budget"] == 33 and sma["symbols"] == "AAPL, MSFT, NVDA"
    assert golden["params"] == {"fast": 50, "slow": 200}                  # defaults filled in for display
    assert golden["written"] == []                                         # ...but the file didn't spell them out


def test_nothing_changed_means_nothing_to_save():
    _, _, config, catalog = setup()
    entries = editor_from_config(config, catalog)
    assert not has_changes(config, entries, catalog)
    assert strategies_for_save(entries, catalog) == config["strategies"]


def test_written_params_are_kept_and_defaults_stay_out():
    _, _, config, catalog = setup()
    entries = editor_from_config(config, catalog)
    entries[0]["params"]["fast"] = 20.0                                    # ui.number gives floats
    saved = strategies_for_save(entries, catalog)
    assert saved[0]["params"] == {"fast": 20, "slow": 30}                  # slow kept: the file had it
    assert isinstance(saved[0]["params"]["fast"], int)
    assert saved[1]["params"] == {}                                        # GoldenCross still uses its defaults
    entries[1]["params"]["slow"] = 150
    assert strategies_for_save(entries, catalog)[1]["params"] == {"slow": 150}


def test_new_and_changed_strategies_write_all_params():
    _, _, _, catalog = setup()
    entry = new_entry("RsiStrategy", catalog)
    entry["symbols"] = "jpm"
    assert strategies_for_save([entry], catalog)[0]["params"] == {"period": 14, "oversold": 30, "overbought": 70}
    change_class(entry, "MacdStrategy", catalog)
    assert entry["params"] == {"fast": 12, "slow": 26, "signal": 9}
    assert strategies_for_save([entry], catalog)[0]["symbols"] == ["JPM"]


def test_blank_budget_means_none():
    _, _, config, catalog = setup()
    entries = editor_from_config(config, catalog)
    entries[1]["budget"] = None
    assert strategies_for_save(entries, catalog)[1]["max_capital"] is None
    entries[1]["budget"] = ""
    assert strategies_for_save(entries, catalog)[1]["max_capital"] is None


def test_move():
    entries = [{"n": 1}, {"n": 2}, {"n": 3}]
    move(entries, 2, -1)
    assert [e["n"] for e in entries] == [1, 3, 2]
    move(entries, 0, -1)                                                   # already first: nothing happens
    move(entries, 2, 1)                                                    # already last: nothing happens
    assert [e["n"] for e in entries] == [1, 3, 2]


def test_budget_summary():
    entries = [{"enabled": True, "budget": 40}, {"enabled": True, "budget": 33}, {"enabled": False, "budget": 50}]
    assert budget_summary(entries) == ("Budgets: 73% of equity set aside, 27% unassigned.", True)
    entries.append({"enabled": True, "budget": None})
    assert "shared by strategies without a budget" in budget_summary(entries)[0]
    entries[0]["budget"] = 80
    text, ok = budget_summary(entries)
    assert not ok and "113%" in text
    entries[0]["budget"] = "8x"
    assert budget_summary(entries)[1] is False                             # half-typed: no crash


def test_half_typed_number_counts_as_a_change():
    _, _, config, catalog = setup()
    entries = editor_from_config(config, catalog)
    entries[0]["params"]["fast"] = "2x"
    assert has_changes(config, entries, catalog)


# ------------------------------------------------------------- saving through the service
def test_save_edits_only_what_changed():
    engine, path, config, catalog = setup()
    entries = editor_from_config(config, catalog)
    entries[0]["params"]["fast"] = 20
    entries[0]["budget"] = 40
    asyncio.run(engine.save_config(config_with_strategies(config, entries, catalog)))
    text = read(path)
    assert "params: {fast: 20, slow: 30}   # tuned by hand" in text and "max_capital: 0.4\n" in text
    assert "symbols: [SPY]                 # the index" in text and "GoldenCrossStrategy\n    enabled: true" in text


def test_reordered_strategies_keep_their_own_lines():
    engine, path, config, catalog = setup()
    entries = editor_from_config(config, catalog)
    move(entries, 1, -1)
    asyncio.run(engine.save_config(config_with_strategies(config, entries, catalog)))
    text = read(path)
    assert text.index("GoldenCrossStrategy") < text.index("SmaCrossoverStrategy")
    assert "symbols: [SPY]                 # the index" in text                # its comment came with it
    assert "params: {fast: 10, slow: 30}   # tuned by hand" in text
    assert [s.class_name for s in load_config(path).strategies] == ["GoldenCrossStrategy", "SmaCrossoverStrategy"]


def test_added_and_removed_through_the_service():
    engine, path, config, catalog = setup()
    entries = editor_from_config(config, catalog)
    entries.pop(0)
    rsi = new_entry("RsiStrategy", catalog)
    rsi["symbols"], rsi["budget"] = "JPM", 20
    entries.append(rsi)
    asyncio.run(engine.save_config(config_with_strategies(config, entries, catalog)))
    saved = load_config(path)
    assert [(s.class_name, s.symbols, s.max_capital) for s in saved.strategies] == \
           [("GoldenCrossStrategy", ["SPY"], 0.33), ("RsiStrategy", ["JPM"], 0.2)]


def test_refused_save_leaves_the_file_alone():
    engine, path, config, catalog = setup()
    entries = editor_from_config(config, catalog)
    entries[0]["budget"] = 80                                              # 80 + 33 > 100
    try:
        asyncio.run(engine.save_config(config_with_strategies(config, entries, catalog)))
        raise AssertionError("expected the service to refuse")
    except ServiceError as e:
        assert e.status == 422 and "max_capital" in str(e)
    assert read(path) == FILE


def test_saved_settings_reload_into_an_unchanged_editor():
    engine, path, config, catalog = setup()
    entries = editor_from_config(config, catalog)
    entries[0]["params"]["fast"] = 15
    saved = asyncio.run(engine.save_config(config_with_strategies(config, entries, catalog)))
    assert not has_changes(saved, editor_from_config(saved, catalog), catalog)


if __name__ == "__main__":
    sys.exit(1 if run_tests(globals(), "UI strategies") else 0)
