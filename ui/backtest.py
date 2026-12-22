"""
The Backtest screen (M3 step 6): choose settings, run, watch progress, read the results.

The settings start as autotrade.yaml's and can be changed for this run only; nothing here saves
the file (that's the Strategies and Settings screens). The plain functions at the top hold the
logic and are tested on their own; backtest_page() only draws.
"""
from __future__ import annotations

import copy
import re

from nicegui import ui

from ui.api import EngineClient, ServiceError
from ui.layout import frame

PERIODS = ["6mo", "1y", "2y", "5y", "10y", "max"]
INTERVALS = {"1d": "Daily", "1wk": "Weekly", "1h": "Hourly (last 2 years at most)"}

PORTFOLIO_COLOR = "#257de0"   # categorical slot 1
BENCHMARK_COLOR = "#8a8a8a"   # neutral: the benchmark is a reference, not a second series to compare colours with
GRID_COLOR = "#e5e5e5"
TEXT_COLOR = "#6b6b6b"


# ------------------------------------------------------------- logic (tested in test_ui_backtest.py)
def parse_symbols(text: str) -> list[str]:
    """'aapl, msft  nvda' -> ['AAPL', 'MSFT', 'NVDA']: commas or spaces, upper case, no repeats."""
    return list(dict.fromkeys(s.upper() for s in re.split(r"[,\s]+", text.strip()) if s))


def strategy_title(entry: dict) -> str:
    params = ", ".join(f"{k}={v}" for k, v in (entry.get("params") or {}).items())
    return f"{entry['class']}({params})" if params else entry["class"]


def form_from_config(config: dict) -> dict:
    """What the form shows and edits: the run-level settings plus, per strategy, on/off and its symbols."""
    return {
        "period": config["data"]["period"],
        "interval": config["data"]["interval"],
        "initial_cash": config["portfolio"]["initial_cash"],
        "strategies": [{"title": strategy_title(s), "enabled": s.get("enabled", True),
                        "symbols": ", ".join(s["symbols"])} for s in config["strategies"]],
    }


def config_for_run(config: dict, form: dict) -> dict:
    """The saved settings with the form's changes applied; what POST /backtests receives. `config` is untouched."""
    run = copy.deepcopy(config)
    run["data"]["period"] = form["period"]
    run["data"]["interval"] = form["interval"]
    run["portfolio"]["initial_cash"] = float(form["initial_cash"])
    for entry, edited in zip(run["strategies"], form["strategies"]):
        entry["enabled"] = bool(edited["enabled"])
        entry["symbols"] = parse_symbols(edited["symbols"])
        if entry.get("interval") is not None:      # a per-strategy interval must match the run's
            entry["interval"] = form["interval"]
    return run


def percent(value: float | None, signed: bool = True) -> str:
    if value is None:
        return "–"
    if abs(value) < 0.0005:                         # rounds to 0.0%: don't show "-0.0%"
        value = 0.0
    return f"{value:+.1%}" if signed else f"{value:.1%}"


def number(value: float | None, digits: int = 2) -> str:
    return "–" if value is None else f"{value:.{digits}f}"


def metric_tiles(metrics: dict) -> list[tuple[str, str, str]]:
    """(label, value, note) for the headline row. Notes put each number in context."""
    bench = metrics.get("benchmark_return")
    beat = "" if bench is None else ("ahead of" if metrics["total_return"] >= bench else "behind") + f" buy & hold ({percent(bench)})"
    return [
        ("Total return", percent(metrics["total_return"]), beat),
        ("CAGR", percent(metrics["cagr"]), "per year"),
        ("Sharpe ratio", number(metrics["sharpe_ratio"]), metrics.get("sharpe_rating") or ""),
        ("Max drawdown", percent(metrics["max_drawdown"]), f"buy & hold {percent(metrics.get('benchmark_max_drawdown'))}"),
        ("Trades", str(metrics["trades"]), f"{percent(metrics['win_rate'], signed=False)} won" if metrics["trades"] else "none closed"),
        ("Time in market", percent(metrics["exposure"], signed=False), f"{metrics['risk_events']} risk events"),
    ]


