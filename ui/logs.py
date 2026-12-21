"""
The Logs screen (M3 step 8a): the newest lines of application.log and error.log, read through the service.
It refreshes itself every few seconds while Follow is on, so you can watch a backtest work.
"""
from __future__ import annotations

from nicegui import ui

from ui.api import EngineClient, ServiceError
from ui.layout import frame

LOGS = {"application": "Everything", "error": "Errors only"}
LEVELS = ["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]
LINE_COUNTS = [100, 200, 500, 1000]


# ------------------------------------------------------------- logic (tested in test_ui_logs.py)
def line_level(line: str) -> str | None:
    """'2026-12-21 15:54:07,123 | Autotrader | INFO | ...' -> 'INFO'. None for lines that aren't records
    (a traceback's continuation lines), which belong to the record above them."""
    parts = line.split(" | ")
    return parts[2].strip() if len(parts) >= 4 and parts[2].strip() in LEVELS else None


def filter_lines(lines: list[str], lowest: str = "DEBUG", text: str = "") -> list[str]:
    """Keep records at `lowest` level or above that contain `text` (any case), with their continuation lines."""
    floor = LEVELS.index(lowest)
    wanted = text.lower()
    kept, keep_current = [], False
    for line in lines:
        level = line_level(line)
        if level is not None:
            keep_current = LEVELS.index(level) >= floor and wanted in line.lower()
        if keep_current:
            kept.append(line)
    return kept


# ------------------------------------------------------------- the page
async def logs_page(engine: EngineClient) -> None:
    with await frame(engine, "/logs"):
        ui.label("Logs").classes("text-2xl font-semibold")
        settings = {"name": "application", "lines": 200, "lowest": "DEBUG", "text": "", "follow": True}

        with ui.row().classes("w-full items-center gap-4"):
            ui.toggle(LOGS).bind_value(settings, "name").on_value_change(lambda: refresh())
            ui.select(LEVELS, label="At least").bind_value(settings, "lowest").classes("w-32") \
                .on_value_change(lambda: refresh())
            ui.select(LINE_COUNTS, label="Last lines").bind_value(settings, "lines").classes("w-32") \
                .on_value_change(lambda: refresh())
            ui.input("Search", placeholder="e.g. GOOG or job 3").bind_value(settings, "text").classes("w-64") \
                .on_value_change(lambda: refresh())
            ui.space()
            ui.switch("Follow").bind_value(settings, "follow").tooltip("Refresh every 3 seconds")
            ui.button(icon="refresh", on_click=lambda: refresh()).props("flat round").tooltip("Refresh now")

        status = ui.label().classes("text-xs text-grey-7")
        view = ui.log(max_lines=1000).classes("w-full h-[60vh] font-mono text-xs bg-grey-1")

        async def refresh() -> None:
            try:
                lines = await engine.log(settings["name"], int(settings["lines"]))
            except ServiceError as e:
                status.set_text(str(e))
                return
            shown = filter_lines(lines, settings["lowest"], settings["text"] or "")
            view.clear()
            for line in shown:
                view.push(line)
            status.set_text(f"{len(shown)} of the last {len(lines)} lines of {settings['name']}.log"
                            if lines else f"{settings['name']}.log is empty.")

        async def follow() -> None:
            if settings["follow"]:
                await refresh()

        await refresh()
        ui.timer(3.0, follow)