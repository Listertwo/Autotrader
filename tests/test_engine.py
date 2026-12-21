"""
Engine: end-to-end backtests on synthetic data with many option combinations.
Every combination must satisfy the same invariants (see check_invariants).
"""
import itertools
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # project root, so "tests.x" and "backtest.x" imports work
from tests._helpers import *
from backtest.engine import BacktestEngine
from models.assignment import Assignment
from strategies.base import Strategy
from strategies.momentum import MacdStrategy, RsiStrategy
from strategies.crossover import SmaCrossoverStrategy


class ScriptedStrategy(Strategy):
    """Fires exactly the signals you give it: {bar_number: 1 or -1}. Makes tests predictable."""
    def __init__(self, script):
        super().__init__()
        self.script = script

    @property
    def warmup(self):
        """Scripted signals need no history: the benchmark may start on the second bar."""
        return 1

    def generate_signals(self, df):
        buy = pd.Series(False, index=df.index)
        sell = pd.Series(False, index=df.index)
        for bar, sig in self.script.items():
            (buy if sig == 1 else sell).iloc[bar] = True
        return df.copy(), buy, sell


def run_assignments(assignments, data, **options):
    """Run the engine on a list of Assignments; return (results, Portfolio). RunResults hides the Portfolio."""
    import backtest.engine as engine_module
    captured = {}
    original = engine_module.RunResults.from_portfolio
    engine_module.RunResults.from_portfolio = staticmethod(lambda p, *args: captured.setdefault("p", p) and original(p, *args))
    try:
        results = BacktestEngine(**options).run(assignments, data)
    finally:
        engine_module.RunResults.from_portfolio = original
    return results, captured["p"]


def run_engine(strategy, data, **options):
    """One strategy on every symbol in data: the single-strategy case most tests use."""
    return run_assignments([Assignment(strategy, list(data))], data, **options)


def check_invariants(portfolio, label=""):
    msg = f" [{label}]"
    assert books_balance(portfolio), "profits don't match cash change" + msg
    assert all(p["shares"] == 0 for p in portfolio.positions.values()), "positions left open" + msg
    assert portfolio.cash >= -1e-6, "negative cash" + msg
    for s in portfolio.history:
        assert abs(s.equity - (s.cash + s.market_value)) < 1e-6, "equity != cash + market value" + msg
        assert s.cash >= -1e-6, "negative cash in snapshot" + msg
    for t in portfolio.trades:
        assert t.exit_date >= t.entry_date and t.shares > 0, "bad trade" + msg
    dates = [s.date for s in portfolio.history]
    assert dates == sorted(dates) and len(dates) == len(set(dates)), "snapshots out of order" + msg


# ------------------------------------------------------------- option sweep
def test_option_sweep_invariants():
    data = make_universe(bars=300)
    grid = itertools.product(
        [1_000, 10_000, 1_000_000],          # initial_cash
        [0.0, 1.0, 5.0],                     # commission
        [0.01, 0.05],                        # target_risk
        [0.10, 0.50, 1.0],                   # max_allocation
        [None, 30],                          # lookback
    )
    count = 0
    for cash, fee, risk, max_alloc, lookback in grid:
        _, p = run_engine(MacdStrategy(), data, initial_cash=cash, commission=fee, target_risk=risk,
                          min_allocation=0.0, max_allocation=max_alloc, max_volatility=2.0, lookback=lookback)
        check_invariants(p, f"cash={cash} fee={fee} risk={risk} max_alloc={max_alloc} lookback={lookback}")
        count += 1
    assert count == 108


def test_annualize_off_and_trading_periods():
    data = make_universe()
    for annualize, periods in [(True, 252), (False, 252), (True, 365)]:
        _, p = run_engine(MacdStrategy(), data, annualize=annualize, trading_periods=periods, max_volatility=2.0)
        check_invariants(p, f"annualize={annualize} periods={periods}")


def test_single_symbol_and_many_symbols():
    one = {"AAA": make_prices(seed=1)}
    many = make_universe(symbols=[f"S{i}" for i in range(8)])
    for data in (one, many):
        _, p = run_engine(MacdStrategy(), data, max_volatility=2.0)
        check_invariants(p, f"{len(data)} symbols")


def test_deterministic():
    data = make_universe()
    a, _ = run_engine(MacdStrategy(), data, max_volatility=2.0)
    b, _ = run_engine(MacdStrategy(), data, max_volatility=2.0)
    assert a.stats.total_return == b.stats.total_return and a.stats.trade_count == b.stats.trade_count


