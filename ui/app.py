"""
The UI's pages. register_pages() adds one page per screen; each screen is filled in by a later M3 step.
"""
from __future__ import annotations

from nicegui import ui

from ui.api import EngineClient
from ui.backtest import backtest_page
from ui.dashboard import dashboard_page
from ui.layout import SCREENS
from ui.logs import logs_page
from ui.risk import risk_page
from ui.settings import settings_page
from ui.strategies import strategies_page

def built_page(engine: EngineClient, build):
    async def page() -> None:
        await build(engine)
    return page

PAGES = {  # menu address -> the function that draws that screen
    "/": dashboard_page,
    "/backtest": backtest_page,
    "/strategies": strategies_page,
    "/risk": risk_page,
    "/settings": settings_page,
    "/logs": logs_page,
}

def register_pages(engine: EngineClient) -> None:
    for name, path, _ in SCREENS:
        ui.page(path, title=f"{name} · AutoTrade")(built_page(engine, PAGES[path]))
