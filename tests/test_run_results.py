"""M2 step 6: RunResults, statistics annualised from the interval, and benchmarks that start after warmup."""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # project root
from tests._helpers import *
from backtest.benchmark import buy_and_hold
from backtest.engine import BacktestEngine
from models.assignment import Assignment
from models.results import RunResults
from strategies.crossover import SmaCrossoverStrategy
from strategies.momentum import RsiStrategy
from tests.test_engine import ScriptedStrategy, run_assignments
from utils.intervals import PERIODS_PER_YEAR, periods_per_year


# ------------------------------------------------------------- the rename
def test_old_name_still_works():
    from models.results import BacktestResults
    assert BacktestResults is RunResults


def test_engine_returns_run_results():
    results = BacktestEngine(max_volatility=5.0).run([Assignment(RsiStrategy(), ["AAA"])], {"AAA": make_prices(seed=1)})
    assert isinstance(results, RunResults)


# ------------------------------------------------------------- periods per year
def test_periods_per_year():
    assert periods_per_year("1d") == 252
    assert periods_per_year("1h") == 252 * 7
    assert periods_per_year("5m") == 252 * 78
    assert periods_per_year("1wk") == 52 and periods_per_year("1mo") == 12


def test_unknown_interval_is_an_error():
    try:
        periods_per_year("3d")
        raise AssertionError("expected ValueError")
    except ValueError as e:
        assert "3d" in str(e) and "1d" in str(e)


def test_every_interval_has_a_positive_whole_number():
    assert all(isinstance(n, int) and n > 0 for n in PERIODS_PER_YEAR.values())


def test_engine_derives_trading_periods_from_the_interval():
    assert BacktestEngine().trading_periods == 252
    assert BacktestEngine(interval="1h").trading_periods == 252 * 7
    assert BacktestEngine(interval="1h").risk.trading_periods == 252 * 7      # volatility for sizing too
    assert BacktestEngine(interval="1h", trading_periods=100).trading_periods == 100   # an explicit value wins


def test_engine_from_config_uses_the_data_interval():
    from utils.config_loader import load_config
    text = "data: {interval: 1h}\nstrategies:\n  - class: RsiStrategy\n    symbols: [AAA]\n"
    with tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False) as f:
        f.write(text)
    assert BacktestEngine.from_config(load_config(f.name)).trading_periods == 252 * 7


def test_statistics_scale_with_the_square_root_of_periods():
    returns = pd.Series(np.random.default_rng(1).normal(0.001, 0.01, 500))
    daily, hourly = RunResults.calculate_volatility(returns, 252), RunResults.calculate_volatility(returns, 252 * 7)
    assert abs(hourly / daily - 7 ** 0.5) < 1e-12
    s_daily, s_hourly = RunResults.calculate_sharpe(returns, 252)[0], RunResults.calculate_sharpe(returns, 252 * 7)[0]
    assert abs(s_hourly / s_daily - 7 ** 0.5) < 1e-12
    so_daily, so_hourly = RunResults.calculate_sortino(returns, 252), RunResults.calculate_sortino(returns, 252 * 7)
    assert abs(so_hourly / so_daily - 7 ** 0.5) < 1e-12


def test_daily_defaults_are_unchanged():
    returns = pd.Series(np.random.default_rng(2).normal(0.001, 0.01, 300))
    assert RunResults.calculate_volatility(returns) == returns.std() * 252 ** 0.5


def test_results_record_the_periods_they_used():
    data = {"AAA": make_prices(seed=1)}
    results, _ = run_assignments([Assignment(RsiStrategy(), ["AAA"])], data, max_volatility=5.0, interval="1h")
    assert results.trading_periods == 252 * 7


# ------------------------------------------------------------- benchmark start
def bars(dates, opens, closes):
    return pd.DataFrame({"Open": opens, "Close": closes}, index=pd.to_datetime(dates), dtype=float)


def test_benchmark_start_date_is_honoured():
    data = {"AAA": bars(["2026-01-02", "2026-01-05", "2026-01-06"], [100, 110, 120], [100, 110, 120])}
    b = buy_and_hold(data, ["AAA"], 10_000, start=pd.Timestamp("2026-01-05"))
    assert b.equity.index[0] == pd.Timestamp("2026-01-05")
    assert abs(b.total_return - (120 / 110 - 1)) < 1e-12                # bought at the 110 open


def test_benchmark_start_between_bars_uses_the_next_bar():
    data = {"AAA": bars(["2026-01-02", "2026-01-06"], [100, 110], [100, 110])}
    assert buy_and_hold(data, ["AAA"], 10_000, start=pd.Timestamp("2026-01-04")).equity.index[0] == pd.Timestamp("2026-01-06")


