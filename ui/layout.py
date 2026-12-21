"""
The frame every screen shares: a header (name, mode, service status) and the menu on the left.
A screen calls `await frame(engine, path)` and puts its own content in the column that comes back.
"""
from __future__ import annotations

from nicegui import ui

from ui.api import EngineClient, ServiceError

# (menu name, address, Material icon name). Order = order in the menu.
SCREENS = [
    ("Dashboard", "/", "dashboard"),
    ("Strategies", "/strategies", "tune"),
    ("Portfolio & Risk", "/risk", "shield"),
    ("Backtest", "/backtest", "query_stats"),
    ("Settings", "/settings", "settings"),
    ("Logs", "/logs", "article"),
]

MODE_COLORS = {"backtest": "grey-7", "paper": "blue-7", "live": "red-7"}


async def frame(engine: EngineClient, current: str) -> ui.column:
    try:
        mode = (await engine.get_config())["mode"]
    except ServiceError:
        mode = None

    with ui.header().classes("items-center bg-white text-grey-9 border-b border-gray-200 px-4 py-2"):
        ui.icon("show_chart", size="sm").classes("text-primary")
        ui.label("AutoTrade").classes("text-lg font-semibold")
        if mode:
            ui.badge(mode.upper(), color=MODE_COLORS.get(mode, "grey-7")).classes("ml-2")
        ui.space()
        dot = ui.icon("circle", size="xs")
        status = ui.label().classes("text-sm text-grey-7")

    with ui.left_drawer(value=True, bordered=True).classes("bg-grey-1 q-pa-sm").props("width=210"):
        for name, path, icon in SCREENS:
            active = path == current
            with ui.link(target=path).classes(
                    "w-full no-underline rounded px-3 py-2 flex items-center gap-3 "
                    + ("bg-primary text-white" if active else "text-grey-9 hover:bg-grey-3")):
                ui.icon(icon, size="xs")
                ui.label(name).classes("text-sm")

    async def check() -> None:
        up = await engine.is_up()
        dot.classes(replace="text-positive" if up else "text-negative")
        status.set_text("Engine service running" if up else "Engine service not running")

    await check()
    ui.timer(5.0, check)                        # keeps the dot honest if the service stops later

    content = ui.column().classes("w-full max-w-6xl mx-auto p-6 gap-4")
    if mode is None:
        with content, ui.card().classes("w-full bg-red-50 border border-red-200"):
            ui.label("Can't reach the engine service").classes("font-semibold text-red-9")
            ui.markdown("Start it with `python -m service` (or start everything with `python scripts/start.py`), then reload this page.")
    return content