def equity_chart(curve: dict) -> dict:
    """ECharts options: the portfolio against buy & hold, one $ axis, crosshair tooltip, zoom."""
    dates = [d[:10] for d in curve["dates"]]
    line = lambda name, data, color, dashed: {
        "name": name, "type": "line", "data": data, "showSymbol": False, "connectNulls": False,
        "lineStyle": {"width": 2, "color": color, "type": "dashed" if dashed else "solid"},
        "itemStyle": {"color": color}, "emphasis": {"focus": "series"},
    }
    return {
        "animation": False,
        "grid": {"left": 70, "right": 24, "top": 36, "bottom": 64},
        "legend": {"top": 0, "left": 0, "textStyle": {"color": TEXT_COLOR}, "itemWidth": 18},
        "tooltip": {"trigger": "axis", "axisPointer": {"type": "line"}},
        "xAxis": {"type": "category", "data": dates, "boundaryGap": False,
                  "axisLine": {"lineStyle": {"color": GRID_COLOR}}, "axisLabel": {"color": TEXT_COLOR}},
        "yAxis": {"type": "value", "scale": True, "splitLine": {"lineStyle": {"color": GRID_COLOR}},
                  "axisLabel": {"color": TEXT_COLOR}},
        "dataZoom": [{"type": "inside"}, {"type": "slider", "height": 20, "bottom": 12}],
        "series": [line("Portfolio", curve["equity"], PORTFOLIO_COLOR, False),
                   line("Buy & hold", curve["benchmark"], BENCHMARK_COLOR, True)],
    }

