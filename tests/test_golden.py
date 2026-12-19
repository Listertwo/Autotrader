"""
Golden master: fixed backtests whose trades and equity curve must not change.

The M2 refactor (TradingLoop, Broker/SimBroker, DataFeed) must reproduce these numbers exactly.
If a change is MEANT to alter results, regenerate the baseline deliberately:
    python tests/golden/make_baseline.py
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # project root
from tests._helpers import *
from backtest.engine import BacktestEngine
from models.assignment import Assignment
from strategies.crossover import SmaCrossoverStrategy, EmaCrossoverStrategy
from strategies.momentum import RsiStrategy, MacdStrategy, StochasticStrategy
from risk.manager import RiskLimits

BASELINE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "golden", "baseline.json")
TOL = 1e-6

SCENARIOS = {
    # Two strategies, costs, a symbol with missing days and one that starts late
    "mixed_with_costs": dict(
        assignments=lambda: [
            Assignment(SmaCrossoverStrategy(fast=10, slow=30), ["AAA", "BBB"]),
            Assignment(RsiStrategy(), ["CCC"]),
            Assignment(MacdStrategy(), ["DDD"]),
        ],
        options=dict(initial_cash=10_000, commission=1.0, slippage_bps=5, max_volatility=5.0),
    ),
    # Large positions so cash runs short and config order decides who buys
    "cash_contention": dict(
        assignments=lambda: [
            Assignment(EmaCrossoverStrategy(fast=5, slow=20), ["CCC", "AAA"]),
            Assignment(StochasticStrategy(), ["BBB", "DDD"]),
        ],
        options=dict(initial_cash=10_000, commission=0.0, slippage_bps=10, max_allocation=1.0, target_risk=5.0, max_volatility=5.0),
    ),
    # Budgets (M2 step 4): max_capital split across symbols, sized by volatility inside each slice;
    # one merged pair adds its budgets; one entry has no budget and keeps the old sizing
    "budgets": dict(
        assignments=lambda: [
            Assignment(SmaCrossoverStrategy(fast=10, slow=30), ["AAA", "BBB"], max_capital=0.4),
            Assignment(RsiStrategy(period=7, oversold=40, overbought=60), ["CCC"], max_capital=0.15),
            Assignment(RsiStrategy(period=7, oversold=40, overbought=60), ["DDD"], max_capital=0.15),
            Assignment(MacdStrategy(), ["EEE"]),
        ],
        options=dict(initial_cash=10_000, commission=1.0, slippage_bps=5, max_volatility=5.0,
                     max_allocation=0.5, target_volatility=0.20),
    ),
    # RiskManager on (M2 step 5), with limits tightened so each kind fires on this data:
    # order caps, strategy budget room, a daily-loss halt and a drawdown halt
    "risk_limits": dict(
        assignments=lambda: [
            Assignment(EmaCrossoverStrategy(fast=5, slow=20), ["CCC", "AAA", "EEE"]),
            Assignment(StochasticStrategy(), ["BBB", "DDD"], max_capital=0.3),
        ],
        options=dict(initial_cash=10_000, commission=1.0, slippage_bps=5, max_volatility=5.0, max_allocation=1.0, target_risk=5.0,
                     risk_limits=RiskLimits(max_positions=3, max_order_pct=0.30, max_price_move=0.02, daily_loss=0.02, max_drawdown=0.10)),
    ),
    # Identical strategies merged under one label, default engine settings
    "merged_duplicates": dict(
        assignments=lambda: [
            Assignment(RsiStrategy(period=7, oversold=40, overbought=60), ["AAA"]),
            Assignment(RsiStrategy(period=7, oversold=40, overbought=60), ["BBB"]),
        ],
        options=dict(max_volatility=5.0),
    ),
}


# ------------------------------------------------------------- (de)serialising
def prices_to_json(df):
    return {"index": [d.strftime("%Y-%m-%d") for d in df.index],
            "columns": list(df.columns),
            "values": df.to_numpy().tolist()}


def prices_from_json(blob):
    return pd.DataFrame(blob["values"], index=pd.to_datetime(blob["index"]), columns=blob["columns"], dtype=float)


def run_scenario(name, data):
    """Run one scenario and reduce it to plain numbers that can be stored and compared."""
    from tests.test_engine import run_assignments
    spec = SCENARIOS[name]
    results, p = run_assignments(spec["assignments"](), {s: df.copy() for s, df in data.items()}, **spec["options"])
    return {
        "trades": [
            {"strategy": t.strategy, "symbol": t.symbol,
             "entry_date": t.entry_date.strftime("%Y-%m-%d"), "exit_date": t.exit_date.strftime("%Y-%m-%d"),
             "entry_price": t.entry_price, "exit_price": t.exit_price, "shares": t.shares, "profit": t.profit}
            for t in p.trades
        ],
        "equity": [[s.date.strftime("%Y-%m-%d"), s.equity] for s in p.history],
        "final_cash": p.cash,
        "by_strategy": {label: s.total_return for label, s in results.by_strategy.items()},
        "benchmark_return": results.benchmark.total_return,
        "budget_returns": {label: results.budget_return(label) for label in results.by_strategy},
        "strategy_benchmarks": {label: b.total_return for label, b in results.strategy_benchmarks.items()},
        "risk_events": [[d.strftime("%Y-%m-%d") if d is not None else None, limit, what] for d, limit, what in results.risk_events],
    }


def load_baseline():
    with open(BASELINE) as f:
        baseline = json.load(f)
    data = {s: prices_from_json(blob) for s, blob in baseline["prices"].items()}
    return baseline, data


def close(a, b):
    return abs(a - b) <= TOL * max(1.0, abs(a), abs(b))


def compare(name):
    baseline, data = load_baseline()
    want = baseline["scenarios"][name]
    got = run_scenario(name, data)

    assert len(got["trades"]) == len(want["trades"]), f"{name}: {len(got['trades'])} trades, baseline has {len(want['trades'])}"
    for i, (g, w) in enumerate(zip(got["trades"], want["trades"])):
        for key in ("strategy", "symbol", "entry_date", "exit_date"):
            assert g[key] == w[key], f"{name} trade {i}: {key} {g[key]!r} != baseline {w[key]!r}"
        for key in ("entry_price", "exit_price", "shares", "profit"):
            assert close(g[key], w[key]), f"{name} trade {i}: {key} {g[key]} != baseline {w[key]}"

    assert len(got["equity"]) == len(want["equity"]), f"{name}: {len(got['equity'])} snapshots, baseline has {len(want['equity'])}"
    for (gd, ge), (wd, we) in zip(got["equity"], want["equity"]):
        assert gd == wd and close(ge, we), f"{name}: equity on {gd} is {ge}, baseline {wd} {we}"

    assert close(got["final_cash"], want["final_cash"])
    assert got["by_strategy"].keys() == want["by_strategy"].keys()
    for label in want["by_strategy"]:
        assert close(got["by_strategy"][label], want["by_strategy"][label]), label
    assert close(got["benchmark_return"], want["benchmark_return"])
    if "risk_events" in want:                                             # recorded from M2 step 5 on
        assert got["risk_events"] == want["risk_events"], f"{name}: risk events differ from the baseline"
    for key in ("budget_returns", "strategy_benchmarks"):                 # recorded from M2 step 4 on
        if key in want:
            assert got[key].keys() == want[key].keys(), f"{name}: {key} labels differ"
            for label, w in want[key].items():
                g = got[key][label]
                assert (g is None and w is None) or close(g, w), f"{name}: {key}[{label}] {g} != baseline {w}"


def test_golden_mixed_with_costs():
    compare("mixed_with_costs")


def test_golden_cash_contention():
    compare("cash_contention")


def test_golden_merged_duplicates():
    compare("merged_duplicates")


def test_golden_budgets():
    compare("budgets")


def test_golden_risk_limits():
    compare("risk_limits")


def test_scenarios_without_limits_have_no_risk_events():
    """With no RiskLimits the manager must stay out of the way: that is what keeps the older scenarios unchanged."""
    baseline, _ = load_baseline()
    for name, s in baseline["scenarios"].items():
        if name != "risk_limits":
            assert s["risk_events"] == [], name


def test_risk_scenario_trips_each_kind_of_limit():
    baseline, _ = load_baseline()
    limits = " ".join(limit for _, limit, _ in baseline["scenarios"]["risk_limits"]["risk_events"])
    for kind in ("order capped", "strategy budget", "daily loss", "max drawdown"):
        assert kind in limits, f"the risk_limits scenario never trips {kind!r}"


def test_budget_scenario_uses_budgets():
    """The budgets scenario must exercise what it is for: a budgeted, a merged and an unbudgeted strategy."""
    baseline, _ = load_baseline()
    s = baseline["scenarios"]["budgets"]
    returns = s["budget_returns"]
    assert sum(r is not None for r in returns.values()) == 2, returns      # SMA and the merged RSI pair
    assert sum(r is None for r in returns.values()) == 1, returns          # MACD: no budget


def test_baseline_scenarios_actually_trade():
    """A baseline with no trades would pass vacuously."""
    baseline, _ = load_baseline()
    for name, s in baseline["scenarios"].items():
        assert len(s["trades"]) >= 5, f"{name} has only {len(s['trades'])} trades"
    contention = baseline["scenarios"]["cash_contention"]["trades"]
    assert len({t["strategy"] for t in contention}) == 2


if __name__ == "__main__":
    sys.exit(1 if run_tests(globals(), "Golden master") else 0)
