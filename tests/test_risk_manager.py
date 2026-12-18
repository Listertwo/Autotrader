"""RiskManager (M2 step 5a): every limit in ADD Section 9 shown triggering, and shown staying quiet when it shouldn't."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # project root
from tests._helpers import *
from risk.manager import RiskLimits, RiskManager

DAYS = pd.date_range("2026-01-05", periods=10, freq="B")
OFF = RiskLimits(max_positions=None, max_order_pct=None, max_price_move=None,
                 daily_loss=None, max_drawdown=None, max_errors=None)


def closes(manager, equities):
    for date, equity in zip(DAYS, equities):
        manager.on_close(date, equity)
    return manager


def limits(**changes):
    """All limits off except the ones named."""
    values = {f: getattr(OFF, f) for f in OFF.__dataclass_fields__}
    values.update(changes)
    return RiskLimits(**values)


# ------------------------------------------------------------- the limits themselves
def test_defaults_match_the_add():
    l = RiskLimits()
    assert (l.max_positions, l.max_order_pct, l.max_price_move) == (10, 0.30, 0.05)
    assert (l.daily_loss, l.max_drawdown, l.max_errors) == (0.03, 0.15, 3)


def test_bad_limits_are_rejected():
    for bad in (dict(max_order_pct=0), dict(daily_loss=1.5), dict(max_drawdown=-0.1),
                dict(max_positions=0), dict(max_errors=2.5)):
        try:
            RiskLimits(**bad)
            raise AssertionError(f"expected ValueError for {bad}")
        except ValueError:
            pass


def test_everything_off_never_interferes():
    r = closes(RiskManager(OFF), [10_000, 5_000, 2_000, 1_000])
    assert not r.halted
    assert r.can_open(open_positions=500, pending_buys=500) == (True, None)
    assert r.size_buy(50_000, fill_price=200, last_close=100, equity=1_000) == (50_000, None)
    for _ in range(10):
        r.record_error()
    assert not r.halted and r.events == []


# ------------------------------------------------------------- open positions
def test_max_positions_counts_open_and_pending():
    r = RiskManager(limits(max_positions=3))
    assert r.can_open(2, 0)[0]
    assert not r.can_open(3, 0)[0]
    allowed, reason = r.can_open(2, 1)                     # a pending buy takes a slot too
    assert not allowed and "max positions" in reason


# ------------------------------------------------------------- order sanity
def test_buy_rejected_when_price_moved_more_than_5_percent():
    r = RiskManager(limits(max_price_move=0.05))
    assert r.size_buy(1_000, fill_price=106, last_close=100, equity=10_000)[0] == 0
    assert r.size_buy(1_000, fill_price=94, last_close=100, equity=10_000)[0] == 0      # either direction
    assert r.size_buy(1_000, fill_price=105, last_close=100, equity=10_000)[0] == 1_000  # exactly 5% is fine
    assert any(limit == "order sanity" for _, limit, _ in r.events)


def test_order_capped_at_30_percent_of_equity():
    r = RiskManager(limits(max_order_pct=0.30))
    value, reason = r.size_buy(5_000, fill_price=100, last_close=100, equity=10_000)
    assert value == 3_000 and "30%" in reason
    assert r.size_buy(2_000, fill_price=100, last_close=100, equity=10_000) == (2_000, None)


# ------------------------------------------------------------- strategy capital
def test_buy_shrunk_to_the_budget_left():
    r = RiskManager(OFF)
    value, reason = r.size_buy(2_000, 100, 100, equity=10_000, strategy_exposure=2_500, strategy_budget=0.30)
    assert value == 500 and reason == "strategy budget"


def test_no_room_in_the_budget_means_no_buy():
    r = RiskManager(OFF)
    assert r.size_buy(1_000, 100, 100, equity=10_000, strategy_exposure=3_200, strategy_budget=0.30)[0] == 0


def test_no_budget_means_no_budget_cap():
    r = RiskManager(OFF)
    assert r.size_buy(9_000, 100, 100, equity=10_000, strategy_exposure=9_000, strategy_budget=None) == (9_000, None)


def test_tightest_cap_wins():
    r = RiskManager(limits(max_order_pct=0.30))
    value, _ = r.size_buy(5_000, 100, 100, equity=10_000, strategy_exposure=0, strategy_budget=0.20)
    assert value == 2_000                                 # budget room (2,000) is tighter than 30% (3,000)


# ------------------------------------------------------------- daily loss
def test_daily_loss_halts_buys_for_one_bar():
    r = RiskManager(limits(daily_loss=0.03))
    closes(r, [10_000, 9_650])                            # -3.5%
    assert r.halted and "daily loss" in r.halt_reason
    assert not r.can_open(0, 0)[0]
    assert r.size_buy(1_000, 100, 100, 10_000)[0] == 0     # tomorrow's fills are blocked too
    r.on_close(DAYS[2], 9_660)                            # next close: lifted
    assert not r.halted and r.can_open(0, 0)[0]


def test_small_daily_loss_does_not_halt():
    r = closes(RiskManager(limits(daily_loss=0.03)), [10_000, 9_750, 9_500, 9_300])   # -2.5% a day
    assert not r.halted


def test_daily_loss_is_measured_from_the_previous_close_not_the_start():
    r = closes(RiskManager(limits(daily_loss=0.03)), [10_000, 11_000, 10_600])         # -3.6% from 11,000
    assert r.halted


# ------------------------------------------------------------- max drawdown
def test_drawdown_halts_until_reset():
    r = closes(RiskManager(limits(max_drawdown=0.15)), [10_000, 12_000, 10_100])       # -15.8% from the 12,000 peak
    assert r.halted and "drawdown" in r.halt_reason
    closes_after = [11_000, 12_500, 13_000]
    for date, equity in zip(DAYS[3:], closes_after):
        r.on_close(date, equity)
    assert r.halted                                       # recovery doesn't lift it
    r.reset()
    assert not r.halted and r.can_open(0, 0)[0]


def test_reset_restarts_the_peak():
    r = closes(RiskManager(limits(max_drawdown=0.15)), [10_000, 8_400])
    r.reset()
    r.on_close(DAYS[2], 8_000)                            # -4.8% from the new peak of 8,400: no halt
    assert not r.halted


def test_drawdown_beats_a_one_bar_daily_halt():
    r = closes(RiskManager(limits(daily_loss=0.03, max_drawdown=0.15)), [10_000, 8_000])
    r.on_close(DAYS[2], 8_100)
    assert r.halted and "drawdown" in r.halt_reason       # the daily halt expiring doesn't clear it


# ------------------------------------------------------------- sells
def test_halts_never_block_sells():
    r = closes(RiskManager(limits(daily_loss=0.03, max_drawdown=0.15)), [10_000, 8_000])
    assert r.halted
    assert r.can_sell() == (True, None)


# ------------------------------------------------------------- errors and the kill switch
def test_three_errors_in_a_row_halt():
    r = RiskManager(limits(max_errors=3))
    r.record_error(); r.record_error()
    assert not r.halted
    r.record_error()
    assert r.halted and "errors" in r.halt_reason


def test_a_success_resets_the_error_count():
    r = RiskManager(limits(max_errors=3))
    r.record_error(); r.record_error(); r.record_success(); r.record_error(); r.record_error()
    assert not r.halted


def test_kill_switch_stops_buys_and_sells():
    r = RiskManager(OFF)
    r.kill()
    assert r.halted and r.killed
    assert not r.can_open(0, 0)[0]
    assert not r.can_sell()[0]
    assert r.size_buy(1_000, 100, 100, 10_000)[0] == 0
    r.on_close(DAYS[0], 10_000)
    assert r.halted                                       # closes don't lift it
    r.reset()
    assert not r.halted and r.can_sell()[0]


# ------------------------------------------------------------- the event log
def test_events_record_date_limit_and_what_happened():
    r = closes(RiskManager(limits(daily_loss=0.03)), [10_000, 9_600, 9_700])
    dates = [d for d, _, _ in r.events]
    assert dates == [DAYS[1], DAYS[2]]
    assert "halted" in r.events[0][2] and "lifted" in r.events[1][2]


if __name__ == "__main__":
    sys.exit(1 if run_tests(globals(), "RiskManager") else 0)
