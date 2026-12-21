"""
The Portfolio & Risk screen (M3 step 7b): starting cash and costs, how positions are sized, and the
risk limits from ADD Section 9. Like the Strategies screen it saves autotrade.yaml through the service.

Shares of equity are stored as fractions (0.25) and shown as percents (25).
"""
from __future__ import annotations

import copy

from nicegui import ui

from ui.api import EngineClient, ServiceError
from ui.layout import frame

# (key, label, kind, help). kind: "money" ($), "pct" (shown x100), "count" (whole number), "bps" (basis points)
PORTFOLIO_FIELDS = [
    ("initial_cash", "Starting cash ($)", "money", "What the portfolio starts with."),
    ("commission", "Commission per trade ($)", "money", "Charged on every buy and every sell."),
    ("slippage_bps", "Slippage (basis points)", "bps",
     "Fills land this far past the next bar's open, against you: 5 = 0.05%."),
]

SIZING_FIELDS = [
    ("target_volatility", "Target volatility (% a year)", "pct",
     "Inside a budget, a symbol up to this volatility gets its whole slice; above it, the slice shrinks in proportion."),
    ("max_allocation", "Largest position (% of equity)", "pct", "No single position grows beyond this."),
    ("min_allocation", "Smallest position (% of equity)", "pct", "Buys smaller than this are skipped; 0 allows any size."),
    ("max_volatility", "Skip symbols above (% volatility a year)", "pct", "Too volatile to hold at all."),
    ("target_risk", "Risk per position without a budget (%)", "pct",
     "Only for strategies with no budget: position = this ÷ the symbol's volatility."),
    ("lookback", "Volatility lookback (bars)", "count", "Bars used to measure volatility. Blank: all history so far."),
]

LIMIT_FIELDS = [
    ("max_positions", "Open positions at most", "count", "Further buys are skipped while this many are held."),
    ("max_order_pct", "Largest order (% of equity)", "pct", "Bigger buys are cut down to this."),
    ("max_price_move", "Reject buys that fill this far from the last close (%)", "pct",
     "Protects against buying into a gap."),
    ("daily_loss", "Halt buys for a bar after losing (% in one bar)", "pct", "Sells still go through."),
    ("max_drawdown", "Halt buys after a fall from the peak of (%)", "pct", "Stays halted until reset. Sells still go through."),
    ("max_errors", "Halt after this many errors in a row", "count", "Broker or data errors; used from paper trading on."),
]


# The ADD Section 9 values, offered when a switched-off limit is switched back on.
DEFAULT_LIMITS = {"max_positions": 10, "max_order_pct": 0.30, "max_price_move": 0.05,
                  "daily_loss": 0.03, "max_drawdown": 0.15, "max_errors": 3}


# ------------------------------------------------------------- logic (tested in test_ui_risk.py)
def to_screen(value, kind: str):
    if value is None:
        return None
    return round(value * 100, 6) if kind == "pct" else value


def from_screen(value, kind: str):
    """A screen value back to the file's units. Blank stays None; percents become fractions; counts whole numbers."""
    if value in (None, ""):
        return None
    if kind == "pct":
        return round(float(value) / 100, 10)
    if kind == "count":
        if not float(value).is_integer():
            raise ValueError(f"{value} isn't a whole number")
        return int(value)
    return float(value)


def form_from_config(config: dict) -> dict:
    risk = config["risk"]
    return {
        "portfolio": {k: to_screen(config["portfolio"][k], kind) for k, _, kind, _ in PORTFOLIO_FIELDS},
        "sizing": {k: to_screen(risk[k], kind) for k, _, kind, _ in SIZING_FIELDS},
        "limits": {k: {"on": risk["limits"][k] is not None,
                       "value": to_screen(risk["limits"][k], kind) if risk["limits"][k] is not None
                       else to_screen(DEFAULT_LIMITS[k], kind)}
                   for k, _, kind, _ in LIMIT_FIELDS},
    }