def test_input_data_not_corrupted():
    data = make_universe()
    before = {s: df.copy() for s, df in data.items()}
    run_engine(MacdStrategy(), data, max_volatility=2.0)
    for s in data:
        assert list(data[s].index) == list(before[s].index)
        assert data[s]["Close"].equals(before[s]["Close"])


# ------------------------------------------------------------- risk wiring
def test_volatility_cap_blocks_trades():
    data = make_universe(daily_vol=0.03)         # ~48% annualized
    _, blocked = run_engine(MacdStrategy(), data, max_volatility=0.10)
    _, allowed = run_engine(MacdStrategy(), data, max_volatility=5.0)
    assert len(blocked.trades) == 0
    assert len(allowed.trades) > 0


def test_max_allocation_respected():
    data = make_universe()
    _, p = run_engine(ScriptedStrategy({40: 1, 80: -1}), data, max_allocation=0.10, max_volatility=5.0, target_risk=0.5)
    assert len(p.trades) == 3
    for t in p.trades:
        before = [s.equity for s in p.history if s.date < t.entry_date]
        equity = before[-1] if before else p.initial_cash
        assert t.shares * t.entry_price <= 0.10 * equity + 1e-6


def test_higher_volatility_symbol_gets_smaller_position():
    data = {"CALM": make_prices(seed=1, daily_vol=0.005), "WILD": make_prices(seed=1, daily_vol=0.02)}
    _, p = run_engine(ScriptedStrategy({60: 1, 100: -1}), data, max_allocation=1.0, max_volatility=5.0, target_risk=0.02)
    value = {t.symbol: t.shares * t.entry_price for t in p.trades}
    assert value["CALM"] > value["WILD"]


def test_no_trades_before_enough_history():
    data = make_universe()
    _, p = run_engine(ScriptedStrategy({5: 1, 50: -1}), data, max_volatility=5.0)
    # a buy at bar 5 has < 20 days of returns -> volatility 0.0 -> allocation 0.0 -> skipped
    assert all(t.entry_date >= data["AAA"].index[20] for t in p.trades)


# --------------------------------------------------- sell-before-buy ordering
def test_sells_processed_before_buys_on_same_day():
    """
    'B' is listed first, so its BUY event sits before 'A's SELL event on day 100.
    With a correct two-pass loop, A's sale cash is available to B.
    """
    idx = make_prices(seed=1).index
    data = {"B": make_prices(seed=2), "A": make_prices(seed=1)}

    class Script(Strategy):
        warmup = 1

        def generate_signals(self, df):
            buy = pd.Series(False, index=df.index); sell = pd.Series(False, index=df.index)
            is_a = df["Close"].equals(data["A"]["Close"])
            if is_a:
                buy.iloc[40] = True; sell.iloc[100] = True      # A: buy bar 40, sell bar 100
            else:
                buy.iloc[100] = True                            # B: buy the same bar A sells
            return df.copy(), buy, sell

    _, p = run_engine(Script(), data, max_allocation=1.0, target_risk=5.0, max_volatility=5.0)
    b = [t for t in p.trades if t.symbol == "B"][0]
    equity_before = [s.equity for s in p.history if s.date < b.entry_date][-1]
    assert b.shares * b.entry_price > 0.9 * equity_before, "B was starved of cash: sells must run before buys"


# ------------------------------------------------------------- input checks
def test_input_validation():
    good = [Assignment(MacdStrategy(), ["AAA"])]
    for bad in (["AAA"], None, "AAA"):
        try:
            BacktestEngine().run(good, bad)
            raise AssertionError("expected TypeError")
        except TypeError:
            pass
    for bad in ({1: make_prices()}, {"AAA": [1, 2, 3]}):
        try:
            BacktestEngine().run(good, bad)
            raise AssertionError("expected TypeError")
        except TypeError:
            pass


def test_bare_strategy_instead_of_assignments_is_rejected():
    for bad in (MacdStrategy(), [MacdStrategy()], None):
        try:
            BacktestEngine().run(bad, {"AAA": make_prices()})
            raise AssertionError("expected TypeError")
        except TypeError:
            pass


def test_no_signals_means_no_trades_and_clean_results():
    results, p = run_engine(ScriptedStrategy({}), make_universe(), max_volatility=5.0)
    assert results.stats.trade_count == 0 and results.final_cash == results.initial_cash
    str(results)


