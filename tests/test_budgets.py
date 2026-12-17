"""Budget sizing (M2 step 4): max_capital split across a strategy's symbols, sized by volatility inside each slice."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # project root
from tests._helpers import *
from backtest.engine import BacktestEngine
from backtest.loop import TradingLoop
from models.assignment import Assignment
from risk.allocation import Allocator
from strategies.momentum import MacdStrategy, RsiStrategy
from tests.test_engine import ScriptedStrategy, run_assignments


def close_to(a, b, tol=1e-9):
    return abs(a - b) < tol


# ------------------------------------------------------------- the formula
def test_calm_stock_fills_its_whole_slice():
    a = Allocator(target_volatility=0.25, max_allocation=1.0)
    assert close_to(a.calculate(0.20, budget=0.10), 0.10)        # below target: whole slice
    assert close_to(a.calculate(0.25, budget=0.10), 0.10)        # at target: whole slice


def test_volatile_stock_fills_part_of_its_slice():
    a = Allocator(target_volatility=0.25, max_allocation=1.0)
    assert close_to(a.calculate(0.50, budget=0.10), 0.05)        # twice the target: half the slice
    assert close_to(a.calculate(0.40, budget=0.20), 0.125)


def test_max_allocation_still_caps_a_budgeted_position():
    a = Allocator(target_volatility=0.25, max_allocation=0.25)
    assert close_to(a.calculate(0.10, budget=0.60), 0.25)


def test_max_volatility_still_blocks_a_budgeted_position():
    a = Allocator(target_volatility=0.25, max_volatility=0.50, max_allocation=1.0)
    assert a.calculate(0.80, budget=0.30) == 0.0


def test_no_budget_keeps_the_old_formula():
    a = Allocator(target_risk=0.02, target_volatility=0.25, max_allocation=1.0)
    assert close_to(a.calculate(0.20), 0.10)                     # 0.02 / 0.20, target_volatility unused
    assert close_to(a.calculate(0.20, budget=None), 0.10)


def test_target_volatility_must_be_positive():
    for bad in (0, -0.1, "high"):
        try:
            Allocator(target_volatility=bad)
            raise AssertionError(f"expected ValueError for {bad!r}")
        except (ValueError, TypeError):
            pass


# ------------------------------------------------------------- slices
def test_slice_splits_the_budget_equally():
    assert close_to(TradingLoop._slice(Assignment(RsiStrategy(), ["A", "B", "C"], max_capital=0.3)), 0.1)
    assert close_to(TradingLoop._slice(Assignment(RsiStrategy(), ["A"], max_capital=0.4)), 0.4)
    assert TradingLoop._slice(Assignment(RsiStrategy(), ["A", "B"])) is None


def test_budgeted_position_size_in_a_backtest():
    """One buy: shares x entry price should equal equity x slice x min(1, target_vol / vol)."""
    df = make_prices(seed=1, bars=120, daily_vol=0.01)
    strategy = ScriptedStrategy({60: 1, 100: -1})
    results, p = run_assignments([Assignment(strategy, ["AAA", "BBB"], max_capital=0.5)],
                                 {"AAA": df, "BBB": make_prices(seed=2, bars=120)},
                                 max_volatility=5.0, max_allocation=1.0, target_volatility=0.25)
    from risk.riskclass import Risk
    t = next(t for t in p.trades if t.symbol == "AAA")
    vol = Risk().volatility(df, t.entry_date)
    equity_before = next(s.equity for s in reversed(p.history) if s.date < t.entry_date)
    expected = equity_before * 0.25 * min(1.0, 0.25 / vol)        # slice = 0.5 / 2 symbols
    assert close_to(t.shares * t.entry_price, expected, 1e-6)


def test_budgets_raise_exposure_for_calm_stocks():
    data = {"AAA": make_prices(seed=1, bars=300, daily_vol=0.008)}
    s = ScriptedStrategy({60: 1, 250: -1})
    _, unbudgeted = run_assignments([Assignment(s, ["AAA"])], data, max_volatility=5.0)
    _, budgeted = run_assignments([Assignment(s, ["AAA"], max_capital=0.5)], data, max_volatility=5.0, max_allocation=1.0)
    size = lambda p: p.trades[0].shares * p.trades[0].entry_price
    assert size(budgeted) > size(unbudgeted)


# ------------------------------------------------------------- engine and results
def test_engine_budgets_sum_merged_duplicates():
    assignments = [Assignment(RsiStrategy(), ["A"], max_capital=0.2),
                   Assignment(RsiStrategy(), ["B"], max_capital=0.3),
                   Assignment(MacdStrategy(), ["C"], max_capital=0.4)]
    b = BacktestEngine._budgets(assignments)
    assert close_to(b[RsiStrategy().label + "@1d"], 0.5)
    assert close_to(b[MacdStrategy().label + "@1d"], 0.4)


def test_engine_budget_is_none_when_any_merged_entry_has_none():
    b = BacktestEngine._budgets([Assignment(RsiStrategy(), ["A"], max_capital=0.2), Assignment(RsiStrategy(), ["B"])])
    assert b[RsiStrategy().label + "@1d"] is None


def test_results_carry_budgets_and_return_on_budget():
    data = {"AAA": make_prices(seed=1, bars=300), "BBB": make_prices(seed=2, bars=300)}
    rsi, macd = RsiStrategy(period=7, oversold=40, overbought=60), MacdStrategy()
    a = [Assignment(rsi, ["AAA"], max_capital=0.4), Assignment(macd, ["BBB"])]
    results, _ = run_assignments(a, data, max_volatility=5.0)
    assert close_to(results.budgets[a[0].label], 0.4)
    assert results.budgets[a[1].label] is None
    r = results.budget_return(a[0].label)
    assert r is not None
    assert close_to(r, results.by_strategy[a[0].label].total_return / (0.4 * results.initial_cash))
    assert results.budget_return(a[1].label) is None
    assert results.budget_return("NoSuchStrategy@1d") is None


def test_strategy_benchmark_is_sized_on_the_budget():
    data = {"AAA": make_prices(seed=1, bars=200)}
    a = Assignment(MacdStrategy(), ["AAA"], max_capital=0.25)
    results, _ = run_assignments([a], data, max_volatility=5.0, initial_cash=10_000)
    strategy_curve, portfolio_curve = results.strategy_benchmarks[a.label].equity, results.benchmark.equity
    assert close_to(float((strategy_curve / portfolio_curve).max()), 0.25, 1e-9)   # a quarter of the cash, at every bar
    assert close_to(float((strategy_curve / portfolio_curve).min()), 0.25, 1e-9)
    assert close_to(results.strategy_benchmarks[a.label].total_return, results.benchmark.total_return, 1e-12)


def test_table_shows_return_on_budget_and_n_a_without_one():
    data = {"AAA": make_prices(seed=1, bars=300), "BBB": make_prices(seed=2, bars=300)}
    rsi, macd = RsiStrategy(period=7, oversold=40, overbought=60), MacdStrategy()
    results, _ = run_assignments([Assignment(rsi, ["AAA"], max_capital=0.4), Assignment(macd, ["BBB"])],
                                 data, max_volatility=5.0)
    table = results.strategy_table()
    rows = {line.split()[0]: line for line in table.splitlines()[2:]}
    assert f"{results.budget_return(rsi.label + '@1d'):.1%}" in rows[rsi.label + "@1d"]
    assert "n/a" in rows[macd.label + "@1d"]
    str(results)


def test_zero_return_on_budget_shows_as_zero_not_n_a():
    """A budgeted strategy that made no trades has a return of 0%, which is not 'no budget'."""
    data = {"AAA": make_prices(seed=1, bars=200)}
    s = ScriptedStrategy({})
    results, _ = run_assignments([Assignment(s, ["AAA"], max_capital=0.3)], data, max_volatility=5.0)
    results.by_strategy[s.label + "@1d"] = results.stats         # a strategy with zero trades
    assert results.budget_return(s.label + "@1d") == 0.0
    assert "n/a" not in results.strategy_table().splitlines()[2]


# ------------------------------------------------------------- config
def test_target_volatility_flows_from_yaml():
    import tempfile
    from utils.config_loader import load_config
    text = "risk: {target_volatility: 0.3}\nstrategies:\n  - class: RsiStrategy\n    symbols: [AAA]\n    max_capital: 0.5\n"
    with tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False) as f:
        f.write(text)
    c = load_config(f.name)
    assert c.risk.target_volatility == 0.3
    assert BacktestEngine.from_config(c).allocator.target_volatility == 0.3


if __name__ == "__main__":
    sys.exit(1 if run_tests(globals(), "Budgets") else 0)
