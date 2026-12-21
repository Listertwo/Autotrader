"""Backtest screen (M3 step 6a): the form's logic, the headline numbers and the chart's settings."""
import asyncio
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # project root
import httpx

from tests._helpers import *
from service.app import create_app
from storage.run_store import RunStore
from ui.api import EngineClient
from ui.backtest import (STRATEGY_COLUMNS, TRADE_COLUMNS, config_for_run, equity_chart, form_from_config,
                         metric_tiles, parse_symbols, percent, run_label, strategy_rows, strategy_title, trade_rows)
from utils.config_loader import parse_config

CONFIG = {
    "mode": "backtest",
    "portfolio": {"initial_cash": 10000.0, "commission": 0.0, "slippage_bps": 5.0},
    "risk": {}, "data": {"source": "yfinance", "interval": "1d", "period": "5y"},
    "strategies": [
        {"class": "SmaCrossoverStrategy", "enabled": True, "params": {"fast": 10, "slow": 30},
         "symbols": ["AAPL", "MSFT"], "max_capital": 0.5, "interval": None},
        {"class": "GoldenCrossStrategy", "enabled": True, "params": {}, "symbols": ["SPY"],
         "max_capital": 0.3, "interval": "1d"},
    ],
    "broker": {"name": None},
}


# ------------------------------------------------------------- the form
def test_parse_symbols():
    assert parse_symbols("aapl, msft  nvda") == ["AAPL", "MSFT", "NVDA"]
    assert parse_symbols(" goog,GOOG , ") == ["GOOG"]
    assert parse_symbols("") == []


def test_strategy_title():
    assert strategy_title(CONFIG["strategies"][0]) == "SmaCrossoverStrategy(fast=10, slow=30)"
    assert strategy_title(CONFIG["strategies"][1]) == "GoldenCrossStrategy"


def test_form_starts_from_the_saved_settings():
    form = form_from_config(CONFIG)
    assert (form["period"], form["interval"], form["initial_cash"]) == ("5y", "1d", 10000.0)
    assert [s["symbols"] for s in form["strategies"]] == ["AAPL, MSFT", "SPY"]
    assert all(s["enabled"] for s in form["strategies"])


def test_unchanged_form_gives_back_the_saved_settings():
    assert config_for_run(CONFIG, form_from_config(CONFIG)) == CONFIG


def test_form_changes_apply_to_the_run_only():
    form = form_from_config(CONFIG)
    form["period"], form["interval"], form["initial_cash"] = "2y", "1wk", 25000
    form["strategies"][0]["symbols"] = "goog"
    form["strategies"][1]["enabled"] = False
    run = config_for_run(CONFIG, form)
    assert run["data"]["period"] == "2y" and run["data"]["interval"] == "1wk"
    assert run["portfolio"]["initial_cash"] == 25000.0
    assert run["strategies"][0]["symbols"] == ["GOOG"] and run["strategies"][1]["enabled"] is False
    assert run["strategies"][1]["interval"] == "1wk"        # kept in step with the run's interval
    assert CONFIG["strategies"][0]["symbols"] == ["AAPL", "MSFT"]   # the saved settings are untouched
    parse_config(run)                                       # and the result is valid settings


def test_crossover_on_goog_is_valid_settings():
    """The M3 done check, as settings: SMA crossover on GOOG only."""
    form = form_from_config(CONFIG)
    form["strategies"][0]["symbols"] = "GOOG"
    form["strategies"][1]["enabled"] = False
    config = parse_config(config_for_run(CONFIG, form))
    assert [(s.class_name, s.symbols) for s in config.strategies if s.enabled] == [("SmaCrossoverStrategy", ["GOOG"])]


# ------------------------------------------------------------- the results
METRICS = {"total_return": 0.123, "cagr": 0.041, "sharpe_ratio": 0.87, "sharpe_rating": "Mediocre",
           "max_drawdown": -0.091, "trades": 25, "win_rate": 0.24, "exposure": 0.18, "risk_events": 2,
           "benchmark_return": -0.05, "benchmark_max_drawdown": -0.42}


