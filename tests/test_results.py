"""BacktestResults: statistics on normal runs and on awkward edge cases."""
import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # project root, so "tests.x" and "backtest.x" imports work
from tests._helpers import *
from backtest.portfolio import Portfolio
from models.results import BacktestResults

DAYS = pd.date_range("2026-01-01", periods=60, freq="B")


def build(trade_script, equity_path=None, strategies=None):
    """
    trade_script: list of (buy_day_index, sell_day_index, buy_price, sell_price).
    strategies: optional list of labels, one per trade, recorded on each Trade.
    """
    p = Portfolio(10000)
    events = {}
    labels = {}
    for sym_i, (b, s, bp, sp) in enumerate(trade_script):
        events.setdefault(b, []).append(("buy", f"S{sym_i}", bp))
        events.setdefault(s, []).append(("sell", f"S{sym_i}", sp))
        labels[f"S{sym_i}"] = strategies[sym_i] if strategies else ""
    prices = {}
    for i, day in enumerate(DAYS):
        for kind, sym, price in events.get(i, []):
            prices[sym] = price
            if kind == "sell":
                p.sell(sym, day, price)
        for kind, sym, price in events.get(i, []):
            if kind == "buy":
                p.buy(sym, day, price, 0.20, labels[sym])
        p.snapshot(day, prices or {"X": 1.0})
    p.close(DAYS[-1], prices)
    return p


def numeric_fields(r):
    skip = {"trades", "winning_trades", "losing_trades", "drawdown", "sharpe_rating", "profit_rating", "stats", "by_strategy"}
    fields = {**vars(r), **vars(r.stats)}      # portfolio-level fields plus the trade stats
    return {k: v for k, v in fields.items() if k not in skip}


def assert_no_nan(r):
    for k, v in numeric_fields(r).items():
        assert not (isinstance(v, float) and math.isnan(v)), f"{k} is NaN"


def test_empty_portfolio():
    r = BacktestResults.from_portfolio(Portfolio(10000))
    assert_no_nan(r)
    assert r.stats.trade_count == 0 and r.sharpe_rating == "N/A" and r.stats.profit_rating == "N/A"
    str(r)


def test_history_but_no_trades():
    p = Portfolio(10000)
    p.snapshot(DAYS[0], {"A": 100.0}); p.snapshot(DAYS[1], {"A": 101.0})
    r = BacktestResults.from_portfolio(p)
    assert_no_nan(r)
    assert r.exposure == 0.0 and r.max_drawdown == 0.0 and r.recovery == 0.0
    str(r)


def test_single_winning_trade():
    r = BacktestResults.from_portfolio(build([(5, 30, 100.0, 120.0)]))
    assert_no_nan(r)
    assert r.stats.trade_count == 1 and r.stats.wins == 1 and r.stats.losses == 0 and r.stats.win_rate == 1.0
    assert r.stats.total_return > 0 and r.stats.largest_win == r.stats.total_return
    assert r.stats.profit_factor == float("inf")           # no losses at all
    str(r)


def test_single_losing_trade():
    r = BacktestResults.from_portfolio(build([(5, 30, 100.0, 80.0)]))
    assert_no_nan(r)
    assert r.stats.losses == 1 and r.stats.wins == 0 and r.stats.win_rate == 0.0
    assert r.stats.profit_factor == 0.0 and r.stats.profit_rating == "Losing"
    assert r.max_drawdown < 0 and r.recovery < 0     # lost money: negative recovery
    str(r)


def test_mixed_trades_statistics():
    r = BacktestResults.from_portfolio(build([(5, 20, 100.0, 120.0), (25, 40, 100.0, 90.0), (42, 55, 50.0, 60.0)]))
    assert_no_nan(r)
    assert r.stats.trade_count == 3 and r.stats.wins == 2 and r.stats.losses == 1
    assert abs(r.stats.win_rate - 2 / 3) < 1e-9
    assert abs(r.stats.total_return - sum(t.profit for t in r.stats.trades)) < 1e-9
    assert abs(r.stats.gross_profit - sum(t.profit for t in r.stats.winning_trades)) < 1e-9
    assert abs(r.stats.profit_factor - r.stats.gross_profit / r.stats.gross_loss) < 1e-9
    assert abs(r.final_cash - r.initial_cash - r.stats.total_return) < 1e-6
    assert r.stats.largest_win >= r.stats.average_win > 0 > r.stats.average_loss >= r.stats.largest_loss
    assert r.stats.shortest_holding <= r.stats.average_holding <= r.stats.longest_holding