STRATEGY_COLORS = ["#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]   # categorical slots 2-8
SYMBOL_DASHES = ["dotted", "dashed", [8, 3, 2, 3], [2, 6]]                 # dot, dash, dash-dot, sparse dot
MONEY_JS = 'v => v == null ? "–" : (v < 0 ? "-$" : "$") + Math.abs(v).toLocaleString("en-US", {maximumFractionDigits: 0})'


def short_label(label: str) -> str:
    """'SmaCrossoverStrategy(30,50)@1d' -> 'SmaCrossover(30,50)': shorter legend entries; other intervals stay visible."""
    return label.replace("Strategy", "").removesuffix("@1d")


def pnl_chart(pnl: dict) -> dict:
    """
    ECharts options: profit and loss in dollars, one axis. The portfolio (solid blue) as the reference, then a line
    per strategy in its own colour, and per symbol in its strategy's colour, thinner, each with its own dash. Buy & hold stays
    on the equity chart: its gains would squash these lines flat. Symbols start hidden: click a legend name to show it.
    """
    dates = [d[:10] for d in pnl["dates"]]
    series, hidden = [], {}

    def line(name, data, color, width=2, style="solid", z=2):
        return {"name": name, "type": "line", "data": data, "showSymbol": False, "connectNulls": False, "z": z,
                "lineStyle": {"width": width, "color": color, "type": style}, "itemStyle": {"color": color},
                "emphasis": {"focus": "series"}}

    portfolio = line("Portfolio", pnl["portfolio"], PORTFOLIO_COLOR, width=2.5, z=4)
    portfolio["markLine"] = {"silent": True, "symbol": "none", "label": {"show": False},
                             "lineStyle": {"color": GRID_COLOR, "type": "solid", "width": 1}, "data": [{"yAxis": 0}]}
    series.append(portfolio)
    for i, (label, entry) in enumerate(pnl["strategies"].items()):
        color = STRATEGY_COLORS[i % len(STRATEGY_COLORS)]
        name = short_label(label)
        series.append(line(name, entry["total"], color))
        for j, (symbol, values) in enumerate(entry["symbols"].items()):
            symbol_name = f"{name} · {symbol}"
            dash = SYMBOL_DASHES[j % len(SYMBOL_DASHES)]          # tells apart symbols that share a strategy's colour
            series.append(line(symbol_name, values, color, width=1.25, style=dash, z=1))
            hidden[symbol_name] = False

    return {
        "animation": False,
        "grid": {"left": 80, "right": 24, "top": 72, "bottom": 64},
        "legend": {"top": 0, "left": 0, "right": 0, "textStyle": {"color": TEXT_COLOR},   # wraps onto more rows
                   "itemWidth": 18, "selected": hidden},
        "tooltip": {"trigger": "axis", "axisPointer": {"type": "line"}, ":valueFormatter": MONEY_JS},
        "xAxis": {"type": "category", "data": dates, "boundaryGap": False,
                  "axisLine": {"lineStyle": {"color": GRID_COLOR}}, "axisLabel": {"color": TEXT_COLOR}},
        "yAxis": {"type": "value", "splitLine": {"lineStyle": {"color": GRID_COLOR}},
                  "axisLabel": {"color": TEXT_COLOR, ":formatter": MONEY_JS}},
        "dataZoom": [{"type": "inside"}, {"type": "slider", "height": 20, "bottom": 12}],
        "series": series,
    }

# Table formats run in the browser (JavaScript), so sorting uses the raw numbers underneath.
PCT = 'v => v == null ? "–" : (Math.abs(v) < 0.0005 ? "+0.0" : (v >= 0 ? "+" : "") + (v * 100).toFixed(1)) + "%"'
PCT_PLAIN = 'v => v == null ? "–" : (v * 100).toFixed(1) + "%"'
USD = 'v => v == null ? "–" : (v < 0 ? "-$" : "$") + Math.abs(v).toLocaleString("en-US", {maximumFractionDigits: 0})'
PRICE = 'v => v == null ? "–" : "$" + v.toFixed(2)'
SHARES = 'v => v == null ? "–" : v.toLocaleString("en-US", {maximumFractionDigits: 2})'


def column(name: str, label: str, fmt: str | None = None, align: str = "right") -> dict:
    col = {"name": name, "label": label, "field": name, "sortable": True, "align": align}
    if fmt:
        col[":format"] = fmt                       # the leading ":" tells NiceGUI the value is JavaScript
    return col


STRATEGY_COLUMNS = [
    column("strategy", "Strategy", align="left"),
    column("trades", "Trades"),
    column("win_rate", "Won", PCT_PLAIN),
    column("net_profit", "Net profit", USD),
    column("budget_return", "Return on budget", PCT),
    column("max_drawdown", "Worst P&L drop", USD),
    column("benchmark_return", "Buy & hold, same symbols", PCT),
]

TRADE_COLUMNS = [
    column("strategy", "Strategy", align="left"),
    column("symbol", "Symbol", align="left"),
    column("entry_date", "Bought", align="left"),
    column("exit_date", "Sold", align="left"),
    column("entry_price", "Buy price", PRICE),
    column("exit_price", "Sell price", PRICE),
    column("shares", "Shares", SHARES),
    column("profit", "Profit", USD),
    column("return_pct", "Return", PCT),
    column("holding_period", "Days held"),
]


def run_label(run: dict) -> str:
    """One line per stored run for the picker: number, when, return, strategies."""
    when = (run.get("started_at") or "")[:16].replace("T", " ")
    total = (run.get("metrics") or {}).get("total_return")
    names = ", ".join(run.get("strategies") or []) or "no strategies"
    return f"Run {run['id']} · {when} · {percent(total)} · {names}"


def strategy_rows(metrics: dict) -> list[dict]:
    return [
        {"strategy": label, "trades": s["trades"], "win_rate": s["win_rate"], "net_profit": s["net_profit"],
         "budget_return": s["budget_return"], "max_drawdown": s["max_drawdown_dollars"],
         "benchmark_return": s["benchmark_return"]}
        for label, s in (metrics.get("by_strategy") or {}).items()
    ]


def trade_rows(trades: list[dict]) -> list[dict]:
    """Newest first, dates without the time, return as a fraction like every other % on screen."""
    rows = [
        {"id": i, "strategy": t["strategy"], "symbol": t["symbol"], "entry_date": t["entry_date"][:10],
         "exit_date": t["exit_date"][:10], "entry_price": t["entry_price"], "exit_price": t["exit_price"],
         "shares": t["shares"], "profit": t["profit"], "return_pct": t["return_pct"] / 100,
         "holding_period": t["holding_period"]}
        for i, t in enumerate(trades)
    ]
    return sorted(rows, key=lambda r: r["exit_date"], reverse=True)

# ------------------------------------------------------------- the page
async def backtest_page(engine: EngineClient) -> None:
    with await frame(engine, "/backtest"):
        ui.label("Backtest").classes("text-2xl font-semibold")
        try:
            config = await engine.get_config()
        except ServiceError:
            return                                  # the frame already shows why
        form = form_from_config(config)

        with ui.card().classes("w-full"):
            ui.label("Settings for this run").classes("text-lg font-medium")
            ui.label("Start from autotrade.yaml; changes here apply to this run only and aren't saved.") \
                .classes("text-sm text-grey-7")
            with ui.row().classes("items-end gap-4"):
                ui.select(PERIODS, label="Period").bind_value(form, "period").classes("w-28")
                ui.select(INTERVALS, label="Bars").bind_value(form, "interval").classes("w-64")
                ui.number("Starting cash ($)", min=1, step=1000, format="%.0f") \
                    .bind_value(form, "initial_cash").classes("w-44")
            ui.separator()
            for entry in form["strategies"]:
                with ui.row().classes("items-center gap-4 w-full"):
                    ui.checkbox().bind_value(entry, "enabled")
                    ui.label(entry["title"]).classes("w-96 truncate font-mono text-sm")
                    ui.input("Symbols", placeholder="GOOG, MSFT").bind_value(entry, "symbols").classes("grow")
            with ui.row().classes("items-center gap-3"):
                run_button = ui.button("Run backtest", icon="play_arrow")
                spinner = ui.spinner(size="md").classes("hidden")
                progress = ui.label().classes("text-sm text-grey-8")

        with ui.row().classes("w-full items-center gap-3"):
            picker = ui.select({}, label="Past runs").classes("grow")
            delete_button = ui.button("Delete run", icon="delete", color="grey-7").props("flat")
        results = ui.column().classes("w-full gap-4")

        async def refresh_picker(select: int | None = None) -> None:
            """Reload the list of stored runs and open `select` (default: the newest)."""
            runs = await engine.runs()
            picker.set_options({r["id"]: run_label(r) for r in runs})
            delete_button.set_visibility(bool(runs))
            if not runs:
                picker.set_value(None)
                results.clear()
                with results:
                    ui.label("No runs yet: choose settings above and click Run backtest.").classes("text-grey-7")
                return
            ids = [r["id"] for r in runs]
            picker.set_value(select if select in ids else runs[0]["id"])   # triggers show_run

        async def delete_selected() -> None:
            run_id = picker.value
            if run_id is None:
                return
            with ui.dialog() as dialog, ui.card():
                ui.label(f"Delete run {run_id}? Its trades, orders and equity curve go too; this can't be undone.")
                with ui.row().classes("w-full justify-end"):
                    ui.button("Cancel", on_click=lambda: dialog.submit(False)).props("flat")
                    ui.button("Delete", color="negative", on_click=lambda: dialog.submit(True))
            if await dialog:
                await engine.delete_run(run_id)
                ui.notify(f"Run {run_id} deleted")
                await refresh_picker()

        delete_button.on_click(delete_selected)

        async def show_run(run_id: int) -> None:
            run = await engine.run(run_id)
            curve = await engine.equity(run_id)
            pnl = await engine.pnl(run_id)
            trades = await engine.trades(run_id)
            results.clear()
            with results:
                ui.label(f"Run {run_id} · {run['first_bar'][:10]} to {run['last_bar'][:10]} · "
                         f"${run['initial_cash']:,.0f} → ${run['final_equity']:,.0f}").classes("text-lg font-medium")
                with ui.grid(columns=6).classes("w-full gap-3"):
                    for label, value, note in metric_tiles(run["metrics"]):
                        with ui.card().classes("p-3 gap-0"):
                            ui.label(label).classes("text-xs text-grey-7")
                            ui.label(value).classes("text-xl font-semibold")
                            ui.label(note).classes("text-xs text-grey-7")
                with ui.card().classes("w-full"):
                    ui.label("Equity ($)").classes("text-sm text-grey-7")
                    ui.echart(equity_chart(curve)).classes("w-full h-80")
                with ui.card().classes("w-full"):
                    with ui.row().classes("w-full items-baseline gap-2"):
                        ui.label("Profit by strategy and symbol ($)").classes("text-sm text-grey-7")
                        ui.label("Click a name in the legend to show or hide its line; symbols start hidden."
                                 if pnl["strategies"] else
                                 "This run was saved before strategy lines existed; run it again to see them.") \
                            .classes("text-xs text-grey-6")
                    ui.echart(pnl_chart(pnl)).classes("w-full h-96")
                with ui.card().classes("w-full"):
                    ui.label("By strategy").classes("text-sm text-grey-7")
                    ui.table(rows=strategy_rows(run["metrics"]), columns=STRATEGY_COLUMNS,
                             row_key="strategy").classes("w-full").props("flat dense")
                with ui.card().classes("w-full"):
                    ui.label(f"Trades ({len(trades)})").classes("text-sm text-grey-7")
                    ui.table(rows=trade_rows(trades), columns=TRADE_COLUMNS, row_key="id",
                             pagination=15).classes("w-full").props("flat dense")

        async def on_pick(event) -> None:
            if event.value is not None:
                await show_run(event.value)

        picker.on_value_change(on_pick)

        async def run_backtest() -> None:
            try:
                payload = config_for_run(config, form)
                job = await engine.start_backtest(payload)
            except (ServiceError, ValueError) as e:
                ui.notify(str(e), type="negative", multi_line=True)
                return
            run_button.disable()
            spinner.classes(remove="hidden")
            progress.set_text(job["step"])

            async def poll() -> None:
                try:
                    current = await engine.backtest(job["id"])
                except ServiceError as e:
                    current = {"status": "failed", "error": str(e)}
                if current["status"] in ("queued", "running"):
                    progress.set_text(current["step"].capitalize() + "…")
                    return
                timer.cancel()
                run_button.enable()
                spinner.classes(add="hidden")
                if current["status"] == "finished":
                    progress.set_text(f"Finished: saved as run {current['run_id']}.")
                    await refresh_picker(select=current["run_id"])
                else:
                    progress.set_text("")
                    ui.notify(f"Backtest failed: {current['error']}", type="negative", multi_line=True, timeout=0,
                              close_button=True)

            timer = ui.timer(1.0, poll)

        run_button.on_click(run_backtest)
        wanted = ui.context.client.request.query_params.get("run")   # /backtest?run=5 opens run 5
        await refresh_picker(select=int(wanted) if wanted and wanted.isdigit() else None)