def test_benchmark_never_starts_before_every_symbol_has_data():
    data = {"OLD": bars(["2026-01-02", "2026-01-05", "2026-01-06"], [1, 2, 3], [1, 2, 3]),
            "NEW": bars(["2026-01-05", "2026-01-06"], [10, 11], [10, 11])}
    b = buy_and_hold(data, ["OLD", "NEW"], 10_000, start=pd.Timestamp("2026-01-02"))
    assert b.equity.index[0] == pd.Timestamp("2026-01-05")


def test_engine_benchmark_starts_at_the_first_possible_fill():
    """SMA 10/30 needs 31 bars of warmup, so its first fill (and the benchmark's purchase) is bar 31."""
    df = make_prices(seed=1, bars=200)
    sma = SmaCrossoverStrategy(fast=10, slow=30)
    results, _ = run_assignments([Assignment(sma, ["AAA"])], {"AAA": df}, max_volatility=5.0)
    assert sma.warmup == 31
    assert results.benchmark.equity.index[0] == df.index[31]
    assert results.strategy_benchmarks[sma.label + "@1d"].equity.index[0] == df.index[31]


def test_each_strategy_benchmark_follows_its_own_warmup():
    data = {"AAA": make_prices(seed=1, bars=300), "BBB": make_prices(seed=2, bars=300)}
    sma, rsi = SmaCrossoverStrategy(fast=10, slow=30), RsiStrategy()
    results, _ = run_assignments([Assignment(sma, ["AAA"]), Assignment(rsi, ["BBB"])], data, max_volatility=5.0)
    assert results.strategy_benchmarks[sma.label + "@1d"].equity.index[0] == data["AAA"].index[sma.warmup]
    assert results.strategy_benchmarks[rsi.label + "@1d"].equity.index[0] == data["BBB"].index[rsi.warmup]
    first = min(data["AAA"].index[sma.warmup], data["BBB"].index[rsi.warmup])
    assert results.benchmark.equity.index[0] == first                    # the portfolio's: the earliest strategy


def test_no_trade_can_come_before_the_benchmark_starts():
    data = {"AAA": make_prices(seed=1, bars=300)}
    results, p = run_assignments([Assignment(SmaCrossoverStrategy(fast=10, slow=30), ["AAA"])], data, max_volatility=5.0)
    assert p.trades and min(t.entry_date for t in p.trades) >= results.benchmark.equity.index[0]


def test_warmup_longer_than_the_data_does_not_crash():
    df = make_prices(seed=1, bars=60)
    from strategies.trend import GoldenCrossStrategy
    results, _ = run_assignments([Assignment(GoldenCrossStrategy(), ["AAA"])], {"AAA": df}, max_volatility=5.0)
    assert results.benchmark.equity.index[0] == df.index[-1]


# ------------------------------------------------------------- summary() (M3 step 3)
def test_summary_matches_the_results():
    data = {"AAA": make_prices(seed=1, bars=300), "BBB": make_prices(seed=2, bars=300)}
    a = [Assignment(SmaCrossoverStrategy(fast=10, slow=30), ["AAA"], max_capital=0.5), Assignment(RsiStrategy(), ["BBB"])]
    results, p = run_assignments(a, data, max_volatility=5.0, commission=1.0)
    m = results.summary()
    assert m["trades"] == results.stats.trade_count and m["sharpe_ratio"] == results.sharpe_ratio
    assert m["total_return"] == p.history[-1].equity / results.initial_cash - 1
    assert m["benchmark_return"] == results.benchmark.total_return
    assert set(m["by_strategy"]) == set(results.by_strategy)
    sma = SmaCrossoverStrategy(fast=10, slow=30).label + "@1d"
    assert m["by_strategy"][sma]["budget_return"] == results.budget_return(sma)


def test_summary_is_strict_json():
    """No NaN or Infinity: browsers and FastAPI reject them. A profit factor with no losing trades becomes None."""
    import json
    data = {"AAA": make_prices(seed=2, bars=150)}                # seed 2: the one trade is a winner
    results, _ = run_assignments([Assignment(ScriptedStrategy({40: 1, 60: -1}), ["AAA"])], data, max_volatility=5.0)
    assert results.stats.losses == 0 and results.stats.profit_factor == float("inf")
    m = results.summary()
    json.dumps(m, allow_nan=False)                               # raises if any value is NaN or infinite
    assert m["profit_factor"] is None


def test_summary_of_a_run_with_no_trades():
    import json
    data = {"AAA": make_prices(seed=1, bars=100)}
    results, _ = run_assignments([Assignment(ScriptedStrategy({}), ["AAA"])], data, max_volatility=5.0)
    m = results.summary()
    json.dumps(m, allow_nan=False)
    assert m["trades"] == 0 and m["total_return"] == 0.0


if __name__ == "__main__":
    sys.exit(1 if run_tests(globals(), "RunResults") else 0)
