"""TradingLoop: fill at the open, value at the close, then turn signals into orders for the next bar."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # project root
from tests._helpers import *
from backtest.loop import TradingLoop
from backtest.portfolio import Portfolio
from broker.sim import SimBroker
from data.feed import HistoricalFeed
from models.assignment import Assignment
from risk.allocation import Allocator
from risk.riskclass import Risk
from strategies.base import Strategy


class Idle(Strategy):
    """Never trades by itself: the tests hand the loop its signals directly."""
    @property
    def warmup(self):
        return 1

    def generate_signals(self, df):
        flat = pd.Series(False, index=df.index)
        return df, flat, flat


def signals_for(df, script):
    """A Signal series for df: {bar index: 1 or -1}, 0 elsewhere."""
    s = pd.Series(0, index=df.index)
    for i, value in script.items():
        s.iloc[i] = value
    return s


def build(data, scripts, order=None, **allocator_options):
    """
    A loop over `data` with one Idle assignment per symbol, ranked in `order` (default: dict order).
    Returns (loop, by_symbol, rank, signals) ready for loop.run(...).
    """
    order = order or list(data)
    by_symbol = {s: Assignment(Idle(), [s]) for s in order}
    rank = {s: (i, 0) for i, s in enumerate(order)}
    signals = {s: signals_for(data[s], scripts.get(s, {})) for s in order}
    options = dict(max_volatility=5.0)
    options.update(allocator_options)
    loop = TradingLoop(HistoricalFeed(data), SimBroker(), Portfolio(10_000), Risk(), Allocator(**options))
    return loop, by_symbol, rank, signals


def run(data, scripts, order=None, **allocator_options):
    loop, by_symbol, rank, signals = build(data, scripts, order, **allocator_options)
    return loop, loop.run(by_symbol, rank, signals)


# ------------------------------------------------------------- timing
def test_signal_fills_at_the_next_bars_open():
    df = make_prices(seed=1, bars=60)
    _, p = run({"AAA": df}, {"AAA": {30: 1, 45: -1}})
    t = p.trades[0]
    assert t.entry_date == df.index[31] and t.entry_price == df["Open"].iloc[31]
    assert t.exit_date == df.index[46] and t.exit_price == df["Open"].iloc[46]


def test_orders_are_never_filled_on_their_own_bar():
    df = make_prices(seed=1, bars=60)
    loop, by_symbol, rank, signals = build({"AAA": df}, {"AAA": {30: 1}})
    seen = []
    original = loop.broker.process

    def spy(date, bars):
        fills = original(date, bars)
        seen.extend((f.order.date, f.date) for f in fills)
        return fills

    loop.broker.process = spy
    loop.run(by_symbol, rank, signals)
    assert seen and all(made < filled for made, filled in seen)


def test_one_snapshot_per_date_valued_at_the_close():
    df = make_prices(seed=1, bars=60)
    _, p = run({"AAA": df}, {"AAA": {30: 1}})
    assert [s.date for s in p.history] == list(df.index)
    s = p.history[40]
    assert abs(s.market_value - p.history[40].positions["AAA"]["shares"] * df["Close"].iloc[40]) < 1e-9


# ------------------------------------------------------------- only orders that can act
def test_sell_signal_without_a_position_submits_nothing():
    df = make_prices(seed=1, bars=60)
    loop, by_symbol, rank, signals = build({"AAA": df}, {"AAA": {30: -1}})
    submitted = []
    original = loop.broker.submit
    loop.broker.submit = lambda order: (submitted.append(order), original(order))
    loop.run(by_symbol, rank, signals)
    assert submitted == []


def test_repeat_buy_signal_while_holding_submits_nothing():
    df = make_prices(seed=1, bars=60)
    loop, by_symbol, rank, signals = build({"AAA": df}, {"AAA": {30: 1, 35: 1, 40: 1}})
    submitted = []
    original = loop.broker.submit
    loop.broker.submit = lambda order: (submitted.append(order), original(order))
    p = loop.run(by_symbol, rank, signals)
    assert [o.date for o in submitted] == [df.index[30]]
    assert len(p.trades) == 1                                   # one position, closed at the end


def test_orders_carry_the_assignment_label():
    df = make_prices(seed=1, bars=60)
    _, p = run({"AAA": df}, {"AAA": {30: 1, 45: -1}})
    assert p.trades[0].strategy == Assignment(Idle(), ["AAA"]).label


# ------------------------------------------------------------- missing bars and priority
def test_order_waits_for_the_symbols_next_bar():
    aaa = make_prices(seed=1, bars=60)
    bbb = make_prices(seed=2, bars=60).drop(index=aaa.index[31])      # BBB has no bar on day 31
    _, p = run({"AAA": aaa, "BBB": bbb}, {"BBB": {30: 1}})
    t = p.trades[0]
    assert t.symbol == "BBB" and t.entry_date == aaa.index[32]
    assert t.entry_price == bbb.loc[aaa.index[32], "Open"]


def test_priority_holds_when_a_delayed_order_fills_alongside_a_newer_one():
    """
    BBB (lower priority) signals on day 30 but has no bar on day 31, so its order waits until day 32.
    AAA (higher priority) signals on day 31 and also fills on day 32. Cash covers only one:
    AAA must win even though BBB's order was submitted first.
    """
    aaa = make_prices(seed=1, bars=60)
    bbb = make_prices(seed=2, bars=60).drop(index=aaa.index[31])
    scripts = {"AAA": {31: 1}, "BBB": {30: 1}}
    options = dict(max_allocation=1.0, target_risk=50.0)

    _, p = run({"AAA": aaa, "BBB": bbb}, scripts, order=["AAA", "BBB"], **options)
    held = {t.symbol for t in p.trades if t.shares > 0}
    first_fill = min(p.trades, key=lambda t: t.entry_date)
    assert first_fill.entry_date == aaa.index[32]
    assert "AAA" in held
    bbb_trades = [t for t in p.trades if t.symbol == "BBB"]
    assert not bbb_trades or bbb_trades[0].shares * bbb_trades[0].entry_price < 1.0   # BBB got (almost) nothing

    _, p = run({"AAA": aaa, "BBB": bbb}, scripts, order=["BBB", "AAA"], **options)
    winner = max(p.trades, key=lambda t: t.shares * t.entry_price)
    assert winner.symbol == "BBB"                                # reversed priority: BBB wins


def test_signal_on_a_symbols_missing_day_is_ignored():
    """A signal can only come from a bar the symbol actually has."""
    aaa = make_prices(seed=1, bars=60)
    bbb = make_prices(seed=2, bars=60).drop(index=aaa.index[31])
    signals_bbb = pd.Series(0, index=aaa.index)                   # a stray signal dated on BBB's missing day
    signals_bbb.loc[aaa.index[31]] = 1
    loop, by_symbol, rank, signals = build({"AAA": aaa, "BBB": bbb}, {})
    signals["BBB"] = signals_bbb
    p = loop.run(by_symbol, rank, signals)
    assert p.trades == []


# ------------------------------------------------------------- the end of the data
def test_signal_on_the_last_bar_is_cancelled_not_filled():
    df = make_prices(seed=1, bars=60)
    loop, by_symbol, rank, signals = build({"AAA": df}, {"AAA": {59: 1}})
    p = loop.run(by_symbol, rank, signals)
    assert p.trades == [] and loop.broker.pending == []


def test_open_positions_close_at_the_last_close():
    df = make_prices(seed=1, bars=60)
    _, p = run({"AAA": df}, {"AAA": {30: 1}})
    t = p.trades[0]
    assert t.exit_date == df.index[-1] and t.exit_price == df["Close"].iloc[-1]
    assert all(pos.get("shares", 0) == 0 for pos in p.positions.values())
    assert books_balance(p)


def test_empty_feed_runs_cleanly():
    loop = TradingLoop(HistoricalFeed({}), SimBroker(), Portfolio(10_000), Risk(), Allocator())
    p = loop.run({}, {}, {})
    assert p.history == [] and p.trades == [] and p.cash == 10_000


if __name__ == "__main__":
    sys.exit(1 if run_tests(globals(), "TradingLoop") else 0)
