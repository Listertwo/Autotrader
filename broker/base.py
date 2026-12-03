from abc import ABC, abstractmethod

import pandas as pd

from models.order import Order, Fill

class Broker(ABC):
    @abstractmethod
    def submit(self, order: Order) -> None:
        pass

    @abstractmethod
    def process(self, date: pd.Timestamp, bars: dict[str, pd.Series]) -> list[Fill]:
        pass

    @abstractmethod
    def cancel_all(self) -> list[Order]:
        pass

    @property
    @abstractmethod
    def pending(self) -> list[Order]:
        pass