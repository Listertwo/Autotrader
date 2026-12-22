"""
The Dashboard (M3 step 8b): the first screen. In backtest mode it shows the latest run, what's set up to
run, and recent runs; click a run to open it on the Backtest screen. From M4 it will also show the live
paper session (positions, today's P&L, the engine's state).
"""
from __future__ import annotations

from nicegui import ui

from ui.api import EngineClient, ServiceError
from ui.backtest import PCT, column, equity_chart, metric_tiles, percent, run_label, strategy_title
from ui.layout import frame
from ui.risk import LIMIT_FIELDS

RECENT = 10

RUN_COLUMNS = [
    column("id", "Run"),
    column("when", "When", align="left"),
    column("total_return", "Return", PCT),
    column("benchmark_return", "Buy & hold", PCT),
    column("sharpe_ratio", "Sharpe"),
    column("max_drawdown", "Max drawdown", PCT),
    column("trades", "Trades"),
    column("strategies", "Strategies", align="left"),
]
RUN_COLUMNS[4][":format"] = 'v => v == null ? "–" : v.toFixed(2)'


# ------------------------------------------------------------- logic (tested in test_ui_dashboard.py)
def recent_run_rows(runs: list[dict], limit: int = RECENT) -> list[dict]:
    """The newest `limit` runs, one row each, with the numbers the table sorts on."""
    rows = []
    for run in runs[:limit]:
        m = run.get("metrics") or {}
        rows.append({
            "id": run["id"],
            "when": (run.get("started_at") or "")[:16].replace("T", " "),
            "total_return": m.get("total_return"),
            "benchmark_return": m.get("benchmark_return"),
            "sharpe_ratio": m.get("sharpe_ratio"),
            "max_drawdown": m.get("max_drawdown"),
            "trades": m.get("trades"),
            "strategies": ", ".join(run.get("strategies") or []),
        })
    return rows


def setup_lines(config: dict) -> list[tuple[str, str, bool]]:
    """(strategy, 'symbols · budget', enabled) for each strategy in the settings, in cash-priority order."""
    lines = []
    for s in config["strategies"]:
        budget = s.get("max_capital")
        detail = ", ".join(s["symbols"]) + " · " + (f"{budget:.0%} budget" if budget is not None else "no budget")
        lines.append((strategy_title(s), detail, s.get("enabled", True)))
    return lines


LIMIT_SHORT = {  # how each limit reads in one line: on, then off
    "max_positions": (lambda v: f"at most {v:g} positions", "no position count limit"),
    "max_order_pct": (lambda v: f"orders up to {v:.0%} of equity", "no order size limit"),
    "max_price_move": (lambda v: f"buys within {v:.0%} of the last close", "no price-move check"),
    "daily_loss": (lambda v: f"one-bar halt after a {v:.0%} loss", "no one-bar loss halt"),
    "max_drawdown": (lambda v: f"halt after {v:.0%} below the peak", "no drawdown halt"),
    "max_errors": (lambda v: f"halt after {v:g} errors in a row", "no error halt"),
}


def limits_line(config: dict) -> tuple[str, str]:
    """('5 of 6 risk limits on', 'at most 10 positions · ... · off: no one-bar loss halt')."""
    limits = config["risk"]["limits"]
    on = [LIMIT_SHORT[k][0](limits[k]) for k, *_ in LIMIT_FIELDS if limits[k] is not None]
    off = [LIMIT_SHORT[k][1] for k, *_ in LIMIT_FIELDS if limits[k] is None]
    summary = f"{len(on)} of {len(LIMIT_FIELDS)} risk limits on"
    return summary, " · ".join(on) + (f" · off: {', '.join(off)}" if off else "")


# ------------------------------------------------------------- the page
async def dashboard_page(engine: EngineClient) -> None:
    with await frame(engine, "/"):
        ui.label("Dashboard").classes("text-2xl font-semibold")
        try:
            config = await engine.get_config()
            runs = await engine.runs()
        except ServiceError:
            return

        with ui.card().classes("w-full"):
            if not runs:
                ui.label("No backtests yet.").classes("text-lg font-medium")
                ui.label("Set up strategies, then run your first backtest.").classes("text-grey-7")
                ui.button("Go to Backtest", icon="query_stats", on_click=lambda: ui.navigate.to("/backtest"))
            else:
                latest = runs[0]
                with ui.row().classes("w-full items-center no-wrap"):
                    ui.label("Latest run · " + run_label(latest)).classes("text-lg font-medium truncate grow")
                    ui.button("Open in Backtest", icon="open_in_new",
                              on_click=lambda: ui.navigate.to(f"/backtest?run={latest['id']}")).props("flat no-wrap")
                with ui.grid(columns=6).classes("w-full gap-3"):
                    for label, value, note in metric_tiles(latest["metrics"]):
                        with ui.card().classes("p-3 gap-0").props("flat bordered"):
                            ui.label(label).classes("text-xs text-grey-7")
                            ui.label(value).classes("text-xl font-semibold")
                            ui.label(note).classes("text-xs text-grey-7")
                try:
                    curve = await engine.equity(latest["id"])
                    ui.echart(equity_chart(curve)).classes("w-full h-64")
                except ServiceError:
                    pass

        with ui.grid(columns=2).classes("w-full gap-4"):
            with ui.card().classes("w-full gap-1"):
                with ui.row().classes("w-full items-center"):
                    ui.label("Strategies").classes("text-lg font-medium")
                    ui.space()
                    ui.link("Edit", "/strategies").classes("text-sm")
                for title, detail, enabled in setup_lines(config):
                    with ui.column().classes("gap-0 py-1" + ("" if enabled else " opacity-50")):
                        ui.label(title).classes("font-mono text-sm")
                        ui.label(detail + ("" if enabled else " · switched off")).classes("text-xs text-grey-7")
            with ui.card().classes("w-full gap-1"):
                summary, detail = limits_line(config)
                with ui.row().classes("w-full items-center"):
                    ui.label("Risk").classes("text-lg font-medium")
                    ui.space()
                    ui.link("Edit", "/risk").classes("text-sm")
                ui.label(f"{summary}. Starting cash ${config['portfolio']['initial_cash']:,.0f}; "
                         f"largest position {percent(config['risk']['max_allocation'], signed=False)}.") \
                    .classes("text-sm")
                ui.label(detail).classes("text-sm text-grey-7")

        if runs:
            with ui.card().classes("w-full"):
                ui.label(f"Recent runs (newest {min(len(runs), RECENT)} of {len(runs)}). Click one to open it.") \
                    .classes("text-sm text-grey-7")
                table = ui.table(rows=recent_run_rows(runs), columns=RUN_COLUMNS, row_key="id") \
                    .classes("w-full").props("flat dense")
                table.on("rowClick", lambda e: ui.navigate.to(f"/backtest?run={e.args[1]['id']}"))