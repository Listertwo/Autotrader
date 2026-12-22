"""Engine service, part 1 (M3 step 4a): health, reading and saving the config, the strategy list."""
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # project root
from fastapi.testclient import TestClient

from tests._helpers import *
from service.app import create_app
from storage.run_store import RunStore
from strategies.registry import STRATEGIES
from utils.config_loader import load_config

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def client():
    """A service whose autotrade.yaml is a temporary copy of the real one, so tests never change yours."""
    path = os.path.join(tempfile.mkdtemp(), "autotrade.yaml")
    shutil.copy(os.path.join(ROOT, "autotrade.yaml"), path)
    store = RunStore(os.path.join(os.path.dirname(path), "test.db"))
    return TestClient(create_app(config_path=path, store=store)), path


def test_health():
    c, _ = client()
    assert c.get("/health").json() == {"status": "ok"}


# ------------------------------------------------------------- reading
def test_get_config_matches_the_file():
    c, path = client()
    r = c.get("/config")
    assert r.status_code == 200
    body = r.json()
    assert list(body) == ["mode", "portfolio", "risk", "data", "strategies", "broker", "service"]
    assert [s["class"] for s in body["strategies"]] == [s.class_name for s in load_config(path).strategies]


def test_get_config_reports_a_broken_file():
    c, path = client()
    with open(path, "w") as f:
        f.write("strategies:\n  - class: NoSuchStrategy\n    symbols: [AAPL]\n")
    r = c.get("/config")
    assert r.status_code == 422 and "NoSuchStrategy" in r.json()["error"]


# ------------------------------------------------------------- saving
def test_put_config_saves_and_keeps_comments():
    c, path = client()
    with open(path) as f:
        comments = [line for line in f if line.lstrip().startswith("#")]
    body = c.get("/config").json()
    first = body["strategies"][0]                       # whichever strategy your autotrade.yaml lists first
    defaults = next(s for s in c.get("/strategies").json() if s["name"] == first["class"])["default_params"]
    params = {name: value + 1 for name, value in defaults.items()}   # a change that's valid for that strategy
    body["portfolio"]["initial_cash"] = 25_000
    first["params"] = params
    r = c.put("/config", json=body)
    assert r.status_code == 200 and r.json()["portfolio"]["initial_cash"] == 25_000, r.text
    saved = load_config(path)
    assert saved.portfolio.initial_cash == 25_000 and saved.strategies[0].params == params
    with open(path) as f:
        text = f.read()
    assert all(line in text for line in comments)


def test_put_unchanged_config_leaves_file_identical():
    c, path = client()
    with open(path) as f:
        before = f.read()
    assert c.put("/config", json=c.get("/config").json()).status_code == 200
    with open(path) as f:
        assert f.read() == before


def test_bad_settings_are_refused_and_nothing_is_written():
    c, path = client()
    with open(path) as f:
        before = f.read()
    cases = [
        ({"strategies": []}, "strategies"),
        ({"strategies": [{"class": "RsiStrategy", "symbols": "AAPL"}]}, "symbols must be a list"),
        ({"strategies": [{"class": "RsiStrategy", "symbols": ["AAPL"], "params": {"speed": 3}}]}, "speed"),
        ({"mode": "yolo", "strategies": [{"class": "RsiStrategy", "symbols": ["AAPL"]}]}, "mode"),
        ({"portfolio": {"initial_cash": "lots"}, "strategies": [{"class": "RsiStrategy", "symbols": ["AAPL"]}]}, "initial_cash"),
    ]
    for body, words in cases:
        r = c.put("/config", json=body)
        assert r.status_code == 422, body
        assert words in r.json()["error"], (words, r.json())
    with open(path) as f:
        assert f.read() == before


def test_put_needs_a_mapping():
    c, _ = client()
    assert c.put("/config", json=["not", "a", "mapping"]).status_code == 422


# ------------------------------------------------------------- strategies
def test_strategy_list():
    c, _ = client()
    listed = c.get("/strategies").json()
    assert [s["name"] for s in listed] == list(STRATEGIES)
    sma = next(s for s in listed if s["name"] == "SmaCrossoverStrategy")
    assert sma["default_params"] == STRATEGIES["SmaCrossoverStrategy"].default_params
    assert sma["warmup"] == STRATEGIES["SmaCrossoverStrategy"]().warmup and sma["description"]
    assert next(s for s in listed if s["name"] == "GoldenCrossStrategy")["warmup"] == 201


if __name__ == "__main__":
    sys.exit(1 if run_tests(globals(), "service config") else 0)
