"""RunStore (M2 step 7b): a saved run reads back with exactly the same numbers."""
import os
import sqlite3
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # project root
from tests._helpers import *
from models.assignment import Assignment
from risk.manager import RiskLimits
from storage.run_store import RunStore
from strategies.crossover import SmaCrossoverStrategy
from strategies.momentum import MacdStrategy
from tests.test_engine import ScriptedStrategy, run_assignments


def store():
    """A RunStore in a throwaway file, so tests never touch data/autotrade.db."""
    folder = tempfile.mkdtemp()
    return RunStore(os.path.join(folder, "test.db"))


def backtest(**options):
    data = {"AAA": make_prices(seed=1, bars=300), "BBB": make_prices(seed=2, bars=300)}
    a = [Assignment(SmaCrossoverStrategy(fast=10, slow=30), ["AAA"], max_capital=0.5), Assignment(MacdStrategy(), ["BBB"])]
    opts = dict(max_volatility=5.0, commission=1.0, slippage_bps=5)
    opts.update(options)
    return run_assignments(a, data, **opts)


# ------------------------------------------------------------- the round trip
def test_trades_read_back_identical():
    results, p = backtest()
    s = store()
    run_id = s.save_run(results)
    assert p.trades and s.load_trades(run_id) == p.trades          # every field, every float, exactly


def test_equity_curve_reads_back_identical():
    results, p = backtest()
    s = store()
    equity = s.load_equity(s.save_run(results))
    assert list(equity.index) == [x.date for x in p.history]
    assert list(equity) == [x.equity for x in p.history]


def test_orders_and_fills_read_back():
    results, _ = backtest()
    s = store()
    run_id = s.save_run(results)
    orders, fills = s.load_orders(run_id), s.load_fills(run_id)
    assert [(o["id"], o["symbol"], o["side"], o["status"]) for o in orders] == \
           [(o.id, o.symbol, o.side, o.status) for o in results.orders]
    assert [(f["order_id"], f["price"], f["shares"]) for f in fills] == \
           [(f.order_id, f.price, f.shares) for f in results.fills]


def test_risk_events_read_back():
    results, _ = backtest(risk_limits=RiskLimits(max_order_pct=0.05), max_allocation=1.0, target_risk=5.0)
    assert results.risk_events
    s = store()
    events = s.load_risk_events(s.save_run(results))
    assert [(e["limit"], e["what"]) for e in events] == [(l, w) for _, l, w in results.risk_events]


def test_snapshots_store_only_held_positions():
    results, _ = backtest()
    s = store()
    run_id = s.save_run(results)
    db = sqlite3.connect(s.path)
    rows = db.execute("SELECT positions FROM snapshots WHERE run_id = ?", (run_id,)).fetchall()
    import json
    held = [json.loads(r[0]) for r in rows]
    assert held[0] == {}                                          # nothing held on the first bar
    assert any(held) and all(p["shares"] > 0 for snap in held for p in snap.values())


# ------------------------------------------------------------- the runs table
def test_run_summary():
    results, p = backtest()
    s = store()
    run = s.load_run(s.save_run(results, source="config", config={"mode": "backtest", "note": "test"}))
    assert run["mode"] == "backtest" and run["source"] == "config" and run["status"] == "finished"
    assert run["initial_cash"] == results.initial_cash and run["final_equity"] == p.history[-1].equity
    assert run["first_bar"].startswith(str(p.history[0].date.date()))
    assert run["config"] == {"mode": "backtest", "note": "test"}
    assert run["strategies"] == sorted([SmaCrossoverStrategy(fast=10, slow=30).label + "@1d", MacdStrategy().label + "@1d"])


def test_config_dataclass_is_stored_as_json():
    from utils.config_loader import load_config
    with tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False) as f:
        f.write("strategies:\n  - class: RsiStrategy\n    symbols: [AAA]\n    max_capital: 0.5\n")
    config = load_config(f.name)
    results, _ = backtest()
    s = store()
    stored = s.load_run(s.save_run(results, config=config))["config"]
    assert stored["strategies"][0]["class_name"] == "RsiStrategy"
    assert stored["risk"]["limits"]["max_positions"] == 10


