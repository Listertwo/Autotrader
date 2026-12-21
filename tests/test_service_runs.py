"""Engine service, part 2 (M3 step 4b): backtest jobs on a background thread, and stored runs read back."""
import os
import sys
import tempfile
import threading

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # project root
from fastapi.testclient import TestClient

from tests._helpers import *
from backtest.engine import BacktestEngine
from service.app import create_app
from storage.run_store import RunStore
from utils.config_loader import assignments_from, load_config

CONFIG = """\
portfolio:
  initial_cash: 10000
risk:
  limits:
    max_positions: 5
data:
  period: 2y
strategies:
  - class: SmaCrossoverStrategy
    params: {fast: 10, slow: 30}
    symbols: [AAA, BBB]
    max_capital: 0.5
  - class: RsiStrategy
    symbols: [CCC]
    max_capital: 0.3
"""


def offline(symbols, period, interval):
    return make_universe(symbols, bars=400)


def service(config=CONFIG, load_data=offline):
    folder = tempfile.mkdtemp()
    path = os.path.join(folder, "autotrade.yaml")
    with open(path, "w") as f:
        f.write(config)
    app = create_app(config_path=path, store=RunStore(os.path.join(folder, "test.db")), load_data=load_data)
    return TestClient(app), app, path


def run_backtest(c, app, body=None):
    r = c.post("/backtests", json=body) if body is not None else c.post("/backtests")
    assert r.status_code == 202, r.text
    return app.state.jobs.wait(r.json()["id"])


# ------------------------------------------------------------- jobs
def test_backtest_job_runs_and_saves():
    c, app, path = service()
    job = run_backtest(c, app)
    assert job["status"] == "finished" and job["run_id"] == 1 and job["error"] is None
    assert c.get(f"/backtests/{job['id']}").json() == job
    run = c.get("/runs/1").json()
    assert run["source"] == "ui" and run["config"]["portfolio"]["initial_cash"] == 10000


def test_service_run_matches_running_the_engine_directly():
    c, app, path = service()
    job = run_backtest(c, app)
    config = load_config(path)
    assignments = assignments_from(config)
    direct = BacktestEngine.from_config(config).run(assignments, offline(["AAA", "BBB", "CCC"], "2y", "1d"))
    assert c.get(f"/runs/{job['run_id']}").json()["metrics"] == direct.summary()


def test_start_answers_before_the_backtest_finishes():
    gate = threading.Event()
    def slow(symbols, period, interval):
        gate.wait(10)
        return offline(symbols, period, interval)
    c, app, _ = service(load_data=slow)
    r = c.post("/backtests")
    assert r.status_code == 202 and r.json()["status"] in ("queued", "running") and r.json()["run_id"] is None
    gate.set()
    assert app.state.jobs.wait(r.json()["id"])["status"] == "finished"


def test_only_one_backtest_at_a_time():
    gate = threading.Event()
    def slow(symbols, period, interval):
        gate.wait(10)
        return offline(symbols, period, interval)
    c, app, _ = service(load_data=slow)
    first = c.post("/backtests").json()
    second = c.post("/backtests")
    assert second.status_code == 409 and f"job {first['id']}" in second.json()["error"]
    gate.set()
    app.state.jobs.wait(first["id"])
    assert run_backtest(c, app)["status"] == "finished"            # free again once the first is done


def test_settings_sent_with_the_request_are_used_but_not_saved():
    c, app, path = service()
    with open(path) as f:
        before = f.read()
    body = c.get("/config").json()
    body["portfolio"]["initial_cash"] = 50_000
    job = run_backtest(c, app, body)
    assert c.get(f"/runs/{job['run_id']}").json()["initial_cash"] == 50_000
    with open(path) as f:
        assert f.read() == before


def test_bad_settings_refused_before_any_job_starts():
    c, app, _ = service()
    r = c.post("/backtests", json={"strategies": [{"class": "Nope", "symbols": ["AAA"]}]})
    assert r.status_code == 422 and "Nope" in r.json()["error"]
    assert app.state.jobs.jobs == {}


def test_failed_download_fails_the_job_not_the_service():
    def broken(symbols, period, interval):
        raise ConnectionError("yfinance unreachable")
    c, app, _ = service(load_data=broken)
    job = run_backtest(c, app)
    assert job["status"] == "failed" and "yfinance unreachable" in job["error"] and job["run_id"] is None
    assert c.get("/health").json() == {"status": "ok"}
    assert c.get("/runs").json() == []


def test_no_enabled_strategies_is_refused_up_front():
    c, app, _ = service(CONFIG.replace("symbols: [CCC]", "symbols: [CCC]\n    enabled: false")
                              .replace("params: {fast: 10, slow: 30}", "params: {fast: 10, slow: 30}\n    enabled: false"))
    r = c.post("/backtests")
    assert r.status_code == 422 and "no enabled strategies" in r.json()["error"]
    assert app.state.jobs.jobs == {}


def test_unknown_job():
    c, _, _ = service()
    r = c.get("/backtests/99")
    assert r.status_code == 404 and "99" in r.json()["error"]


# ------------------------------------------------------------- stored runs
def test_runs_listed_newest_first_with_metrics():
    c, app, _ = service()
    run_backtest(c, app)
    run_backtest(c, app)
    runs = c.get("/runs").json()
    assert [r["id"] for r in runs] == [2, 1] and runs[0]["metrics"]["trades"] >= 0


def test_equity_and_benchmark_line_up_for_a_chart():
    c, app, _ = service()
    job = run_backtest(c, app)
    e = c.get(f"/runs/{job['run_id']}/equity").json()
    assert len(e["dates"]) == len(e["equity"]) == len(e["benchmark"]) == 400
    assert e["equity"][-1] == c.get(f"/runs/{job['run_id']}").json()["final_equity"]
    assert e["benchmark"][0] is None                                # benchmark starts after warmup
    assert e["benchmark"][-1] is not None


def test_trades_orders_and_risk_events():
    c, app, _ = service()
    run_id = run_backtest(c, app)["run_id"]
    store = app.state.store
    trades = c.get(f"/runs/{run_id}/trades").json()
    assert len(trades) == len(store.load_trades(run_id)) > 0
    assert trades[0]["entry_date"].startswith("20") and {"strategy", "symbol", "profit"} <= set(trades[0])
    assert len(c.get(f"/runs/{run_id}/orders").json()) == len(store.load_orders(run_id))
    assert c.get(f"/runs/{run_id}/risk-events").status_code == 200


def test_responses_are_strict_json():
    c, app, _ = service()
    run_id = run_backtest(c, app)["run_id"]
    for url in ["/runs", f"/runs/{run_id}", f"/runs/{run_id}/equity", f"/runs/{run_id}/trades"]:
        text = c.get(url).text
        assert "NaN" not in text and "Infinity" not in text, url


def test_delete_run():
    c, app, _ = service()
    run_id = run_backtest(c, app)["run_id"]
    assert c.delete(f"/runs/{run_id}").status_code == 204
    assert c.get(f"/runs/{run_id}").status_code == 404
    assert c.delete(f"/runs/{run_id}").status_code == 404


def test_unknown_run_is_404_everywhere():
    c, _, _ = service()
    for url in ["/runs/7", "/runs/7/equity", "/runs/7/trades", "/runs/7/orders", "/runs/7/risk-events"]:
        r = c.get(url)
        assert r.status_code == 404 and "7" in r.json()["error"], url


if __name__ == "__main__":
    sys.exit(1 if run_tests(globals(), "service runs") else 0)
