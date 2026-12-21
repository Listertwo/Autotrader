"""Engine service, part 3 (M3 step 4c): the service: settings, reading logs, and python -m service."""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # project root
from fastapi.testclient import TestClient

from tests._helpers import *
from models.app_config import ServiceConfig
from service.app import create_app
from storage.run_store import RunStore
from utils.config_loader import ConfigError, load_config, save_config

MINIMAL = "strategies:\n  - class: RsiStrategy\n    symbols: [AAA]\n"


def write(text, name="autotrade.yaml", folder=None):
    folder = folder or tempfile.mkdtemp()
    path = os.path.join(folder, name)
    with open(path, "w") as f:
        f.write(text)
    return path


def service_with_logs(**logs):
    folder = tempfile.mkdtemp()
    for name, text in logs.items():
        write(text, f"{name}.log", folder)
    app = create_app(config_path=write(MINIMAL, folder=folder), store=RunStore(os.path.join(folder, "t.db")), log_dir=folder)
    return TestClient(app)


# ------------------------------------------------------------- service: settings
def test_service_defaults_when_left_out():
    s = load_config(write(MINIMAL)).service
    assert (s.host, s.port, s.ui_port) == ("127.0.0.1", 8765, 8080)


def test_service_settings_read_from_the_file():
    s = load_config(write(MINIMAL + "service:\n  port: 9000\n  ui_port: 9001\n")).service
    assert (s.port, s.ui_port) == (9000, 9001)


def test_bad_service_settings_are_refused():
    cases = [
        ("service:\n  host: 0.0.0.0\n", "no login"),
        ("service:\n  port: 80\n", "1024 to 65535"),
        ("service:\n  port: eighty\n", "service: port must be a whole number"),
        ("service:\n  port: 8080\n", "must be different"),
        ("service:\n  speed: 3\n", "Allowed keys"),
    ]
    for extra, words in cases:
        try:
            load_config(write(MINIMAL + extra))
            raise AssertionError(f"expected an error for {extra!r}")
        except ConfigError as e:
            assert words in str(e), (extra, str(e))


def test_default_service_section_is_not_added_to_the_file():
    path = write(MINIMAL)
    save_config(load_config(path), path)
    with open(path) as f:
        assert "service" not in f.read()


def test_changed_port_is_saved():
    import dataclasses
    path = write(MINIMAL)
    config = load_config(path)
    save_config(dataclasses.replace(config, service=ServiceConfig(port=9100)), path)
    assert load_config(path).service.port == 9100


# ------------------------------------------------------------- /logs
def test_log_tail_newest_last():
    c = service_with_logs(application="".join(f"line {i}\n" for i in range(1, 501)))
    body = c.get("/logs/application?lines=3").json()
    assert body == {"name": "application", "lines": ["line 498", "line 499", "line 500"]}
    assert len(c.get("/logs/application").json()["lines"]) == 200          # default


def test_missing_log_file_is_empty_not_an_error():
    c = service_with_logs()
    assert c.get("/logs/error").json() == {"name": "error", "lines": []}


def test_only_the_two_logs_can_be_read():
    c = service_with_logs(application="x\n")
    for name in ["secrets", "..%2Fautotrade.yaml", "application.log"]:
        assert c.get(f"/logs/{name}").status_code == 404, name


def test_lines_must_be_sensible():
    c = service_with_logs(application="x\n")
    assert c.get("/logs/application?lines=0").status_code == 422
    assert c.get("/logs/application?lines=999999").status_code == 422


def test_unreadable_bytes_dont_break_the_log_screen():
    folder = tempfile.mkdtemp()
    with open(os.path.join(folder, "application.log"), "wb") as f:
        f.write(b"ok\n\xff\xfe broken\n")
    app = create_app(config_path=write(MINIMAL, folder=folder), store=RunStore(os.path.join(folder, "t.db")), log_dir=folder)
    assert TestClient(app).get("/logs/application").json()["lines"][0] == "ok"


# ------------------------------------------------------------- python -m service
def test_main_starts_uvicorn_on_the_configured_port():
    import service.__main__ as entry
    calls = {}
    real_run, real_default = entry.uvicorn.run, entry.DEFAULT_CONFIG
    entry.uvicorn.run = lambda app, **kw: calls.update(kw, app=app)
    entry.DEFAULT_CONFIG = write(MINIMAL + "service:\n  port: 9200\n  ui_port: 9201\n")
    entry.create_app = lambda: "the app"
    try:
        assert entry.main() == 0
    finally:
        entry.uvicorn.run, entry.DEFAULT_CONFIG = real_run, real_default
        from service.app import create_app as real_create
        entry.create_app = real_create
    assert calls["host"] == "127.0.0.1" and calls["port"] == 9200 and calls["app"] == "the app"


def test_main_refuses_to_start_with_a_broken_config():
    import service.__main__ as entry
    real_default = entry.DEFAULT_CONFIG
    entry.DEFAULT_CONFIG = write("strategies: []\n")
    try:
        assert entry.main() == 1
    finally:
        entry.DEFAULT_CONFIG = real_default


if __name__ == "__main__":
    sys.exit(1 if run_tests(globals(), "service logs") else 0)