def test_runs_listed_newest_first_and_kept_apart():
    results, _ = backtest()
    s = store()
    first, second = s.save_run(results, source="script"), s.save_run(results, source="config")
    assert [r["id"] for r in s.list_runs()] == [second, first]
    assert len(s.load_trades(first)) == len(s.load_trades(second)) == len(results.stats.trades)


def test_missing_run():
    try:
        store().load_run(999)
        raise AssertionError("expected KeyError")
    except KeyError:
        pass


def test_delete_removes_everything_belonging_to_the_run():
    results, _ = backtest()
    s = store()
    keep, gone = s.save_run(results), s.save_run(results)
    s.delete_run(gone)
    assert [r["id"] for r in s.list_runs()] == [keep]
    assert s.load_trades(gone) == [] and len(s.load_equity(gone)) == 0 and s.load_orders(gone) == []
    assert s.load_trades(keep)


def test_store_survives_reopening():
    results, p = backtest()
    s = store()
    run_id = s.save_run(results)
    again = RunStore(s.path)                                     # schema creation is harmless the second time
    assert again.load_trades(run_id) == p.trades


# ------------------------------------------------------------- trades closed by a signal vs at the end
def test_trades_closed_at_the_end_are_marked():
    data = {"AAA": make_prices(seed=1, bars=150)}
    results, p = run_assignments([Assignment(ScriptedStrategy({40: 1, 80: -1, 100: 1}), ["AAA"])], data, max_volatility=5.0)
    s = store()
    run_id = s.save_run(results)
    db = sqlite3.connect(s.path)
    closed_by = [r[0] for r in db.execute("SELECT closed_by FROM trades WHERE run_id = ? ORDER BY rowid", (run_id,))]
    assert closed_by == ["signal", "end of data"]


def test_empty_run_saves_cleanly():
    data = {"AAA": make_prices(seed=1, bars=100)}
    results, _ = run_assignments([Assignment(ScriptedStrategy({}), ["AAA"])], data, max_volatility=5.0)
    s = store()
    run_id = s.save_run(results)
    assert s.load_trades(run_id) == [] and len(s.load_equity(run_id)) == 100


def test_a_failed_save_leaves_nothing_behind():
    """All of a run is written in one transaction: an error part-way stores nothing."""
    results, _ = backtest()
    results.stats.trades.append(None)                            # breaks the trades insert, after the run row
    s = store()
    try:
        s.save_run(results)
        raise AssertionError("expected the save to fail")
    except Exception:
        pass
    assert s.list_runs() == []


# ------------------------------------------------------------- headline numbers (M3 step 3)
def test_metrics_stored_with_the_run():
    results, _ = backtest()
    s = store()
    run = s.load_run(s.save_run(results))
    assert run["metrics"] == results.summary()
    assert s.list_runs()[0]["metrics"]["trades"] == results.stats.trade_count


def test_old_database_gains_the_metrics_column():
    """A data/autotrade.db made in M2 (no metrics column) is upgraded in place, and its runs still load."""
    path = os.path.join(tempfile.mkdtemp(), "old.db")
    db = sqlite3.connect(path)
    db.executescript(RunStore.__init__.__globals__["SCHEMA"].replace(
        ",\n    metrics       TEXT                    -- JSON: RunResults.summary()", ""))
    db.execute("INSERT INTO runs (started_at, mode, source, status, initial_cash) VALUES ('2026-12-01', 'backtest', 'script', 'finished', 1000)")
    db.commit()
    db.close()
    s = RunStore(path)
    assert s.load_run(1)["metrics"] == {}                        # old run: no numbers, but no error
    results, _ = backtest()
    assert s.load_run(s.save_run(results))["metrics"]["trades"] == results.stats.trade_count


def test_benchmark_curve_stored_with_the_run():
    results, _ = backtest()
    s = store()
    bench = s.load_benchmark(s.save_run(results))
    assert list(bench.index) == list(results.benchmark.equity.index)
    assert list(bench) == [float(v) for v in results.benchmark.equity]


if __name__ == "__main__":
    sys.exit(1 if run_tests(globals(), "RunStore") else 0)
