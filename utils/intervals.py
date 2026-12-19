"""Bars per year for each bar interval, so annualised statistics follow the data instead of assuming daily bars."""

TRADING_DAYS = 252

# US regular session: 6.5 hours = 390 minutes. yfinance's 1h bars start on the half hour, giving 7 bars a day.
PERIODS_PER_YEAR = {
    "1m": TRADING_DAYS * 390,
    "2m": TRADING_DAYS * 195,
    "5m": TRADING_DAYS * 78,
    "15m": TRADING_DAYS * 26,
    "30m": TRADING_DAYS * 13,
    "1h": TRADING_DAYS * 7,
    "1d": TRADING_DAYS,
    "1wk": 52,
    "1mo": 12,
}


def periods_per_year(interval: str) -> int:
    """How many bars of this interval make one trading year, e.g. periods_per_year("1d") == 252."""
    if interval not in PERIODS_PER_YEAR:
        raise ValueError(f"unknown interval {interval!r}; known: {', '.join(PERIODS_PER_YEAR)}")
    return PERIODS_PER_YEAR[interval]
