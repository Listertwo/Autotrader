"""RiskManager wired into the loop, engine, config and results (M2 step 5b)."""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # project root
from tests._helpers import *
from backtest.portfolio import Portfolio
from models.assignment import Assignment
from risk.manager import RiskLimits, RiskManager
from tests.test_engine import ScriptedStrategy, run_assignments

OFF = dict(max_positions=None, max_order_pct=None, max_price_move=None, daily_loss=None, max_drawdown=None, max_errors=None)


def only(**changes):
    values = dict(OFF)
    values.update(changes)
    return RiskLimits(**values)


BIG = dict(max_volatility=5.0, max_allocation=1.0, target_risk=5.0)     # positions as big as cash allows


# ------------------------------------------------------------- Portfolio helpers
def test_buy_with_a_dollar_value():
    p = Portfolio(10_000)
    p.buy("AAA", pd.Timestamp("2026-01-02"), 100.0, allocation=0.9, strategy="S", value=2_500)
    assert p.positions["AAA"]["shares"] == 25                          # value wins over allocation


def test_buy_with_zero_value_buys_nothing():
    p = Portfolio(10_000)
    p.buy("AAA", pd.Timestamp("2026-01-02"), 100.0, allocation=0.5, strategy="S", value=0.0)
    assert p.positions["AAA"]["shares"] == 0 and p.cash == 10_000


def test_value_is_still_capped_by_cash():
    p = Portfolio(1_000, commission=1.0)
    p.buy("AAA", pd.Timestamp("2026-01-02"), 100.0, allocation=0.5, strategy="S", value=5_000)
    assert abs(p.positions["AAA"]["shares"] * 100 - 999) < 1e-9 and p.cash >= 0


def test_equity_and_strategy_exposure():
    p = Portfolio(10_000)
    d = pd.Timestamp("2026-01-02")
    assert p.equity() == 10_000                                         # before any snapshot: cash
    p.buy("AAA", d, 100.0, 0.2, "S1")
    p.buy("BBB", d, 50.0, 0.1, "S2")
    p.snapshot(d, {"AAA": 110.0, "BBB": 50.0})
    assert abs(p.equity() - (8_000 - 1_000 + 20 * 110 + 20 * 50)) < 1e-9
    assert abs(p.strategy_exposure("S1", {"AAA": 110.0}) - 2_200) < 1e-9
    assert p.strategy_exposure("S3", {"AAA": 110.0}) == 0


# ------------------------------------------------------------- limits off
def test_no_limits_means_no_risk_events():
    data = {"AAA": make_prices(seed=1, bars=200), "BBB": make_prices(seed=2, bars=200)}
    results, _ = run_assignments([Assignment(ScriptedStrategy({60: 1, 61: 0, 120: -1}), ["AAA", "BBB"])], data, **BIG)
    assert results.risk_events == []
    assert "RISK EVENTS" not in str(results)


def test_limits_off_and_no_limits_give_identical_trades():
    data = {"AAA": make_prices(seed=1, bars=200), "BBB": make_prices(seed=2, bars=200)}
    s = ScriptedStrategy({60: 1, 120: -1})
    _, a = run_assignments([Assignment(s, ["AAA", "BBB"], max_capital=0.6)], data, **BIG)
    _, b = run_assignments([Assignment(s, ["AAA", "BBB"], max_capital=0.6)], data, risk_limits=RiskLimits(**OFF), **BIG)
    key = lambda t: (t.symbol, t.entry_date, round(t.shares, 9))
    # with every numeric limit off, only the strategy-capital cap could differ, and this setup never exceeds it
    assert [key(t) for t in a.trades] == [key(t) for t in b.trades]


# ------------------------------------------------------------- each limit in a real run
def test_max_positions_blocks_extra_buys():
    data = {s: make_prices(seed=i, bars=120) for i, s in enumerate(["AAA", "BBB", "CCC", "DDD"], 1)}
    s = ScriptedStrategy({60: 1})
    _, p = run_assignments([Assignment(s, list(data))], data, risk_limits=only(max_positions=2), max_volatility=5.0)
    assert len({t.symbol for t in p.trades}) == 2                        # config order: AAA and BBB


def test_order_cap_limits_position_size():
    data = {"AAA": make_prices(seed=1, bars=120)}
    _, p = run_assignments([Assignment(ScriptedStrategy({60: 1}), ["AAA"])], data,
                           risk_limits=only(max_order_pct=0.30), **BIG)
    t = p.trades[0]
    equity_before = next(s.equity for s in reversed(p.history) if s.date < t.entry_date)
    assert abs(t.shares * t.entry_price - 0.30 * equity_before) < 1e-6


def test_buy_rejected_after_a_big_gap():
    df = make_prices(seed=1, bars=120)
    df.iloc[61, df.columns.get_loc("Open")] = df["Close"].iloc[60] * 1.08          # fill bar opens 8% above the signal close
    _, p = run_assignments([Assignment(ScriptedStrategy({60: 1}), ["AAA"])], {"AAA": df},
                           risk_limits=only(max_price_move=0.05), max_volatility=5.0)
    assert p.trades == []


def test_sell_after_a_big_gap_still_fills():
    df = make_prices(seed=1, bars=120)
    df.iloc[81, df.columns.get_loc("Open")] = df["Close"].iloc[80] * 0.90          # opens 10% lower on the exit bar
    _, p = run_assignments([Assignment(ScriptedStrategy({60: 1, 80: -1}), ["AAA"])], {"AAA": df},
                           risk_limits=only(max_price_move=0.05), max_volatility=5.0)
    assert len(p.trades) == 1 and p.trades[0].exit_date == df.index[81]