def test_break_even_trade_is_neither_win_nor_loss():
    r = BacktestResults.from_portfolio(build([(5, 20, 100.0, 100.0)]))
    assert r.stats.wins == 0 and r.stats.losses == 0 and r.stats.winning_trades == []


def test_exposure_is_between_zero_and_one_even_with_overlap():
    # three positions open at the same time for most of the run
    r = BacktestResults.from_portfolio(build([(2, 55, 100.0, 105.0), (3, 55, 50.0, 55.0), (4, 55, 20.0, 22.0)]))
    assert 0.0 < r.exposure <= 1.0, r.exposure


def test_recovery_sign_and_units():
    winner = BacktestResults.from_portfolio(build([(5, 20, 100.0, 120.0), (25, 30, 100.0, 90.0)]))
    assert winner.max_drawdown <= 0
    if winner.max_drawdown < 0:
        net_return = winner.final_cash / winner.initial_cash - 1
        assert abs(winner.recovery - net_return / abs(winner.max_drawdown)) < 1e-9


def test_printing_works():
    r = BacktestResults.from_portfolio(build([(5, 20, 100.0, 120.0)]))
    text = str(r)
    assert "BACKTEST RESULTS" in text and "Recovery Factor" in text
    r.print_trades()



# ------------------------------------------------------------- per-strategy results
def test_by_strategy_splits_trades_and_adds_up():
    script = [(5, 20, 100.0, 120.0), (25, 40, 100.0, 90.0), (42, 55, 50.0, 60.0)]
    r = BacktestResults.from_portfolio(build(script, strategies=["SMA", "RSI", "SMA"]))
    assert set(r.by_strategy) == {"SMA", "RSI"}
    assert r.by_strategy["SMA"].trade_count == 2 and r.by_strategy["RSI"].trade_count == 1
    assert sum(s.trade_count for s in r.by_strategy.values()) == r.stats.trade_count
    assert abs(sum(s.total_return for s in r.by_strategy.values()) - r.stats.total_return) < 1e-9
    assert r.by_strategy["RSI"].wins == 0 and r.by_strategy["RSI"].losses == 1


def test_by_strategy_is_empty_without_trades():
    r = BacktestResults.from_portfolio(Portfolio(10000))
    assert r.by_strategy == {}
    assert "BY STRATEGY" in str(r)


def test_strategy_table_lists_every_label():
    r = BacktestResults.from_portfolio(build([(5, 20, 100.0, 120.0), (25, 40, 100.0, 90.0)], strategies=["SMA", "RSI"]))
    table = r.strategy_table()
    assert "SMA" in table and "RSI" in table



# ------------------------------------------------------------- P&L curves and benchmark fields
def test_pnl_drawdown_on_known_curves():
    assert BacktestResults.calculate_pnl_drawdown(pd.Series([0.0, 100.0, 40.0, 120.0, 60.0])) == -60.0
    assert BacktestResults.calculate_pnl_drawdown(pd.Series([0.0, -50.0, -20.0])) == -50.0
    assert BacktestResults.calculate_pnl_drawdown(pd.Series([0.0, 10.0, 20.0])) == 0.0
    assert BacktestResults.calculate_pnl_drawdown(pd.Series(dtype=float)) == 0.0


def test_pnl_curve_by_hand():
    """One trade: buy 20 shares at 100 on day 5, sell at 120 on day 30."""
    r = BacktestResults.from_portfolio(build([(5, 30, 100.0, 120.0)], strategies=["SMA"]))
    curve = r.pnl_curves["SMA"]
    assert (curve.iloc[:5] == 0).all()                       # nothing held yet
    assert curve.iloc[5] == 0                                # bought and valued at the same price
    assert abs(curve.iloc[30] - 20 * 20) < 1e-9              # realised +$400 once sold
    assert abs(curve.iloc[-1] - r.by_strategy["SMA"].total_return) < 1e-9


def test_results_without_a_benchmark_still_work():
    r = BacktestResults.from_portfolio(build([(5, 20, 100.0, 120.0)]))
    assert r.benchmark is None and r.strategy_benchmarks == {}
    str(r)


if __name__ == "__main__":
    sys.exit(1 if run_tests(globals(), "Results") else 0)
