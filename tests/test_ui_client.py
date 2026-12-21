"""UI shell (M3 step 5): the client the UI talks to the service through, and the launcher's helpers."""
import asyncio
import os
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # project root
import httpx

from tests._helpers import *
from service.app import create_app
from storage.run_store import RunStore
from ui.api import EngineClient, ServiceError, ServiceUnavailable

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

CONFIG = """\
portfolio:
  initial_cash: 10000
strategies:
  - class: SmaCrossoverStrategy
    params: {fast: 10, slow: 30}
    symbols: [AAA, BBB]
    max_capital: 0.5
"""


def engine(config=CONFIG):
    """An EngineClient wired straight to a service app (no server, no network), plus the app itself."""
    folder = tempfile.mkdtemp()
    path = os.path.join(folder, "autotrade.yaml")
    with open(path, "w") as f:
        f.write(config)
    app = create_app(config_path=path, store=RunStore(os.path.join(folder, "t.db")),
                     load_data=lambda symbols, period, interval: make_universe(symbols, bars=300), log_dir=folder)
    return EngineClient("http://service", transport=httpx.ASGITransport(app=app)), app, path


def run(coroutine):
    return asyncio.run(coroutine)


# ------------------------------------------------------------- talking to the service
def test_is_up():
    client, _, _ = engine()
    assert run(client.is_up()) is True


def test_config_round_trip():
    client, _, path = engine()
    config = run(client.get_config())
    config["portfolio"]["initial_cash"] = 20_000
    assert run(client.save_config(config))["portfolio"]["initial_cash"] == 20_000
    assert run(client.get_config())["portfolio"]["initial_cash"] == 20_000


def test_refusals_carry_the_service_message_and_status():
    client, _, _ = engine()
    try:
        run(client.save_config({"strategies": []}))
        raise AssertionError("expected ServiceError")
    except ServiceError as e:
        assert e.status == 422 and "strategies" in str(e) and not isinstance(e, ServiceUnavailable)
    try:
        run(client.run(42))
        raise AssertionError("expected ServiceError")
    except ServiceError as e:
        assert e.status == 404 and "42" in str(e)


def test_strategies_listed():
    client, _, _ = engine()
    names = [s["name"] for s in run(client.strategies())]
    assert "SmaCrossoverStrategy" in names and len(names) == 12


def test_backtest_to_stored_run():
    client, app, _ = engine()
    job = run(client.start_backtest())
    app.state.jobs.wait(job["id"])
    job = run(client.backtest(job["id"]))
    assert job["status"] == "finished"
    run_id = job["run_id"]
    assert [r["id"] for r in run(client.runs())] == [run_id]
    assert run(client.run(run_id))["source"] == "ui"
    curve = run(client.equity(run_id))
    assert len(curve["dates"]) == len(curve["equity"]) == 300
    assert isinstance(run(client.trades(run_id)), list) and isinstance(run(client.orders(run_id)), list)
    assert isinstance(run(client.risk_events(run_id)), list)
    assert run(client.delete_run(run_id)) is None and run(client.runs()) == []


def test_backtest_of_unsaved_settings():
    client, app, path = engine()
    config = run(client.get_config())
    config["portfolio"]["initial_cash"] = 50_000
    job = run(client.start_backtest(config))
    run_id = app.state.jobs.wait(job["id"])["run_id"]
    assert run(client.run(run_id))["initial_cash"] == 50_000
    with open(path) as f:
        assert "50000" not in f.read()


def test_logs():
    client, app, _ = engine()
    with open(app.state.log_dir / "error.log", "w") as f:
        f.write("first\nsecond\n")
    assert run(client.log("error", lines=1)) == ["second"]


def test_service_not_running():
    client = EngineClient("http://127.0.0.1:1", timeout=1.0)        # nothing listens on port 1
    assert run(client.is_up()) is False
    try:
        run(client.get_config())
        raise AssertionError("expected ServiceUnavailable")
    except ServiceUnavailable as e:
        assert "python -m service" in str(e) and e.status == 0


# ------------------------------------------------------------- the launcher
def launcher():
    sys.path.insert(0, os.path.join(ROOT, "scripts"))
    import start
    return start


def test_launcher_sees_a_service_that_isnt_running():
    assert launcher().is_up("http://127.0.0.1:1/health") is False


def test_launcher_notices_a_process_that_crashed():
    crashed = subprocess.Popen([sys.executable, "-c", "raise SystemExit(3)"])
    crashed.wait()
    assert launcher().wait_until_up("http://127.0.0.1:1/health", crashed, seconds=5) is False


def test_launcher_stops_what_it_started():
    sleeper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    launcher().stop(sleeper)
    assert sleeper.poll() is not None


def test_stop_signal_works_like_ctrl_c():
    try:
        launcher().stop_signal(15, None)
        raise AssertionError("expected KeyboardInterrupt")
    except KeyboardInterrupt:
        pass


# ------------------------------------------------------------- the pages exist
def test_every_menu_screen_has_a_page():
    from ui.app import register_pages
    from ui.layout import SCREENS
    register_pages(EngineClient())
    from nicegui import app as nicegui_app
    paths = {route.path for route in nicegui_app.routes}
    assert all(path in paths for _, path, _ in SCREENS)


if __name__ == "__main__":
    sys.exit(1 if run_tests(globals(), "UI client") else 0)