def test_percent():
    assert percent(0.123) == "+12.3%" and percent(-0.05) == "-5.0%" and percent(0.24, signed=False) == "24.0%"
    assert percent(None) == "–"
    assert percent(-0.0001) == "+0.0%"                      # never "-0.0%"


def test_metric_tiles():
    tiles = {label: (value, note) for label, value, note in metric_tiles(METRICS)}
    assert tiles["Total return"] == ("+12.3%", "ahead of buy & hold (-5.0%)")
    assert tiles["Sharpe ratio"] == ("0.87", "Mediocre")
    assert tiles["Trades"] == ("25", "24.0% won")
    assert tiles["Time in market"] == ("18.0%", "2 risk events")


def test_metric_tiles_with_missing_numbers():
    sparse = dict(METRICS, trades=0, win_rate=None, sharpe_ratio=None, benchmark_return=None, benchmark_max_drawdown=None)
    tiles = {label: (value, note) for label, value, note in metric_tiles(sparse)}
    assert tiles["Trades"] == ("0", "none closed") and tiles["Sharpe ratio"][0] == "–"
    assert tiles["Total return"][1] == ""


def test_equity_chart_options():
    curve = {"dates": ["2025-01-02T00:00:00", "2025-01-03T00:00:00", "2025-01-06T00:00:00"],
             "equity": [10000.0, 10050.0, 9990.0], "benchmark": [None, 10000.0, 10100.0]}
    options = equity_chart(curve)
    assert options["xAxis"]["data"] == ["2025-01-02", "2025-01-03", "2025-01-06"]
    assert [s["name"] for s in options["series"]] == ["Portfolio", "Buy & hold"]
    assert options["series"][1]["data"][0] is None                      # a gap until the benchmark starts
    assert "yAxis" in options and not isinstance(options["yAxis"], list)  # one axis, never two
    json.dumps(options, allow_nan=False)                                 # must travel to the browser as JSON


# ------------------------------------------------------------- end to end through the service
def test_form_to_stored_run():
    folder = tempfile.mkdtemp()
    path = os.path.join(folder, "autotrade.yaml")
    with open(path, "w") as f:
        f.write("strategies:\n  - class: SmaCrossoverStrategy\n    params: {fast: 10, slow: 30}\n    symbols: [AAA]\n")
    app = create_app(config_path=path, store=RunStore(os.path.join(folder, "t.db")),
                     load_data=lambda s, p, i: make_universe(s, bars=300), log_dir=folder)
    engine = EngineClient("http://service", transport=httpx.ASGITransport(app=app))

    async def flow():
        config = await engine.get_config()
        form = form_from_config(config)
        form["strategies"][0]["symbols"] = "goog"
        job = await engine.start_backtest(config_for_run(config, form))
        app.state.jobs.wait(job["id"])
        run_id = (await engine.backtest(job["id"]))["run_id"]
        run = await engine.run(run_id)
        return run, equity_chart(await engine.equity(run_id)), metric_tiles(run["metrics"])

    run, chart, tiles = asyncio.run(flow())
    assert run["config"]["strategies"][0]["symbols"] == ["GOOG"]
    assert len(chart["xAxis"]["data"]) == 300 and len(tiles) == 6
    with open(path) as f:
        assert "GOOG" not in f.read()                                   # the run didn't save the form


# ------------------------------------------------------------- 6b: past runs, strategy and trade tables
def test_run_label():
    run = {"id": 3, "started_at": "2026-12-21T15:54:07", "strategies": ["RsiStrategy(14,30,70)@1d"],
           "metrics": {"total_return": -0.029}}
    assert run_label(run) == "Run 3 · 2026-12-21 15:54 · -2.9% · RsiStrategy(14,30,70)@1d"
    assert run_label({"id": 1, "started_at": None, "strategies": [], "metrics": {}}).endswith("– · no strategies")


