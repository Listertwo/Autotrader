"""Profit by strategy and symbol (Dec 22): curves per symbol, stored, served and charted."""
import asyncio
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # project root
import httpx

from tests._helpers import *
from models.assignment import Assignment
from service.app import create_app
from storage.run_store import RunStore
from strategies.crossover import SmaCrossoverStrategy
from strategies.momentum import RsiStrategy
from tests.test_engine import ScriptedStrategy, run_assignments
from ui.api import EngineClient
from ui.backtest import pnl_chart, short_label

DATA = {"AAA": make_prices(seed=1, bars=300), "BBB": make_prices(seed=2, bars=300), "CCC": make_prices(seed=3, bars=300)}


def backtest():
    a = [Assignment(SmaCrossoverStrategy(fast=10, slow=30), ["AAA", "BBB"], max_capital=0.5),
         Assignment(RsiStrategy(), ["CCC"], max_capital=0.3)]
    return run_assignments(a, DATA, max_volatility=5.0, commission=1.0, slippage_bps=5)


# ------------------------------------------------------------- the engine's curves
def test_every_traded_symbol_gets_a_curve():
    results, p = backtest()
    traded = {(t.strategy, t.symbol) for t in p.trades}
    assert set(results.symbol_pnl_curves) == traded


def test_symbol_curves_add_up_to_their_strategy():
    results, _ = backtest()
    for label, curve in results.pnl_curves.items():
        parts = sum(c for (l, _), c in results.symbol_pnl_curves.items() if l == label)
        assert float((curve - parts).abs().max()) < 1e-6


def test_all_curves_add_up_to_the_portfolio_profit():
    results, p = backtest()
    total = sum(results.symbol_pnl_curves.values())
    profit = [h.equity - results.initial_cash for h in p.history]
    assert max(abs(a - b) for a, b in zip(total, profit)) < 1e-6        # commissions included, nothing lost


def test_a_symbol_curve_ends_at_its_trades_profit():
    results, p = backtest()
    for (label, symbol), curve in results.symbol_pnl_curves.items():
        closed = sum(t.profit for t in p.trades if t.strategy == label and t.symbol == symbol)
        assert abs(curve.iloc[-1] - closed) < 1e-6                     # everything is closed at the end of data


def test_no_trades_no_curves():
    results, _ = run_assignments([Assignment(ScriptedStrategy({}), ["AAA"])], DATA, max_volatility=5.0)
    assert results.symbol_pnl_curves == {}


# ------------------------------------------------------------- stored and read back
def test_curves_stored_and_read_back_exactly():
    results, _ = backtest()
    store = RunStore(os.path.join(tempfile.mkdtemp(), "t.db"))
    loaded = store.load_pnl_curves(store.save_run(results))
    assert list(loaded) == list(results.symbol_pnl_curves)              # same order
    for key, curve in results.symbol_pnl_curves.items():
        assert list(loaded[key]) == list(curve) and list(loaded[key].index) == list(curve.index)


def test_deleting_a_run_removes_its_curves():
    results, _ = backtest()
    store = RunStore(os.path.join(tempfile.mkdtemp(), "t.db"))
    run_id = store.save_run(results)
    store.delete_run(run_id)
    assert store.load_pnl_curves(run_id) == {}


# ------------------------------------------------------------- the service
def service():
    folder = tempfile.mkdtemp()
    path = os.path.join(folder, "autotrade.yaml")
    with open(path, "w") as f:
        f.write("strategies:\n  - class: SmaCrossoverStrategy\n    params: {fast: 10, slow: 30}\n    symbols: [AAA, BBB]\n"
                "    max_capital: 0.6\n  - class: RsiStrategy\n    symbols: [CCC]\n    max_capital: 0.3\n")
    app = create_app(config_path=path, store=RunStore(os.path.join(folder, "t.db")),
                     load_data=lambda s, p, i: {k: DATA[k] for k in s}, log_dir=folder)
    return EngineClient("http://service", transport=httpx.ASGITransport(app=app)), app


