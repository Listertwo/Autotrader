from abc import ABC, abstractmethod

import pandas as pd

class DataFeed(ABC):
    @abstractmethod
    def dates(self) -> pd.DatetimeIndex:
        """Every date with at least one bar, in order."""
        pass

    @abstractmethod
    def bars(self, date: pd.Timestamp) -> dict[str, pd.Series]:
        """{symbol: that day's row} for the symbols that have a bar on this date."""
        pass

    @abstractmethod
    def history(self, symbol: str, date: pd.Timestamp) -> pd.DataFrame:
        """That symbol's bars up to and including this date."""
        pass

class HistoricalFeed(DataFeed):
    """Backtest feed over data already downloaded: {symbol: DataFrame}."""

    def __init__(self, data: dict[str, pd.DataFrame]):
        self._data = {symbol: df.sort_index() for symbol, df in data.items()}
        all_dates = set()
        for df in self._data.values():
            all_dates.update(df.index)
        self._dates = sorted(all_dates)

    @property
    def symbols(self) -> list[str]:
        return list(self._data)

    def dates(self) -> list[pd.Timestamp]:
        return list(self._dates)

    def bars(self, date: pd.Timestamp) -> dict[str, pd.Series]:
        return {symbol: df.loc[date] for symbol, df in self._data.items() if date in df.index}

    def history(self, symbol: str, date: pd.Timestamp) -> pd.DataFrame:
        return self._data[symbol].loc[:date]