def test_strategy_rows():
    metrics = {"by_strategy": {"A@1d": {"trades": 4, "win_rate": 0.5, "net_profit": 120.0, "budget_return": 0.02,
                                        "profit_factor": None, "max_drawdown_dollars": -80.0, "benchmark_return": 0.1}}}
    assert strategy_rows(metrics) == [{"strategy": "A@1d", "trades": 4, "win_rate": 0.5, "net_profit": 120.0,
                                       "budget_return": 0.02, "max_drawdown": -80.0, "benchmark_return": 0.1}]
    assert strategy_rows({}) == []


def test_trade_rows_newest_first_with_fraction_returns():
    trades = [
        {"strategy": "A", "symbol": "AAA", "entry_date": "2025-01-02T00:00:00", "exit_date": "2025-02-03T00:00:00",
         "entry_price": 10.0, "exit_price": 11.0, "shares": 5.0, "commission": 0.0, "profit": 5.0,
         "return_pct": 10.0, "holding_period": 32},
        {"strategy": "A", "symbol": "AAA", "entry_date": "2025-03-02T00:00:00", "exit_date": "2025-04-01T00:00:00",
         "entry_price": 11.0, "exit_price": 10.45, "shares": 5.0, "commission": 0.0, "profit": -2.75,
         "return_pct": -5.0, "holding_period": 30},
    ]
    rows = trade_rows(trades)
    assert [r["exit_date"] for r in rows] == ["2025-04-01", "2025-02-03"]
    assert rows[0]["return_pct"] == -0.05 and rows[1]["return_pct"] == 0.1     # percent units -> fractions
    assert len({r["id"] for r in rows}) == 2                                      # unique row keys


def test_table_columns_match_the_rows():
    strategy_fields = set(strategy_rows({"by_strategy": {"A": {"trades": 0, "win_rate": None, "net_profit": 0.0,
        "budget_return": None, "profit_factor": None, "max_drawdown_dollars": 0.0, "benchmark_return": None}}})[0])
    assert {c["field"] for c in STRATEGY_COLUMNS} == strategy_fields
    assert {c["field"] for c in TRADE_COLUMNS} <= set(trade_rows([{"strategy": "A", "symbol": "A",
        "entry_date": "2025-01-01", "exit_date": "2025-01-02", "entry_price": 1.0, "exit_price": 1.0, "shares": 1.0,
        "commission": 0.0, "profit": 0.0, "return_pct": 0.0, "holding_period": 1}])[0])
    assert all(c["sortable"] for c in STRATEGY_COLUMNS + TRADE_COLUMNS)


def test_runs_listed_opened_and_deleted_through_the_client():
    folder = tempfile.mkdtemp()
    path = os.path.join(folder, "autotrade.yaml")
    with open(path, "w") as f:
        f.write("strategies:\n  - class: SmaCrossoverStrategy\n    params: {fast: 10, slow: 30}\n    symbols: [AAA, BBB]\n")
    app = create_app(config_path=path, store=RunStore(os.path.join(folder, "t.db")),
                     load_data=lambda s, p, i: make_universe(s, bars=300), log_dir=folder)
    engine = EngineClient("http://service", transport=httpx.ASGITransport(app=app))

    async def flow():
        for _ in range(2):
            job = await engine.start_backtest()
            app.state.jobs.wait(job["id"])
        labels = [run_label(r) for r in await engine.runs()]
        trades = trade_rows(await engine.trades(1))
        rows = strategy_rows((await engine.run(1))["metrics"])
        await engine.delete_run(1)
        return labels, trades, rows, [r["id"] for r in await engine.runs()]

    labels, trades, rows, left = asyncio.run(flow())
    assert labels[0].startswith("Run 2 ·") and labels[1].startswith("Run 1 ·")
    assert trades and rows[0]["trades"] == len(trades)
    assert left == [2]


if __name__ == "__main__":
    sys.exit(1 if run_tests(globals(), "UI backtest") else 0)
