"""
The Strategies screen (M3 step 7a): which strategies run, on which symbols, with what params and budget.
Unlike the Backtest screen, this one SAVES: Save writes autotrade.yaml through the service, which checks
everything exactly as if you'd typed it into the file.

List order is cash priority, as in the file: earlier strategies get first claim on cash.
"""
from __future__ import annotations

import copy

from nicegui import ui

from ui.api import EngineClient, ServiceError
from ui.backtest import parse_symbols
from ui.layout import frame


# ------------------------------------------------------------- logic (tested in test_ui_strategies.py)
def editor_from_config(config: dict, catalog: dict) -> list[dict]:
    """One editable entry per strategy. Params show every setting the class has, defaults filled in;
    the budget is shown as a percent of equity (max_capital 0.33 -> 33)."""
    entries = []
    for s in config["strategies"]:
        defaults = catalog[s["class"]]["default_params"] if s["class"] in catalog else {}
        budget = s.get("max_capital")
        entries.append({
            "class": s["class"],
            "enabled": s.get("enabled", True),
            "params": {**defaults, **(s.get("params") or {})},
            "symbols": ", ".join(s["symbols"]),
            "budget": None if budget is None else round(budget * 100, 4),
            "interval": s.get("interval"),
            "written": list(s.get("params") or {}),   # params the file spells out: always kept on save
        })
    return entries


def new_entry(name: str, catalog: dict) -> dict:
    """A new strategy is written with all its params, so the file shows what it runs with."""
    params = dict(catalog[name]["default_params"])
    return {"class": name, "enabled": True, "params": params, "symbols": "", "budget": None,
            "interval": None, "written": list(params)}


def change_class(entry: dict, name: str, catalog: dict) -> None:
    """A different strategy has different settings: start from its defaults, all written out."""
    entry["class"] = name
    entry["params"] = dict(catalog[name]["default_params"])
    entry["written"] = list(entry["params"])


def move(entries: list[dict], index: int, step: int) -> None:
    """Move one entry up (step -1) or down (step +1); does nothing at either end."""
    target = index + step
    if 0 <= target < len(entries):
        entries[index], entries[target] = entries[target], entries[index]


def strategies_for_save(entries: list[dict], catalog: dict) -> list[dict]:
    """
    The entries in autotrade.yaml's shape. Params are whole numbers; a param is written if the file
    already had it or it differs from the default, so the file stays as you wrote it. A blank budget
    means no budget.
    """
    saved = []
    for e in entries:
        defaults = catalog.get(e["class"], {}).get("default_params", {})
        params = {}
        for name, value in e["params"].items():
            value = int(value) if value is not None and float(value).is_integer() else value
            if name in e.get("written", []) or defaults.get(name) != value:
                params[name] = value
        budget = e["budget"]
        saved.append({
            "class": e["class"],
            "enabled": bool(e["enabled"]),
            "params": params,
            "symbols": parse_symbols(e["symbols"] or ""),
            "max_capital": None if budget in (None, "") else float(budget) / 100,
            "interval": e["interval"],
        })
    return saved


def config_with_strategies(config: dict, entries: list[dict], catalog: dict) -> dict:
    """The full settings to save: everything as it was, with the edited strategy list."""
    updated = copy.deepcopy(config)
    updated["strategies"] = strategies_for_save(entries, catalog)
    return updated


def budget_summary(entries: list[dict]) -> tuple[str, bool]:
    """('Budgets: 66% of equity set aside, 34% unassigned', ok). Only enabled strategies count, as in the engine."""
    try:
        total = sum(float(e["budget"]) for e in entries if e["enabled"] and e["budget"] not in (None, ""))
    except (TypeError, ValueError):
        return "Budgets: finish typing a number.", False
    if total > 100 + 1e-9:
        return f"Budgets add up to {total:g}% of equity; they can be 100% at most.", False
    unbudgeted = [e for e in entries if e["enabled"] and e["budget"] in (None, "")]
    rest = f"{100 - total:g}% unassigned" + (" (shared by strategies without a budget)" if unbudgeted else "")
    return f"Budgets: {total:g}% of equity set aside, {rest}.", True