# ------------------------------------------------------------- next-bar-open fills
def test_fill_price_applies_slippage():
    """Fill pricing lives in SimBroker (moved out of the engine in M2)."""
    from broker.sim import SimBroker
    broker = SimBroker(slippage_bps=10)
    assert abs(broker.fill_price(100.0, "buy") - 100.10) < 1e-9
    assert abs(broker.fill_price(100.0, "sell") - 99.90) < 1e-9
    assert SimBroker().fill_price(100.0, "buy") == 100.0   # default: no slippage


def test_signal_fills_at_next_bars_open():
    data = {"AAA": make_prices(seed=1)}
    df = data["AAA"]
    _, p = run_engine(ScriptedStrategy({40: 1, 80: -1}), data, max_volatility=5.0)
    t = p.trades[0]
    assert t.entry_date == df.index[41] and abs(t.entry_price - df["Open"].iloc[41]) < 1e-9
    assert t.exit_date == df.index[81] and abs(t.exit_price - df["Open"].iloc[81]) < 1e-9


def test_slippage_moves_fills_against_us():
    data = {"AAA": make_prices(seed=1)}
    df = data["AAA"]
    _, p = run_engine(ScriptedStrategy({40: 1, 80: -1}), data, max_volatility=5.0, slippage_bps=10)
    t = p.trades[0]
    assert abs(t.entry_price - df["Open"].iloc[41] * 1.001) < 1e-9
    assert abs(t.exit_price - df["Open"].iloc[81] * 0.999) < 1e-9


def test_signal_on_last_bar_is_dropped():
    _, p = run_engine(ScriptedStrategy({-1: 1}), {"AAA": make_prices(seed=1)}, max_volatility=5.0)
    assert p.trades == []


def test_trades_record_the_strategy_label():
    strategy = ScriptedStrategy({40: 1, 80: -1})
    _, p = run_engine(strategy, {"AAA": make_prices(seed=1)}, max_volatility=5.0)
    assert p.trades and all(t.strategy == strategy.label + "@1d" for t in p.trades)


def test_no_lookahead_future_bars_do_not_change_past_trades():
    """Cutting off the future must not change any trade that finished before the cut."""
    full = {"AAA": make_prices(seed=1, bars=300)}
    cut = {"AAA": full["AAA"].iloc[:200].copy()}
    last = cut["AAA"].index[-1]
    _, a = run_engine(MacdStrategy(), full, max_volatility=5.0)
    _, b = run_engine(MacdStrategy(), cut, max_volatility=5.0)
    key = lambda t: (t.entry_date, round(t.entry_price, 9), t.exit_date, round(t.exit_price, 9), round(t.shares, 9))
    before_a = [key(t) for t in a.trades if t.exit_date < last]
    before_b = [key(t) for t in b.trades if t.exit_date < last]
    assert before_a and before_a == before_b


# ------------------------------------------------------------- several strategies, one portfolio
def test_first_assignment_gets_first_claim_on_cash():
    """Both symbols buy on the same bar with room for only one: config order decides who."""
    data = {"AAA": make_prices(seed=1), "BBB": make_prices(seed=2)}
    options = dict(max_allocation=1.0, target_risk=5.0, max_volatility=5.0)

    def winners(first, second):
        a = Assignment(ScriptedStrategy({60: 1, 100: -1}), [first])
        b = Assignment(ScriptedStrategy({60: 1, 100: -1}), [second])
        _, p = run_assignments([a, b], data, **options)
        return {t.symbol for t in p.trades}

    assert winners("AAA", "BBB") == {"AAA"}
    assert winners("BBB", "AAA") == {"BBB"}


def test_symbol_order_within_one_strategy_decides_too():
    data = {"AAA": make_prices(seed=1), "BBB": make_prices(seed=2)}
    options = dict(max_allocation=1.0, target_risk=5.0, max_volatility=5.0)
    _, p = run_assignments([Assignment(ScriptedStrategy({60: 1, 100: -1}), ["BBB", "AAA"])], data, **options)
    assert {t.symbol for t in p.trades} == {"BBB"}


def test_each_trade_is_labelled_with_its_own_strategy():
    data = {"AAA": make_prices(seed=1), "BBB": make_prices(seed=2)}
    sma, macd = SmaCrossoverStrategy(fast=10, slow=30), MacdStrategy()
    results, p = run_assignments([Assignment(sma, ["AAA"]), Assignment(macd, ["BBB"])], data, max_volatility=5.0)
    assert {t.strategy for t in p.trades if t.symbol == "AAA"} == {sma.label + "@1d"}
    assert {t.strategy for t in p.trades if t.symbol == "BBB"} == {macd.label + "@1d"}
    check_invariants(p, "two strategies")