def test_pnl_endpoint_lines_up_and_adds_up():
    engine, app = service()

    async def flow():
        job = await engine.start_backtest()
        app.state.jobs.wait(job["id"])
        run_id = (await engine.backtest(job["id"]))["run_id"]
        return await engine.pnl(run_id), await engine.run(run_id)

    pnl, run = asyncio.run(flow())
    n = len(pnl["dates"])
    assert len(pnl["portfolio"]) == len(pnl["benchmark"]) == n == 300
    assert abs(pnl["portfolio"][-1] - (run["final_equity"] - run["initial_cash"])) < 1e-6
    for entry in pnl["strategies"].values():
        assert len(entry["total"]) == n and all(len(v) == n for v in entry["symbols"].values())
        assert all(abs(t - sum(v[i] for v in entry["symbols"].values())) < 1e-6 for i, t in enumerate(entry["total"]))
    summed = [sum(e["total"][i] for e in pnl["strategies"].values()) for i in range(n)]
    assert max(abs(a - b) for a, b in zip(summed, pnl["portfolio"])) < 1e-6
    json.dumps(pnl, allow_nan=False)


def test_pnl_for_an_unknown_run():
    engine, _ = service()
    r = asyncio.run(httpx.AsyncClient(transport=engine.transport, base_url="http://service").get("/runs/9/pnl"))
    assert r.status_code == 404


def test_runs_saved_before_curves_still_chart():
    engine, app = service()
    results, _ = backtest()
    results.symbol_pnl_curves = {}                                        # like a run saved before this change
    run_id = app.state.store.save_run(results)
    pnl = asyncio.run(engine.pnl(run_id))
    assert pnl["strategies"] == {} and len(pnl["portfolio"]) == 300
    assert [s["name"] for s in pnl_chart(pnl)["series"]] == ["Portfolio"]


# ------------------------------------------------------------- the chart
PNL = {"dates": ["2025-01-02T00:00:00", "2025-01-03T00:00:00"], "portfolio": [0.0, 120.0], "benchmark": [None, 300.0],
       "strategies": {"SmaCrossoverStrategy(10,30)@1d": {"total": [0.0, 100.0], "symbols": {"AAA": [0.0, 70.0], "BBB": [0.0, 30.0]}},
                      "RsiStrategy(14,30,70)@1h": {"total": [0.0, 20.0], "symbols": {"CCC": [0.0, 20.0]}}}}


def test_short_labels():
    assert short_label("SmaCrossoverStrategy(10,30)@1d") == "SmaCrossover(10,30)"
    assert short_label("RsiStrategy(14,30,70)@1h") == "Rsi(14,30,70)@1h"          # non-daily intervals stay visible


def test_chart_series_and_what_starts_hidden():
    options = pnl_chart(PNL)
    names = [s["name"] for s in options["series"]]
    assert names == ["Portfolio", "SmaCrossover(10,30)", "SmaCrossover(10,30) · AAA", "SmaCrossover(10,30) · BBB",
                     "Rsi(14,30,70)@1h", "Rsi(14,30,70)@1h · CCC"]
    assert "Buy & hold" not in names                                      # it stays on the equity chart
    assert options["legend"]["selected"] == {"SmaCrossover(10,30) · AAA": False, "SmaCrossover(10,30) · BBB": False,
                                             "Rsi(14,30,70)@1h · CCC": False}


def test_symbols_share_their_strategys_colour_but_not_its_dash():
    s = {x["name"]: x["lineStyle"] for x in pnl_chart(PNL)["series"]}
    assert s["SmaCrossover(10,30) · AAA"]["color"] == s["SmaCrossover(10,30)"]["color"] != s["Rsi(14,30,70)@1h"]["color"]
    assert s["SmaCrossover(10,30) · AAA"]["type"] != s["SmaCrossover(10,30) · BBB"]["type"]
    assert s["Portfolio"]["width"] > s["SmaCrossover(10,30)"]["width"] > s["SmaCrossover(10,30) · AAA"]["width"]


def test_chart_has_one_axis_and_travels_as_json():
    options = pnl_chart(PNL)
    assert isinstance(options["yAxis"], dict)
    json.dumps(options, allow_nan=False)


if __name__ == "__main__":
    sys.exit(1 if run_tests(globals(), "P&L curves") else 0)
