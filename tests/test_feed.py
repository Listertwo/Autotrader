"""HistoricalFeed: dates in order, each day's bars, and history up to a date."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # project root
from tests._helpers import *
from data.feed import DataFeed, HistoricalFeed


def frame(dates, closes):
    idx = pd.to_datetime(dates)
    closes = [float(c) for c in closes]
    return pd.DataFrame({"Open": closes, "High": closes, "Low": closes, "Close": closes, "Volume": 1.0}, index=idx)


def two_symbols():
    """AAA trades every day; BBB is missing Jan 6 and starts a day late."""
    return {
        "AAA": frame(["2026-01-02", "2026-01-05", "2026-01-06", "2026-01-07"], [100, 101, 102, 103]),
        "BBB": frame(["2026-01-05", "2026-01-07"], [50, 52]),
    }


T = pd.Timestamp


# ------------------------------------------------------------- the interface
def test_historical_feed_is_a_data_feed():
    assert isinstance(HistoricalFeed({}), DataFeed)


def test_data_feed_interface_cannot_be_instantiated():
    try:
        DataFeed()
        raise AssertionError("expected TypeError")
    except TypeError:
        pass


# ------------------------------------------------------------- dates
def test_dates_are_the_sorted_union_of_every_symbols_dates():
    feed = HistoricalFeed(two_symbols())
    assert feed.dates() == [T("2026-01-02"), T("2026-01-05"), T("2026-01-06"), T("2026-01-07")]


def test_dates_has_no_duplicates():
    data = {"AAA": frame(["2026-01-02", "2026-01-05"], [1, 2]), "BBB": frame(["2026-01-02", "2026-01-05"], [3, 4])}
    assert HistoricalFeed(data).dates() == [T("2026-01-02"), T("2026-01-05")]


def test_dates_returns_a_copy():
    feed = HistoricalFeed(two_symbols())
    feed.dates().clear()
    assert len(feed.dates()) == 4


def test_empty_feed_has_no_dates():
    assert HistoricalFeed({}).dates() == []


def test_symbols_lists_what_the_feed_holds():
    assert sorted(HistoricalFeed(two_symbols()).symbols) == ["AAA", "BBB"]


# ------------------------------------------------------------- bars
def test_bars_gives_each_symbols_row_for_that_day():
    bars = HistoricalFeed(two_symbols()).bars(T("2026-01-05"))
    assert set(bars) == {"AAA", "BBB"}
    assert bars["AAA"]["Close"] == 101.0 and bars["BBB"]["Close"] == 50.0
    assert bars["AAA"]["Open"] == 101.0


def test_bars_leaves_out_symbols_with_no_bar_that_day():
    feed = HistoricalFeed(two_symbols())
    assert set(feed.bars(T("2026-01-06"))) == {"AAA"}     # BBB missing Jan 6
    assert set(feed.bars(T("2026-01-02"))) == {"AAA"}     # BBB not started yet


def test_bars_on_a_date_no_symbol_has():
    assert HistoricalFeed(two_symbols()).bars(T("2026-01-03")) == {}


def test_bars_rows_are_series_with_ohlcv():
    row = HistoricalFeed(two_symbols()).bars(T("2026-01-07"))["BBB"]
    assert isinstance(row, pd.Series)
    assert {"Open", "High", "Low", "Close", "Volume"} <= set(row.index)


# ------------------------------------------------------------- history
def test_history_stops_at_the_date_inclusive():
    h = HistoricalFeed(two_symbols()).history("AAA", T("2026-01-05"))
    assert list(h.index) == [T("2026-01-02"), T("2026-01-05")]
    assert list(h["Close"]) == [100.0, 101.0]


def test_history_on_a_date_the_symbol_skipped():
    """BBB has no Jan 6 bar: history up to Jan 6 ends at its last bar before it."""
    h = HistoricalFeed(two_symbols()).history("BBB", T("2026-01-06"))
    assert list(h.index) == [T("2026-01-05")]


def test_history_before_the_symbol_starts_is_empty():
    assert HistoricalFeed(two_symbols()).history("BBB", T("2026-01-02")).empty


def test_history_gives_what_risk_volatility_needs():
    """Risk.volatility on history(symbol, date) must equal Risk.volatility on the full frame (it ignores the date itself)."""
    from risk.riskclass import Risk
    df = make_prices(seed=3, bars=120)
    feed = HistoricalFeed({"AAA": df})
    risk = Risk()
    for date in (df.index[30], df.index[60], df.index[-1]):
        a, b = risk.volatility(feed.history("AAA", date), date), risk.volatility(df, date)
        assert (pd.isna(a) and pd.isna(b)) or abs(a - b) < 1e-12, date


# ------------------------------------------------------------- input handling
def test_unsorted_input_comes_out_sorted():
    df = two_symbols()["AAA"].iloc[[3, 0, 2, 1]]
    feed = HistoricalFeed({"AAA": df})
    assert feed.dates() == sorted(feed.dates())
    assert list(feed.history("AAA", T("2026-01-06"))["Close"]) == [100.0, 101.0, 102.0]


def test_feed_does_not_change_the_callers_data():
    data = {"AAA": two_symbols()["AAA"].iloc[[3, 0, 2, 1]]}
    before = list(data["AAA"].index)
    HistoricalFeed(data)
    assert list(data["AAA"].index) == before


if __name__ == "__main__":
    sys.exit(1 if run_tests(globals(), "Feed") else 0)
