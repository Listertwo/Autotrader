"""Buy-and-hold benchmark: hand-checkable cases."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # project root, so "tests.x" and "backtest.x" imports work
from tests._helpers import *
from backtest.benchmark import buy_and_hold, calculate_cagr, calculate_max_drawdown


def bars(dates, opens, closes):
    """A tiny OHLC frame: just the columns buy_and_hold reads."""
    return pd.DataFrame({"Open": opens, "Close": closes}, index=pd.to_datetime(dates), dtype=float)


def close_to(a, b, tol=1e-9):
    return abs(a - b) < tol


# ------------------------------------------------------------- one symbol
def test_one_symbol_no_costs_return_is_last_close_over_first_open():
    data = {"AAA": bars(["2025-01-02", "2025-07-02", "2026-01-02"], [100, 80, 110], [100, 75, 121])}
    b = buy_and_hold(data, ["AAA"], 10_000)
    assert b.equity.tolist() == [10_000.0, 7_500.0, 12_100.0]
    assert close_to(b.total_return, 121 / 100 - 1)
    assert close_to(b.max_drawdown, -0.25)
    assert close_to(b.cagr, 1.21 ** (365.25 / 365) - 1)
    assert b.symbols == ["AAA"]


def test_buys_at_the_open_not_the_close():
    data = {"AAA": bars(["2026-01-02", "2026-01-05"], [100, 100], [110, 110])}
    b = buy_and_hold(data, ["AAA"], 10_000)
    assert close_to(b.equity.iloc[0], 11_000)      # 100 shares bought at the 100 open, worth 110 at the close


# ------------------------------------------------------------- several symbols
def test_two_symbols_split_the_cash_equally():
    days = ["2026-01-02", "2026-01-05"]
    data = {"AAA": bars(days, [100, 100], [100, 120]), "BBB": bars(days, [50, 50], [50, 40])}
    b = buy_and_hold(data, ["AAA", "BBB"], 10_000)
    # 50 AAA shares and 100 BBB shares
    assert close_to(b.equity.iloc[0], 10_000)
    assert close_to(b.equity.iloc[-1], 50 * 120 + 100 * 40)
    assert close_to(b.total_return, (6_000 + 4_000) / 10_000 - 1)


def test_starts_on_the_latest_first_date():
    data = {"OLD": bars(["2026-01-02", "2026-01-05", "2026-01-06"], [10, 20, 30], [10, 20, 30]),
            "NEW": bars(["2026-01-05", "2026-01-06"], [100, 110], [100, 110])}
    b = buy_and_hold(data, ["OLD", "NEW"], 10_000)
    assert b.equity.index[0] == pd.Timestamp("2026-01-05")
    # OLD is bought at 20 (its open on the common start), not 10
    assert close_to(b.equity.iloc[0], 5_000 + 5_000)
    assert close_to(b.equity.iloc[-1], 250 * 30 + 50 * 110)


def test_missing_day_carries_the_last_close_forward():
    data = {"AAA": bars(["2026-01-02", "2026-01-05", "2026-01-06"], [100, 100, 100], [100, 102, 101]),
            "BBB": bars(["2026-01-02", "2026-01-06"], [50, 50], [50, 52])}
    b = buy_and_hold(data, ["AAA", "BBB"], 10_000)
    assert not b.equity.isna().any()
    assert len(b.equity) == 3
    assert close_to(b.equity.loc["2026-01-05"], 50 * 102 + 100 * 50)     # BBB valued at its last close


# ------------------------------------------------------------- costs
def test_commission_is_paid_on_entry_and_exit():
    data = {"AAA": bars(["2026-01-02", "2026-01-05"], [100, 100], [100, 100])}
    b = buy_and_hold(data, ["AAA"], 10_000, commission=10.0)
    assert close_to(b.equity.iloc[0], 10_000 - 10)          # entry fee: cash left over, not a phantom loss
    assert close_to(b.total_return, (10_000 - 20) / 10_000 - 1)


def test_slippage_raises_the_entry_price():
    data = {"AAA": bars(["2026-01-02", "2026-01-05"], [100, 100], [100, 110])}
    b = buy_and_hold(data, ["AAA"], 10_000, slippage_bps=100)    # 1%: pay 101 per share
    shares = 10_000 / 101
    assert close_to(b.equity.iloc[-1], shares * 110)
    assert b.total_return < 0.10


# ------------------------------------------------------------- bad input
def test_no_symbols_is_rejected():
    try:
        buy_and_hold({}, [], 10_000)
        raise AssertionError("expected ValueError")
    except ValueError:
        pass


def test_empty_data_is_rejected():
    try:
        buy_and_hold({"AAA": bars([], [], [])}, ["AAA"], 10_000)
        raise AssertionError("expected ValueError")
    except ValueError:
        pass


# ------------------------------------------------------------- helpers
def test_max_drawdown_on_a_known_curve():
    assert close_to(calculate_max_drawdown(pd.Series([100.0, 120.0, 90.0])), -0.25)
    assert calculate_max_drawdown(pd.Series([100.0, 110.0, 120.0])) == 0.0
    assert calculate_max_drawdown(pd.Series(dtype=float)) == 0.0


def test_cagr_doubling_over_five_years():
    first, last = pd.Timestamp("2020-01-01"), pd.Timestamp("2020-01-01") + pd.Timedelta(days=round(5 * 365.25))
    assert abs(calculate_cagr(100, 200, first, last) - (2 ** 0.2 - 1)) < 1e-4


def test_cagr_guards():
    d = pd.Timestamp("2026-01-02")
    assert calculate_cagr(100, 200, d, d) == 0.0                        # no time passed
    assert calculate_cagr(100, -5, d, d + pd.Timedelta(days=365)) == 0.0   # wiped out: no complex numbers


if __name__ == "__main__":
    sys.exit(1 if run_tests(globals(), "Benchmark") else 0)
