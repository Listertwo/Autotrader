from dataclasses import dataclass, field

import pandas as pd

from utils.logger import logger


@dataclass(frozen=True)
class RiskLimits:
    """Portfolio-level limits from ADD Section 9. None switches a limit off."""
    max_positions: int | None = 10
    max_order_pct: float | None = 0.30      # one order's value, as a share of equity
    max_price_move: float | None = 0.05     # buy fill vs last close
    daily_loss: float | None = 0.03         # vs the previous close
    max_drawdown: float | None = 0.15       # vs peak equity
    max_errors: int | None = 3              # broker/data errors in a row

    def __post_init__(self):
        for name in ("max_order_pct", "max_price_move", "daily_loss", "max_drawdown"):
            value = getattr(self, name)
            if value is not None and not 0 < value <= 1:
                raise ValueError(f"{name} must be between 0 and 1, or None to switch it off")
        for name in ("max_positions", "max_errors"):
            value = getattr(self, name)
            if value is not None and (not isinstance(value, int) or value < 1):
                raise ValueError(f"{name} must be a whole number of at least 1, or None to switch it off")


class RiskManager:
    """
    Every buy passes through here. Halts block new buys; sells are never blocked,
    because exiting reduces risk. Only the kill switch stops everything.
    """

    def __init__(self, limits: RiskLimits = RiskLimits()):
        self.limits = limits
        self.peak_equity: float | None = None
        self.last_equity: float | None = None
        self.halt_reason: str | None = None
        self._halt_bars: int | None = None   # bars left on a temporary halt; None = until reset()
        self.killed = False
        self.consecutive_errors = 0
        self.events: list[tuple[pd.Timestamp | None, str, str]] = []
        self._date: pd.Timestamp | None = None

    # ------------------------------------------------------------- state
    @property
    def halted(self) -> bool:
        return self.halt_reason is not None

    def _record(self, limit: str, what: str) -> None:
        self.events.append((self._date, limit, what))
        logger.warning("Risk | %s | %s | %s", self._date.date() if self._date is not None else "-", limit, what)

    def _halt(self, reason: str, bars: int | None) -> None:
        if self.killed:
            return
        if self.halted and self._halt_bars is None:
            return                            # already halted until reset: keep the first reason
        self.halt_reason = reason
        self._halt_bars = bars
        self._record(reason, "buys halted " + ("for 1 bar" if bars == 1 else f"for {bars} bars" if bars else "until reset"))

    # ------------------------------------------------------------- at each close
    def on_close(self, date: pd.Timestamp, equity: float) -> None:
        """Track peak and previous-close equity; trip the daily-loss or drawdown halt."""
        self._date = date

        # a temporary halt set at an earlier close has now covered its bar(s)
        if self.halted and self._halt_bars is not None:
            self._halt_bars -= 1
            if self._halt_bars <= 0:
                self._record(self.halt_reason, "halt lifted")
                self.halt_reason, self._halt_bars = None, None

        if self.peak_equity is None or equity > self.peak_equity:
            self.peak_equity = equity

        limit = self.limits.daily_loss
        if limit is not None and self.last_equity:
            change = equity / self.last_equity - 1
            if change <= -limit:
                self._halt(f"daily loss {change:.1%}", bars=1)

        limit = self.limits.max_drawdown
        if limit is not None and self.peak_equity:
            drawdown = equity / self.peak_equity - 1
            if drawdown <= -limit:
                self._halt(f"max drawdown {drawdown:.1%}", bars=None)

        self.last_equity = equity

    # ------------------------------------------------------------- before a buy order
    def can_open(self, open_positions: int, pending_buys: int) -> tuple[bool, str | None]:
        """False while halted, or when open positions plus pending buys are at the limit."""
        if self.halted:
            return False, self.halt_reason
        limit = self.limits.max_positions
        if limit is not None and open_positions + pending_buys >= limit:
            return False, f"max positions ({limit})"
        return True, None

    def can_sell(self) -> tuple[bool, str | None]:
        """Sells are only blocked by the kill switch."""
        return (False, self.halt_reason) if self.killed else (True, None)

    # ------------------------------------------------------------- when a buy fills
    def size_buy(self, target_value: float, fill_price: float, last_close: float, equity: float,
                 strategy_exposure: float = 0.0, strategy_budget: float | None = None) -> tuple[float, str | None]:
        """
        The dollar value this buy may use (0 = rejected) and why it was cut, if it was.
        Checks, in order: halt, price sanity, 30% order cap, room left in the strategy's budget.
        strategy_budget is a share of equity (max_capital); strategy_exposure is the market
        value the strategy already holds.
        """
        if self.halted:
            return 0.0, self.halt_reason

        limit = self.limits.max_price_move
        if limit is not None and last_close and abs(fill_price / last_close - 1) > limit + 1e-12:   # tolerance: 105/100 - 1 is 0.05000000000000004
            reason = f"price moved {fill_price / last_close - 1:+.1%} from last close"
            self._record("order sanity", reason + ": buy rejected")
            return 0.0, reason

        value, reason = target_value, None

        limit = self.limits.max_order_pct
        if limit is not None and value > limit * equity:
            value, reason = limit * equity, f"order capped at {limit:.0%} of equity"

        if strategy_budget is not None:
            room = max(0.0, strategy_budget * equity - strategy_exposure)
            if value > room:
                value, reason = room, "strategy budget"

        if reason:
            self._record(reason, f"buy cut from ${target_value:,.2f} to ${value:,.2f}")
        return value, reason

    # ------------------------------------------------------------- paper-trading controls
    def record_error(self) -> None:
        self.consecutive_errors += 1
        limit = self.limits.max_errors
        if limit is not None and self.consecutive_errors >= limit:
            self._halt(f"{self.consecutive_errors} errors in a row", bars=None)

    def record_success(self) -> None:
        self.consecutive_errors = 0

    def kill(self, reason: str = "kill switch") -> None:
        """Stop everything: no buys and no sells until reset(). The loop also cancels open orders."""
        self.killed = True
        self.halt_reason, self._halt_bars = reason, None
        self._record(reason, "all trading stopped")

    def reset(self) -> None:
        """Clear any halt, including the kill switch (the UI's reset button). Peak equity restarts from now."""
        if self.halted:
            self._record(self.halt_reason, "reset")
        self.halt_reason, self._halt_bars, self.killed = None, None, False
        self.consecutive_errors = 0
        self.peak_equity = self.last_equity