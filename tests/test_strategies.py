"""Every strategy: signals are valid and each one survives a full backtest."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # project root, so "tests.x" and "backtest.x" imports work
from tests._helpers import *
from backtest.engine import BacktestEngine
from models.assignment import Assignment
from strategies.crossover import SmaCrossoverStrategy, EmaCrossoverStrategy
from strategies.momentum import (
    RsiStrategy, RsiCenterlineStrategy,
    MacdStrategy, MacdZeroLineStrategy, MacdHistogramStrategy,
    StochasticStrategy, StochasticLevelStrategy, StochasticFilteredStrategy, StochasticCenterlineStrategy,
)
from strategies.trend import GoldenCrossStrategy
from strategies.base import Strategy

STRATEGIES = {
    "SMA 10/30": lambda: SmaCrossoverStrategy(fast=10, slow=30),
    "SMA 20/50": lambda: SmaCrossoverStrategy(fast=20, slow=50),
    "EMA 10/30": lambda: EmaCrossoverStrategy(fast=10, slow=30),
    "RSI default": lambda: RsiStrategy(),
    "RSI 7 (20/80)": lambda: RsiStrategy(period=7, oversold=20, overbought=80),
    "RSI centerline": lambda: RsiCenterlineStrategy(),
    "MACD": lambda: MacdStrategy(),
    "MACD fast (8/17/9)": lambda: MacdStrategy(fast=8, slow=17, signal=9),
    "MACD zero-line": lambda: MacdZeroLineStrategy(),
    "MACD histogram": lambda: MacdHistogramStrategy(),
    "Stochastic": lambda: StochasticStrategy(),
    "Stochastic level": lambda: StochasticLevelStrategy(),
    "Stochastic filtered": lambda: StochasticFilteredStrategy(),
    "Stochastic centerline": lambda: StochasticCenterlineStrategy(),
    "Golden cross (needs 200+ bars)": lambda: GoldenCrossStrategy(),
}

# Strategies that currently crash. Names listed here are skipped in the sweeps below so the
# other strategies still get tested. Keep this empty unless something is known to be broken.
KNOWN_BROKEN = set()


def working():
    return {n: b for n, b in STRATEGIES.items() if n not in KNOWN_BROKEN}


def test_every_strategy_returns_valid_signals():
    data = make_prices(seed=11, bars=400)
    for name, build in working().items():
        strategy = build()
        out = strategy.generate_signals(data.copy())
        assert isinstance(out, tuple) and len(out) == 3, f"{name}: must return (df, buy, sell)"
        df, buy, sell = out
        assert len(buy) == len(df) == len(sell), f"{name}: mask length"
        applied = strategy.apply_signals(df, buy, sell)
        assert set(applied["Signal"].unique()) <= {-1, 0, 1}, f"{name}: bad Signal values"
        if not name.startswith("Golden"):     # 200-bar warm-up leaves too little room for a cross on 400 bars
            assert (applied["Signal"] != 0).any(), f"{name}: produced no signals at all on 400 bars"


def test_every_strategy_survives_a_full_backtest():
    data = make_universe(bars=400)
    for name, build in working().items():
        results = BacktestEngine(max_volatility=5.0).run([Assignment(build(), list(data))], data)
        str(results)
        assert results.final_cash > 0, name


def test_signals_do_not_change_original_price_columns():
    data = make_prices(seed=4, bars=300)
    for name, build in working().items():
        df, buy, sell = build().generate_signals(data.copy())
        assert df["Close"].equals(data["Close"]), f"{name} altered Close"


def test_short_data_does_not_crash():
    short = make_prices(seed=2, bars=40)
    for name, build in working().items():
        try:
            BacktestEngine(max_volatility=5.0).run([Assignment(build(), ["AAA"])], {"AAA": short})
        except Exception as e:
            raise AssertionError(f"{name} crashed on 40 bars: {e!r}")


def test_stochastic_columns_match_the_indicator():
    """
    Regression test for a bug: the Stochastic strategies once looked for 'Stochastic_%K_<k>_Close'
    while add_stochastic() creates 'Stochastic_%K_<period>_<smooth>' (e.g. 'Stochastic_%K_14_3'),
    so every Stochastic strategy raised KeyError. Try non-default periods too, since both
    numbers appear in the column names.
    """
    data = make_prices(seed=11, bars=400)
    for k_period, d_period in [(14, 3), (9, 5), (5, 2)]:
        for cls in (StochasticStrategy, StochasticLevelStrategy, StochasticFilteredStrategy, StochasticCenterlineStrategy):
            df, buy, sell = cls(k_period=k_period, d_period=d_period).generate_signals(data.copy())
            assert f"Stochastic_%K_{k_period}_{d_period}" in df.columns, (cls.__name__, k_period, d_period)
            assert len(buy) == len(df) == len(sell)


# ------------------------------------------------------------- warmup
ALL_STRATEGIES = [
    SmaCrossoverStrategy, EmaCrossoverStrategy, GoldenCrossStrategy,
    RsiStrategy, RsiCenterlineStrategy,
    MacdStrategy, MacdZeroLineStrategy, MacdHistogramStrategy,
    StochasticStrategy, StochasticLevelStrategy, StochasticFilteredStrategy, StochasticCenterlineStrategy,
]


def _indicator_start(strategy, df):
    """Index of the first bar where every indicator column the strategy adds has a value."""
    before = set(df.columns)
    out, _, _ = strategy.generate_signals(df.copy())
    added = [c for c in out.columns if c not in before]
    assert added, f"{strategy.label} added no indicator columns"
    return max(out.index.get_loc(out[c].first_valid_index()) for c in added)


def test_warmup_matches_the_indicators():
    """warmup = first bar every indicator is defined, plus one bar to compare against (a cross needs two)."""
    df = make_prices(seed=1, bars=400)
    for cls in ALL_STRATEGIES:
        strategy = cls()
        assert strategy.warmup == _indicator_start(strategy, df) + 2, cls.__name__


def test_warmup_follows_the_params():
    df = make_prices(seed=1, bars=400)
    for strategy in (SmaCrossoverStrategy(fast=5, slow=60), RsiStrategy(period=7), MacdStrategy(fast=8, slow=40, signal=5),
                     StochasticStrategy(k_period=21, d_period=5)):
        assert strategy.warmup == _indicator_start(strategy, df) + 2, strategy.label


def test_no_signal_before_warmup():
    df = make_prices(seed=1, bars=400)
    for cls in ALL_STRATEGIES:
        strategy = cls()
        _, buy, sell = strategy.generate_signals(df.copy())
        early = (buy | sell).iloc[: strategy.warmup - 1]
        assert not early.fillna(False).astype(bool).any(), cls.__name__


def test_warmup_must_be_defined():
    class NoWarmup(Strategy):
        def generate_signals(self, df):
            return df, pd.Series(False, index=df.index), pd.Series(False, index=df.index)
    try:
        NoWarmup().warmup
        raise AssertionError("expected NotImplementedError")
    except NotImplementedError:
        pass


# ------------------------------------------------------------- MACD uses standard EMAs
def test_macd_line_is_the_difference_of_standard_emas():
    df = make_prices(seed=1, bars=300)
    out, macd_col, signal_col, hist_col = MacdStrategy()._prepare_macd(df.copy())
    fast = df["Close"].ewm(span=12, adjust=False, min_periods=12).mean()
    slow = df["Close"].ewm(span=26, adjust=False, min_periods=26).mean()
    expected = fast - slow
    diff = (out[macd_col] - expected).abs().max()
    assert diff < 1e-9, f"MACD line differs from EMA(12) - EMA(26) by {diff}"
    signal = out[macd_col].ewm(span=9, adjust=False).mean()
    assert (out[signal_col] - signal).abs().max() < 1e-9
    assert (out[hist_col] - (out[macd_col] - out[signal_col])).abs().max() < 1e-9


if __name__ == "__main__":
    sys.exit(1 if run_tests(globals(), "Strategies") else 0)
