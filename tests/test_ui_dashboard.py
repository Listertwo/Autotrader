"""Dashboard (M3 step 8b): recent runs, the strategies and limits summary, and every screen registered."""
import asyncio
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # project root
import httpx

from tests._helpers import *
from service.app import create_app
from storage.run_store import RunStore
from ui.api import EngineClient
from ui.dashboard import LIMIT_SHORT, RUN_COLUMNS, limits_line, recent_run_rows, setup_lines
from ui.risk import LIMIT_FIELDS

CONFIG = {
    "portfolio": {"initial_cash": 100000.0},
    "risk": {"max_allocation": 0.2, "limits": {"max_positions": 10, "max_order_pct": 0.3, "max_price_move": 0.05,
                                               "daily_loss": None, "max_drawdown": 0.15, "max_errors": 3}},
    "strategies": [
        {"class": "RsiStrategy", "enabled": True, "params": {"period": 14}, "symbols": ["GOOG"], "max_capital": None},
        {"class": "SmaCrossoverStrategy", "enabled": False, "params": {"fast": 30, "slow": 50},
         "symbols": ["AAPL", "MSFT"], "max_capital": 0.33},
    ],
}


def test_recent_run_rows():
    runs = [{"id": i, "started_at": f"2026-12-{i:02d}T18:20:00", "strategies": ["A@1d"],
             "metrics": {"total_return": 0.01 * i, "benchmark_return": 0.2, "sharpe_ratio": 0.5,
                         "max_drawdown": -0.1, "trades": i}} for i in range(15, 0, -1)]
    rows = recent_run_rows(runs)
    assert len(rows) == 10 and rows[0]["id"] == 15 and rows[0]["when"] == "2026-12-15 18:20"
    assert {c["field"] for c in RUN_COLUMNS} == set(rows[0])
    assert recent_run_rows([{"id": 1, "started_at": None, "strategies": [], "metrics": {}}])[0]["total_return"] is None


def test_setup_lines():
    assert setup_lines(CONFIG) == [("RsiStrategy(period=14)", "GOOG · no budget", True),
                                   ("SmaCrossoverStrategy(fast=30, slow=50)", "AAPL, MSFT · 33% budget", False)]


def test_limits_line():
    summary, detail = limits_line(CONFIG)
    assert summary == "5 of 6 risk limits on"
    assert detail.startswith("at most 10 positions · orders up to 30% of equity")
    assert detail.endswith("off: no one-bar loss halt")
    assert set(LIMIT_SHORT) == {k for k, *_ in LIMIT_FIELDS}         # every limit has a short form


def test_dashboard_data_through_the_service():
    folder = tempfile.mkdtemp()
    path = os.path.join(folder, "autotrade.yaml")
    with open(path, "w") as f:
        f.write("strategies:\n  - class: SmaCrossoverStrategy\n    params: {fast: 10, slow: 30}\n    symbols: [AAA]\n")
    app = create_app(config_path=path, store=RunStore(os.path.join(folder, "t.db")),
                     load_data=lambda s, p, i: make_universe(s, bars=300), log_dir=folder)
    engine = EngineClient("http://service", transport=httpx.ASGITransport(app=app))

    async def flow():
        for _ in range(2):
            job = await engine.start_backtest()
            app.state.jobs.wait(job["id"])
        return await engine.get_config(), await engine.runs()

    config, runs = asyncio.run(flow())
    rows = recent_run_rows(runs)
    assert [r["id"] for r in rows] == [2, 1] and rows[0]["trades"] == runs[0]["metrics"]["trades"]
    assert limits_line(config)[0] == "6 of 6 risk limits on"
    assert setup_lines(config)[0][1] == "AAA · no budget"


def test_every_screen_is_a_real_page():
    from ui.app import PAGES
    from ui.layout import SCREENS
    assert {path for _, path, _ in SCREENS} == set(PAGES)                # nothing left as a placeholder


if __name__ == "__main__":
    sys.exit(1 if run_tests(globals(), "UI dashboard") else 0)
