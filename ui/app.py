"""
The UI's pages. register_pages() adds one page per screen; each screen is filled in by a later M3 step.
"""
from __future__ import annotations

from nicegui import ui

from ui.api import EngineClient
from ui.layout import SCREENS, frame

COMING = {  # screen -> the M3 step that builds it
    "/": "step 8", "/strategies": "step 7", "/risk": "step 7",
    "/backtest": "step 6", "/settings": "step 8", "/logs": "step 8",
}


def placeholder_page(engine: EngineClient, name: str, path: str):
    async def page() -> None:
        with await frame(engine, path):
            ui.label(name).classes("text-2xl font-semibold")
            ui.label(f"This screen is built in M3 {COMING[path]}.").classes("text-grey-7")
    return page


def register_pages(engine: EngineClient) -> None:
    for name, path, _ in SCREENS:
        ui.page(path, title=f"{name} · AutoTrade")(placeholder_page(engine, name, path))
