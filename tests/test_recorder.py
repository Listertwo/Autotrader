"""RunRecorder (M2 step 7a): every order the loop submits is recorded with what became of it."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # project root
from tests._helpers import *
from models.assignment import Assignment
from models.order import Order
from risk.manager import RiskLimits
from storage.recorder import CANCELLED, FILLED, PENDING, REJECTED, RunRecorder
from tests.test_engine import ScriptedStrategy, run_assignments

OFF = dict(max_positions=None, max_order_pct=None, max_price_move=None, daily_loss=None, max_drawdown=None, max_errors=None)
D1, D2 = pd.Timestamp("2026-01-02"), pd.Timestamp("2026-01-05")


# ------------------------------------------------------------- the recorder alone
def test_submit_gives_sequential_ids_and_pending_status():
    r = RunRecorder()
    a, b = Order("AAA", "buy", "S@1d", D1), Order("BBB", "sell", "S@1d", D1)
    assert r.on_submit(a) == 1 and r.on_submit(b) == 2
    assert [(o.id, o.symbol, o.side, o.status) for o in r.orders] == [(1, "AAA", "buy", PENDING), (2, "BBB", "sell", PENDING)]


def test_identical_orders_are_kept_apart():
    """Two orders with the same fields are still two orders (dataclasses compare equal by value)."""
    r = RunRecorder()
    a, b = Order("AAA", "buy", "S@1d", D1), Order("AAA", "buy", "S@1d", D1)
    r.on_submit(a); r.on_submit(b)
    r.on_fill(b, D2, 100.0, 5)
    assert [o.status for o in r.orders] == [PENDING, FILLED]


def test_fill_reject_and_cancel():
    r = RunRecorder()
    a, b, c = (Order(s, "buy", "S@1d", D1) for s in ("AAA", "BBB", "CCC"))
    for o in (a, b, c):
        r.on_submit(o)
    r.on_fill(a, D2, 101.5, 12.5)
    r.on_reject(b, "strategy budget")
    r.on_cancel(c)
    assert [o.status for o in r.orders] == [FILLED, REJECTED, CANCELLED]
    assert r.orders[1].reason == "strategy budget" and "no later bar" in r.orders[2].reason
    f = r.fills[0]
    assert (f.order_id, f.date, f.price, f.shares) == (1, D2, 101.5, 12.5)


# ------------------------------------------------------------- inside a backtest
def run(script, data=None, **options):
    data = data or {"AAA": make_prices(seed=1, bars=150)}
    return run_assignments([Assignment(ScriptedStrategy(script), list(data))], data, max_volatility=5.0, **options)


def test_every_trade_has_a_buy_fill_and_a_sell_fill():
    results, p = run({40: 1, 80: -1, 100: 1, 130: -1})
    assert len(p.trades) == 2
    buys = [f for f in results.fills if results.orders[f.order_id - 1].side == "buy"]
    sells = [f for f in results.fills if results.orders[f.order_id - 1].side == "sell"]
    assert len(buys) == 2 and len(sells) == 2
    for t, b, s in zip(p.trades, buys, sells):
        assert (b.date, b.price) == (t.entry_date, t.entry_price) and abs(b.shares - t.shares) < 1e-9
        assert (s.date, s.price) == (t.exit_date, t.exit_price) and abs(s.shares - t.shares) < 1e-9


def test_order_dates_are_the_signal_bar_and_fills_the_next():
    df = make_prices(seed=1, bars=150)
    results, _ = run({40: 1, 80: -1}, {"AAA": df})
    assert [o.date for o in results.orders] == [df.index[40], df.index[80]]
    assert [f.date for f in results.fills] == [df.index[41], df.index[81]]


def test_orders_carry_the_strategy_label():
    results, _ = run({40: 1, 80: -1})
    assert {o.strategy for o in results.orders} == {ScriptedStrategy({}).label + "@1d"}


def test_last_bar_order_is_recorded_as_cancelled():
    results, p = run({149: 1})
    assert p.trades == []
    assert [(o.status, o.side) for o in results.orders] == [(CANCELLED, "buy")]
    assert results.fills == []


def test_risk_rejection_is_recorded_with_its_reason():
    df = make_prices(seed=1, bars=150)
    df.iloc[41, df.columns.get_loc("Open")] = df["Close"].iloc[40] * 1.08
    limits = dict(OFF); limits["max_price_move"] = 0.05
    results, p = run({40: 1}, {"AAA": df}, risk_limits=RiskLimits(**limits))
    assert p.trades == []
    assert results.orders[0].status == REJECTED and "price moved" in results.orders[0].reason


def test_buy_with_no_allocation_is_recorded_as_rejected():
    """Too little history for volatility: the Allocator returns 0 and nothing is bought."""
    results, p = run({5: 1})
    assert p.trades == []
    assert results.orders[0].status == REJECTED


def test_no_order_is_left_pending_after_a_run():
    results, _ = run({40: 1, 80: -1, 100: 1, 149: -1})
    assert all(o.status != PENDING for o in results.orders)


def test_results_carry_the_full_history():
    df = make_prices(seed=1, bars=150)
    results, p = run({40: 1, 80: -1}, {"AAA": df})
    assert len(results.history) == len(df) and results.history[-1].equity == p.history[-1].equity


def test_results_built_without_a_recorder_have_empty_lists():
    from backtest.portfolio import Portfolio
    from models.results import RunResults
    r = RunResults.from_portfolio(Portfolio(10_000))
    assert r.orders == [] and r.fills == [] and r.history == []


if __name__ == "__main__":
    sys.exit(1 if run_tests(globals(), "RunRecorder") else 0)
