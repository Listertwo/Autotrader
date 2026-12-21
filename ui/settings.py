"""
The Settings screen (M3 step 8a): the run mode, default data settings, where AutoTrade listens, and the
broker. Saves autotrade.yaml through the service, like the Strategies and Portfolio & Risk screens.
"""
from __future__ import annotations

import copy

from nicegui import ui

from ui.api import EngineClient, ServiceError
from ui.backtest import INTERVALS, PERIODS
from ui.layout import frame

MODES = {"backtest": "Backtest", "paper": "Paper trading", "live": "Live trading"}
AVAILABLE_MODES = ["backtest"]            # paper arrives in M4, live after v1


# ------------------------------------------------------------- logic (tested in test_ui_settings.py)
def form_from_config(config: dict) -> dict:
    return {
        "mode": config["mode"],
        "period": config["data"]["period"],
        "interval": config["data"]["interval"],
        "port": config["service"]["port"],
        "ui_port": config["service"]["ui_port"],
    }


def config_from_form(config: dict, form: dict) -> dict:
    updated = copy.deepcopy(config)
    updated["mode"] = form["mode"]
    updated["data"]["period"] = form["period"]
    updated["data"]["interval"] = form["interval"]
    for key in ("port", "ui_port"):
        value = form[key]
        if value is None or not float(value).is_integer():
            raise ValueError(f"{key} must be a whole number")
        updated["service"][key] = int(value)
    return updated


def has_changes(config: dict, form: dict) -> bool:
    try:
        return config_from_form(config, form) != config
    except (TypeError, ValueError):
        return True


def mode_options(current: str) -> dict:
    """The modes you can pick now, plus the file's current one so it still shows if it was set by hand."""
    return {k: MODES[k] for k in MODES if k in AVAILABLE_MODES or k == current}


def restart_needed(before: dict, after: dict) -> bool:
    """Ports are read when AutoTrade starts, so changing them only takes effect after a restart."""
    return before["service"] != after["service"]


# ------------------------------------------------------------- the page
async def settings_page(engine: EngineClient) -> None:
    with await frame(engine, "/settings"):
        ui.label("Settings").classes("text-2xl font-semibold")
        try:
            config = await engine.get_config()
        except ServiceError:
            return
        state = {"config": config, "form": form_from_config(config)}
        form = state["form"]

        with ui.card().classes("w-full gap-3"):
            ui.label("Mode").classes("text-lg font-medium")
            ui.select(mode_options(config["mode"]), label="Mode").bind_value(form, "mode").classes("w-80")
            ui.label("Backtest is the only mode so far. Paper trading arrives in M4, once a broker is chosen; "
                     "live trading comes after v1.").classes("text-sm text-grey-7")

        with ui.card().classes("w-full gap-3"):
            ui.label("Market data").classes("text-lg font-medium")
            ui.label("Source: Yahoo Finance (yfinance). The period and bars here are the defaults the Backtest "
                     "screen starts from.").classes("text-sm text-grey-7")
            with ui.row().classes("gap-4"):
                ui.select(PERIODS, label="Period").bind_value(form, "period").classes("w-32")
                ui.select(INTERVALS, label="Bars").bind_value(form, "interval").classes("w-64")

        with ui.card().classes("w-full gap-3"):
            ui.label("Where AutoTrade listens").classes("text-lg font-medium")
            ui.label(f"Both stay on this computer ({config['service']['host']}): neither has a login. "
                     "Port changes take effect the next time you start AutoTrade.").classes("text-sm text-grey-7")
            with ui.row().classes("gap-4"):
                ui.number("Engine service port", min=1024, max=65535, step=1, format="%.0f") \
                    .bind_value(form, "port").classes("w-48")
                ui.number("UI port", min=1024, max=65535, step=1, format="%.0f") \
                    .bind_value(form, "ui_port").classes("w-48")

        with ui.card().classes("w-full gap-1"):
            ui.label("Broker").classes("text-lg font-medium")
            broker = config["broker"]["name"] or "None chosen yet"
            ui.label(f"{broker}. Choosing a broker for US stocks and ETFs is the gate before M4 "
                     "(ADD Section 6).").classes("text-sm text-grey-7")

        ui.separator()
        with ui.row().classes("items-center gap-3"):
            save_button = ui.button("Save to autotrade.yaml", icon="save")
            ui.button("Discard changes", icon="undo", on_click=lambda: ui.navigate.reload()).props("flat")
            unsaved = ui.label().classes("text-sm text-orange-9")

        async def save() -> None:
            try:
                updated = config_from_form(state["config"], form)
                saved = await engine.save_config(updated)
            except ServiceError as e:
                ui.notify(str(e), type="negative", multi_line=True, timeout=10000, close_button=True)
                return
            except (TypeError, ValueError) as e:
                ui.notify(f"Check the numbers: {e}", type="negative")
                return
            restart = restart_needed(state["config"], saved)
            state["config"] = saved
            ui.notify("Saved to autotrade.yaml" + (". Restart AutoTrade to use the new ports." if restart else ""),
                      type="positive", timeout=8000 if restart else 3000)

        save_button.on_click(save)
        ui.timer(0.5, lambda: unsaved.set_text("Unsaved changes" if has_changes(state["config"], form) else ""))