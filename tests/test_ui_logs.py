"""Logs screen (M3 step 8a): reading levels and filtering, with tracebacks kept with their record."""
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
from ui.logs import filter_lines, line_level

LINES = [
    "2026-12-21 16:53:55,800 | Autotrader | DEBUG | No shares bought for AAA",
    "2026-12-21 16:53:55,868 | Autotrader | INFO | Backtest finished | 1250 bars | 72 trade(s)",
    "2026-12-21 16:53:55,870 | Autotrader | WARNING | Not enough cash for GOOG",
    "2026-12-21 16:53:55,900 | Autotrader | ERROR | backtest job 2 failed",
    "Traceback (most recent call last):",
    '  File "service/jobs.py", line 66, in _run',
    "ConnectionError: yfinance unreachable",
    "2026-12-21 16:53:55,924 | Autotrader | INFO | backtest job 3 saved as run 1",
]


def test_line_level():
    assert line_level(LINES[0]) == "DEBUG" and line_level(LINES[3]) == "ERROR"
    assert line_level(LINES[4]) is None                              # a traceback line isn't a record


def test_everything_by_default():
    assert filter_lines(LINES) == LINES


def test_lowest_level():
    kept = filter_lines(LINES, "WARNING")
    assert kept[0].endswith("Not enough cash for GOOG")
    assert "ConnectionError: yfinance unreachable" in kept             # the traceback stays with its ERROR
    assert not any("| INFO |" in line or "| DEBUG |" in line for line in kept)


def test_search_any_case_keeps_tracebacks():
    assert filter_lines(LINES, text="GOOG") == [LINES[2]]
    kept = filter_lines(LINES, text="JOB 2")
    assert kept == LINES[3:7]                                          # the record and its three traceback lines
    assert filter_lines(LINES, "ERROR", "job 3") == []


def test_read_through_the_service():
    folder = tempfile.mkdtemp()
    with open(os.path.join(folder, "application.log"), "w") as f:
        f.write("\n".join(LINES) + "\n")
    path = os.path.join(folder, "autotrade.yaml")
    with open(path, "w") as f:
        f.write("strategies:\n  - class: RsiStrategy\n    symbols: [AAA]\n")
    app = create_app(config_path=path, store=RunStore(os.path.join(folder, "t.db")), log_dir=folder)
    engine = EngineClient("http://service", transport=httpx.ASGITransport(app=app))
    lines = asyncio.run(engine.log("application", 200))
    assert lines == LINES and filter_lines(lines, "ERROR") == LINES[3:7]


if __name__ == "__main__":
    sys.exit(1 if run_tests(globals(), "UI logs") else 0)
