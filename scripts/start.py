"""
Start AutoTrade: the engine service first, then the UI, which opens in your browser.

Run from the project root:   python scripts/start.py      (Ctrl+C stops both)
Options:
    --no-browser   don't open a browser tab

If the service is already running (you started it yourself with python -m service), it's reused.
"""
import os
import signal
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)  # project root, so "utils.x" imports work

import httpx

from utils.config_loader import ConfigError, load_config


def is_up(url: str) -> bool:
    try:
        return httpx.get(url, timeout=1.0).status_code == 200
    except httpx.HTTPError:
        return False


def wait_until_up(url: str, process: subprocess.Popen, seconds: float = 20.0) -> bool:
    """True once url answers; False if the process exits first or time runs out."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if process.poll() is not None:          # it crashed (bad config, port taken, ...)
            return False
        if is_up(url):
            return True
        time.sleep(0.25)
    return False


def stop(process: subprocess.Popen) -> None:
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()


def stop_signal(signum, frame):
    """Being told to stop (or, on Windows, the window being closed) works like Ctrl+C, so both processes stop too."""
    raise KeyboardInterrupt


def main() -> int:
    for name in ("SIGTERM", "SIGBREAK"):        # SIGBREAK exists only on Windows
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), stop_signal)
    try:
        settings = load_config(os.path.join(ROOT, "autotrade.yaml")).service
    except ConfigError as e:
        print(f"Can't start: {e}")
        return 1
    health = f"http://{settings.host}:{settings.port}/health"
    started: list[subprocess.Popen] = []        # only what we started gets stopped at the end

    try:
        if is_up(health):
            print("Engine service already running; using it.")
        else:
            service = subprocess.Popen([sys.executable, "-m", "service"], cwd=ROOT)
            started.append(service)
            if not wait_until_up(health, service):
                print("The engine service didn't start; see the messages above.")
                return 1

        ui_args = [sys.executable, "-m", "ui"] + (["--no-browser"] if "--no-browser" in sys.argv else [])
        ui_process = subprocess.Popen(ui_args, cwd=ROOT)
        started.append(ui_process)

        while all(p.poll() is None for p in started):   # until one of them stops, or Ctrl+C
            time.sleep(0.5)
        return 0
    except KeyboardInterrupt:
        return 0
    finally:
        for p in reversed(started):             # UI first, then the service
            stop(p)
        print("AutoTrade stopped.")


if __name__ == "__main__":
    sys.exit(main())