def test_per_strategy_results_add_up_to_the_portfolio():
    data = {"AAA": make_prices(seed=1), "BBB": make_prices(seed=2)}
    sma, macd = SmaCrossoverStrategy(fast=10, slow=30), MacdStrategy()
    results, _ = run_assignments([Assignment(sma, ["AAA"]), Assignment(macd, ["BBB"])], data, max_volatility=5.0)
    assert set(results.by_strategy) == {sma.label + "@1d", macd.label + "@1d"}
    assert sum(s.trade_count for s in results.by_strategy.values()) == results.stats.trade_count
    assert abs(sum(s.total_return for s in results.by_strategy.values()) - results.stats.total_return) < 1e-6


def test_identical_strategies_merge():
    """Two entries with the same class and params run fine and report as one strategy."""
    data = {"AAA": make_prices(seed=1), "BBB": make_prices(seed=2)}
    results, p = run_assignments([Assignment(RsiStrategy(), ["AAA"]), Assignment(RsiStrategy(), ["BBB"])], data, max_volatility=5.0)
    assert list(results.by_strategy) in ([], [RsiStrategy().label + "@1d"])
    assert all(t.strategy == RsiStrategy().label + "@1d" for t in p.trades)
    check_invariants(p, "merged duplicates")


def test_symbol_assigned_twice_is_rejected():
    data = {"AAA": make_prices(seed=1)}
    try:
        BacktestEngine().run([Assignment(MacdStrategy(), ["AAA"]), Assignment(SmaCrossoverStrategy(), ["AAA"])], data)
        raise AssertionError("expected ValueError")
    except ValueError as e:
        assert "AAA" in str(e)


def test_assigned_symbol_without_data_is_rejected():
    try:
        BacktestEngine().run([Assignment(MacdStrategy(), ["ZZZ"])], {"AAA": make_prices(seed=1)})
        raise AssertionError("expected ValueError")
    except ValueError as e:
        assert "ZZZ" in str(e)


def test_unassigned_symbols_in_data_are_ignored():
    data = {"AAA": make_prices(seed=1), "BBB": make_prices(seed=2)}
    _, p = run_assignments([Assignment(MacdStrategy(), ["AAA"])], data, max_volatility=5.0)
    assert p.trades and all(t.symbol == "AAA" for t in p.trades)


# ------------------------------------------------------------- per-strategy P&L curves
def test_strategy_pnl_curves_add_up_to_portfolio_equity():
    """At every bar, the strategies' P&L sums to equity - initial cash, even with costs."""
    data = {"AAA": make_prices(seed=1), "BBB": make_prices(seed=2)}
    sma, macd = SmaCrossoverStrategy(fast=10, slow=30), MacdStrategy()
    results, p = run_assignments([Assignment(sma, ["AAA"]), Assignment(macd, ["BBB"])], data,
                                 max_volatility=5.0, commission=1.0, slippage_bps=5)
    assert set(results.pnl_curves) == {sma.label + "@1d", macd.label + "@1d"}
    total = sum(results.pnl_curves.values())
    equity = pd.Series([s.equity for s in p.history], index=[s.date for s in p.history]) - p.initial_cash
    assert len(total) == len(p.history)
    assert float((total - equity).abs().max()) < 1e-6


def test_pnl_curve_is_zero_before_the_first_trade():
    strategy = ScriptedStrategy({60: 1, 100: -1})
    results, _ = run_assignments([Assignment(strategy, ["AAA"])], {"AAA": make_prices(seed=1)}, max_volatility=5.0)
    curve = results.pnl_curves[strategy.label + "@1d"]
    assert (curve.iloc[:61] == 0).all()          # signal on bar 60, fill on bar 61's open
    assert curve.iloc[61] != 0


def test_pnl_curve_ends_at_the_strategys_total_profit_without_commission():
    data = {"AAA": make_prices(seed=1), "BBB": make_prices(seed=2)}
    sma, macd = SmaCrossoverStrategy(fast=10, slow=30), MacdStrategy()
    results, _ = run_assignments([Assignment(sma, ["AAA"]), Assignment(macd, ["BBB"])], data, max_volatility=5.0)
    for label, curve in results.pnl_curves.items():
        assert abs(curve.iloc[-1] - results.by_strategy[label].total_return) < 1e-6, label