def has_changes(config: dict, entries: list[dict], catalog: dict) -> bool:
    try:
        return strategies_for_save(entries, catalog) != config["strategies"]
    except (TypeError, ValueError):                 # a half-typed number counts as a change
        return True


# ------------------------------------------------------------- the page
async def strategies_page(engine: EngineClient) -> None:
    with await frame(engine, "/strategies"):
        ui.label("Strategies").classes("text-2xl font-semibold")
        try:
            config = await engine.get_config()
            catalog = {s["name"]: s for s in await engine.strategies()}
        except ServiceError:
            return
        state = {"config": config, "entries": editor_from_config(config, catalog)}
        ui.label("Each strategy trades its own symbols. Order is cash priority: if cash runs short, "
                 "strategies higher up buy first. Changes take effect when you save.").classes("text-sm text-grey-7")

        @ui.refreshable
        def editor() -> None:
            entries = state["entries"]
            for i, entry in enumerate(entries):
                with ui.card().classes("w-full"):
                    with ui.row().classes("w-full items-center gap-3"):
                        ui.switch().bind_value(entry, "enabled").tooltip("On: this strategy runs")
                        ui.select(sorted(catalog), value=entry["class"], label="Strategy",
                                  on_change=lambda e, entry=entry: (change_class(entry, e.value, catalog), editor.refresh())) \
                            .classes("w-80")
                        ui.input("Symbols", placeholder="GOOG, MSFT").bind_value(entry, "symbols").classes("grow")
                        ui.number("Budget (% of equity)", min=0, max=100, step=1, format="%g") \
                            .bind_value(entry, "budget").classes("w-44").tooltip("Blank: no budget of its own")
                        ui.button(icon="arrow_upward", on_click=lambda i=i: (move(entries, i, -1), editor.refresh())) \
                            .props("flat dense round").set_enabled(i > 0)
                        ui.button(icon="arrow_downward", on_click=lambda i=i: (move(entries, i, 1), editor.refresh())) \
                            .props("flat dense round").set_enabled(i < len(entries) - 1)
                        ui.button(icon="delete", on_click=lambda i=i: (entries.pop(i), editor.refresh())) \
                            .props("flat dense round color=grey-7").tooltip("Remove")
                    ui.label(catalog.get(entry["class"], {}).get("description", "")).classes("text-xs text-grey-7")
                    with ui.row().classes("gap-3"):
                        for name in entry["params"]:
                            ui.number(name, step=1, format="%.0f").bind_value(entry["params"], name).classes("w-32")

        editor()
        budget = ui.label().classes("text-sm")

        with ui.row().classes("items-center gap-3"):
            add_choice = ui.select(sorted(catalog), value="SmaCrossoverStrategy", label="Add a strategy").classes("w-80")
            ui.button("Add", icon="add",
                      on_click=lambda: (state["entries"].append(new_entry(add_choice.value, catalog)), editor.refresh())) \
                .props("outline")
        ui.separator()
        with ui.row().classes("items-center gap-3"):
            save_button = ui.button("Save to autotrade.yaml", icon="save")
            ui.button("Discard changes", icon="undo", on_click=lambda: ui.navigate.reload()).props("flat")
            unsaved = ui.label().classes("text-sm text-orange-9")

        async def save() -> None:
            try:
                saved = await engine.save_config(config_with_strategies(state["config"], state["entries"], catalog))
            except ServiceError as e:
                ui.notify(str(e), type="negative", multi_line=True, timeout=10000, close_button=True)
                return
            except (TypeError, ValueError) as e:
                ui.notify(f"Check the numbers: {e}", type="negative")
                return
            state["config"] = saved
            state["entries"] = editor_from_config(saved, catalog)
            editor.refresh()
            ui.notify("Saved to autotrade.yaml", type="positive")

        def update_notes() -> None:
            """Runs twice a second, so the budget total and the unsaved note follow your typing."""
            text, ok = budget_summary(state["entries"])
            budget.set_text(text)
            budget.classes(replace="text-sm " + ("text-grey-8" if ok else "text-negative font-medium"))
            unsaved.set_text("Unsaved changes" if has_changes(state["config"], state["entries"], catalog) else "")

        save_button.on_click(save)
        update_notes()
        ui.timer(0.5, update_notes)