def test_strategy_budget_room_caps_buys():
    data = {"AAA": make_prices(seed=1, bars=150), "BBB": make_prices(seed=2, bars=150)}
    s = ScriptedStrategy({60: 1})
    results, p = run_assignments([Assignment(s, ["AAA", "BBB"], max_capital=0.4)], data,
                                 risk_limits=RiskLimits(**OFF), **BIG)
    snap = next(x for x in p.history if x.date == data["AAA"].index[61])
    held = sum(pos["shares"] * snap.prices[sym] for sym, pos in snap.positions.items() if pos.get("shares", 0) > 0)
    assert held <= 0.4 * p.history[60].equity * 1.06                    # within the budget (allowing the day's move)


def test_daily_loss_halt_blocks_the_next_buy_but_not_sells():
    """A crash day trips the halt: the buy signalled that evening is not placed; an exit still goes through."""
    aaa = make_prices(seed=1, bars=120)
    bbb = make_prices(seed=2, bars=120)
    aaa.iloc[70:, :4] = aaa.iloc[70:, :4] * 0.85                         # AAA drops 15% at bar 70 (held, big position)
    s_a = ScriptedStrategy({60: 1, 70: -1})                              # exit signal on the crash day
    s_b = ScriptedStrategy({70: 1})                                     # new entry signal on the crash day
    results, p = run_assignments([Assignment(s_a, ["AAA"]), Assignment(s_b, ["BBB"])], {"AAA": aaa, "BBB": bbb},
                                 risk_limits=only(daily_loss=0.03), **BIG)
    assert any("daily loss" in limit for _, limit, _ in results.risk_events)
    assert [t.symbol for t in p.trades] == ["AAA"]                       # the AAA exit filled, the BBB buy never did
    assert p.trades[0].exit_date == aaa.index[71]


def test_drawdown_halt_lasts_for_the_rest_of_the_run():
    aaa = make_prices(seed=1, bars=150)
    aaa.iloc[70:, :4] = aaa.iloc[70:, :4] * 0.70
    s = ScriptedStrategy({60: 1, 75: -1, 90: 1, 120: 1})
    results, p = run_assignments([Assignment(s, ["AAA"])], {"AAA": aaa}, risk_limits=only(max_drawdown=0.15), **BIG)
    assert any("max drawdown" in limit for _, limit, _ in results.risk_events)
    assert len(p.trades) == 1                                            # no new position after the halt


def test_kill_switch_stops_sells_in_the_loop():
    from backtest.loop import TradingLoop
    from broker.sim import SimBroker
    from data.feed import HistoricalFeed
    from risk.allocation import Allocator
    from risk.riskclass import Risk
    from tests.test_loop import signals_for, Idle
    df = make_prices(seed=1, bars=100)
    manager = RiskManager(RiskLimits(**OFF))
    loop = TradingLoop(HistoricalFeed({"AAA": df}), SimBroker(), Portfolio(10_000), Risk(), Allocator(max_volatility=5.0), manager)
    original = loop.portfolio.snapshot

    def snapshot(date, prices):                                          # press the kill switch on bar 70
        original(date, prices)
        if date == df.index[70]:
            manager.kill()

    loop.portfolio.snapshot = snapshot
    p = loop.run({"AAA": Assignment(Idle(), ["AAA"])}, {"AAA": (0, 0)}, {"AAA": signals_for(df, {60: 1, 80: -1})})
    assert p.trades[0].exit_date == df.index[-1]                         # the bar-80 sell was never placed


# ------------------------------------------------------------- config
def load(text):
    from utils.config_loader import load_config
    with tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False) as f:
        f.write(text)
    return load_config(f.name)


STRATS = "strategies:\n  - class: RsiStrategy\n    symbols: [AAA]\n"


def test_limits_default_to_the_add_values():
    assert load(STRATS).risk.limits == RiskLimits()


def test_limits_from_yaml_and_null_switches_one_off():
    c = load("risk:\n  limits:\n    max_positions: 5\n    daily_loss: 0.05\n    max_drawdown: null\n" + STRATS)
    assert c.risk.limits.max_positions == 5 and c.risk.limits.daily_loss == 0.05
    assert c.risk.limits.max_drawdown is None and c.risk.limits.max_order_pct == 0.30


def test_unknown_limit_key_is_an_error():
    from utils.config_loader import ConfigError
    try:
        load("risk:\n  limits:\n    max_postions: 5\n" + STRATS)
        raise AssertionError("expected ConfigError")
    except ConfigError as e:
        assert "risk.limits" in str(e) and "max_postions" in str(e)


def test_bad_limit_value_is_an_error():
    from utils.config_loader import ConfigError
    try:
        load("risk:\n  limits:\n    daily_loss: 3\n" + STRATS)
        raise AssertionError("expected ConfigError")
    except ConfigError as e:
        assert "daily_loss" in str(e)


def test_engine_from_config_carries_the_limits():
    from backtest.engine import BacktestEngine
    c = load("risk:\n  limits:\n    max_positions: 4\n" + STRATS)
    assert BacktestEngine.from_config(c).risk_limits.max_positions == 4


# ------------------------------------------------------------- results
def test_risk_events_reach_the_results_and_the_printout():
    data = {"AAA": make_prices(seed=1, bars=120)}
    results, _ = run_assignments([Assignment(ScriptedStrategy({60: 1}), ["AAA"])], data,
                                 risk_limits=only(max_order_pct=0.30), **BIG)
    assert results.risk_events and "order capped" in results.risk_events[0][1]
    text = str(results)
    assert "RISK EVENTS (1)" in text and "order capped" in text


if __name__ == "__main__":
    sys.exit(1 if run_tests(globals(), "Risk wiring") else 0)