def config_from_form(config: dict, form: dict) -> dict:
    """The full settings to save: everything as it was, with this screen's sections replaced. A limit
    that's switched off is saved as null, which the engine reads as 'no limit'."""
    updated = copy.deepcopy(config)
    for k, _, kind, _ in PORTFOLIO_FIELDS:
        updated["portfolio"][k] = from_screen(form["portfolio"][k], kind)
    for k, _, kind, _ in SIZING_FIELDS:
        updated["risk"][k] = from_screen(form["sizing"][k], kind)
    for k, _, kind, _ in LIMIT_FIELDS:
        limit = form["limits"][k]
        updated["risk"]["limits"][k] = from_screen(limit["value"], kind) if limit["on"] else None
    return updated


def has_changes(config: dict, form: dict) -> bool:
    try:
        return config_from_form(config, form) != config
    except (TypeError, ValueError):                 # a half-typed number counts as a change
        return True


# ------------------------------------------------------------- the page
def number_input(label: str, kind: str, help_text: str):
    fmt = {"money": "%.2f", "pct": "%g", "count": "%.0f", "bps": "%g"}[kind]
    step = {"money": 100, "pct": 1, "count": 1, "bps": 1}[kind]
    return ui.number(label, format=fmt, step=step, min=0).props(f'hint="{help_text}"').classes("w-full")


async def risk_page(engine: EngineClient) -> None:
    with await frame(engine, "/risk"):
        ui.label("Portfolio & Risk").classes("text-2xl font-semibold")
        try:
            config = await engine.get_config()
        except ServiceError:
            return
        state = {"config": config, "form": form_from_config(config)}

        @ui.refreshable
        def editor() -> None:
            form = state["form"]
            with ui.grid(columns=2).classes("w-full gap-4"):
                with ui.card().classes("w-full gap-4"):
                    ui.label("Portfolio").classes("text-lg font-medium")
                    for k, label, kind, help_text in PORTFOLIO_FIELDS:
                        number_input(label, kind, help_text).bind_value(form["portfolio"], k)
                with ui.card().classes("w-full gap-4"):
                    ui.label("Position sizing").classes("text-lg font-medium")
                    for k, label, kind, help_text in SIZING_FIELDS:
                        number_input(label, kind, help_text).bind_value(form["sizing"], k)
            with ui.card().classes("w-full gap-2"):
                ui.label("Risk limits").classes("text-lg font-medium")
                ui.label("Every buy passes these checks. A halt stops new buys only: sells always go through, "
                         "because exiting reduces risk. Switch a limit off to run without it.").classes("text-sm text-grey-7")
                for k, label, kind, help_text in LIMIT_FIELDS:
                    limit = form["limits"][k]
                    with ui.row().classes("w-full items-center gap-4 no-wrap"):
                        ui.switch().bind_value(limit, "on")
                        number_input(label, kind, help_text).bind_value(limit, "value") \
                            .bind_enabled_from(limit, "on").classes("grow")

        editor()

        ui.separator()
        with ui.row().classes("items-center gap-3"):
            save_button = ui.button("Save to autotrade.yaml", icon="save")
            ui.button("Discard changes", icon="undo", on_click=lambda: ui.navigate.reload()).props("flat")
            unsaved = ui.label().classes("text-sm text-orange-9")

        async def save() -> None:
            try:
                saved = await engine.save_config(config_from_form(state["config"], state["form"]))
            except ServiceError as e:
                ui.notify(str(e), type="negative", multi_line=True, timeout=10000, close_button=True)
                return
            except (TypeError, ValueError) as e:
                ui.notify(f"Check the numbers: {e}", type="negative")
                return
            state["config"] = saved
            state["form"] = form_from_config(saved)
            editor.refresh()
            ui.notify("Saved to autotrade.yaml", type="positive")

        save_button.on_click(save)
        ui.timer(0.5, lambda: unsaved.set_text(
            "Unsaved changes" if has_changes(state["config"], state["form"]) else ""))