def test_pnl_drawdown_is_reported_per_strategy():
    data = {"AAA": make_prices(seed=1), "BBB": make_prices(seed=2)}
    sma, macd = SmaCrossoverStrategy(fast=10, slow=30), MacdStrategy()
    results, _ = run_assignments([Assignment(sma, ["AAA"]), Assignment(macd, ["BBB"])], data, max_volatility=5.0)
    assert set(results.pnl_drawdowns) == set(results.pnl_curves)
    assert all(dd <= 0 for dd in results.pnl_drawdowns.values())


# ------------------------------------------------------------- buy-and-hold benchmark
def test_results_carry_portfolio_and_strategy_benchmarks():
    data = {"AAA": make_prices(seed=1), "BBB": make_prices(seed=2), "CCC": make_prices(seed=3)}
    sma, macd = SmaCrossoverStrategy(fast=10, slow=30), MacdStrategy()
    results, _ = run_assignments([Assignment(sma, ["AAA", "BBB"]), Assignment(macd, ["CCC"])], data, max_volatility=5.0)
    assert sorted(results.benchmark.symbols) == ["AAA", "BBB", "CCC"]
    assert set(results.strategy_benchmarks) == {sma.label + "@1d", macd.label + "@1d"}
    assert sorted(results.strategy_benchmarks[sma.label + "@1d"].symbols) == ["AAA", "BBB"]
    assert results.strategy_benchmarks[macd.label + "@1d"].symbols == ["CCC"]


def test_printout_shows_the_benchmark():
    data = {"AAA": make_prices(seed=1)}
    results, _ = run_assignments([Assignment(MacdStrategy(), ["AAA"])], data, max_volatility=5.0)
    text = str(results)
    assert "Buy and Hold" in text and "B&H %" in results.strategy_table()


def test_benchmark_ignores_unassigned_symbols():
    data = {"AAA": make_prices(seed=1), "BBB": make_prices(seed=2)}
    results, _ = run_assignments([Assignment(MacdStrategy(), ["AAA"])], data, max_volatility=5.0)
    assert results.benchmark.symbols == ["AAA"]


def test_merged_strategies_share_one_benchmark():
    data = {"AAA": make_prices(seed=1), "BBB": make_prices(seed=2)}
    results, _ = run_assignments([Assignment(RsiStrategy(), ["AAA"]), Assignment(RsiStrategy(), ["BBB"])], data, max_volatility=5.0)
    assert list(results.strategy_benchmarks) == [RsiStrategy().label + "@1d"]
    assert sorted(results.strategy_benchmarks[RsiStrategy().label + "@1d"].symbols) == ["AAA", "BBB"]


def test_benchmark_pays_the_same_costs_as_the_strategies():
    data = {"AAA": make_prices(seed=1)}
    free, _ = run_assignments([Assignment(MacdStrategy(), ["AAA"])], data, max_volatility=5.0)
    costly, _ = run_assignments([Assignment(MacdStrategy(), ["AAA"])], data, max_volatility=5.0, commission=5.0, slippage_bps=20)
    assert costly.benchmark.total_return < free.benchmark.total_return


# ------------------------------------------------------------- labels carry the interval
def test_labels_carry_the_interval():
    data = {"AAA": make_prices(seed=1)}
    sma = SmaCrossoverStrategy(fast=10, slow=30)
    results, p = run_assignments([Assignment(sma, ["AAA"])], data, max_volatility=5.0)
    assert Assignment(sma, ["AAA"]).label == "SmaCrossoverStrategy(10,30)@1d"
    assert p.trades and {t.strategy for t in p.trades} == {"SmaCrossoverStrategy(10,30)@1d"}
    assert list(results.by_strategy) == ["SmaCrossoverStrategy(10,30)@1d"]


def test_different_intervals_do_not_merge():
    data = {"AAA": make_prices(seed=1), "BBB": make_prices(seed=2)}
    a = Assignment(RsiStrategy(), ["AAA"], interval="1d")
    b = Assignment(RsiStrategy(), ["BBB"], interval="1h")
    assert a.label != b.label
    results, p = run_assignments([a, b], data, max_volatility=5.0)
    assert {t.strategy for t in p.trades} <= {a.label, b.label}
    assert set(results.strategy_benchmarks) == {a.label, b.label}


if __name__ == "__main__":
    sys.exit(1 if run_tests(globals(), "Engine") else 0)
