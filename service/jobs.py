from __future__ import annotations

import threading
from datetime import datetime

from backtest.engine import BacktestEngine
from models.app_config import AppConfig
from storage.run_store import RunStore
from utils.config_loader import assignments_from
from utils.logger import logger

QUEUED, RUNNING, FINISHED, FAILED = "queued", "running", "finished", "failed"


class Busy(Exception):
    """A backtest is already running; the message says which."""


def download(symbols: list[str], period: str, interval: str):
    from data.downloader import get_data           # imported here so tests never need yfinance
    return get_data(symbols, period=period, interval=interval)


class BacktestJobs:
    def __init__(self, store: RunStore, load_data=download):
        self.store = store
        self.load_data = load_data                 # tests pass a function that makes offline prices
        self.jobs: dict[int, dict] = {}
        self._threads: dict[int, threading.Thread] = {}
        self._lock = threading.Lock()              # the web server and the job thread both touch self.jobs

    def start(self, config: AppConfig) -> dict:
        with self._lock:
            running = [j for j in self.jobs.values() if j["status"] in (QUEUED, RUNNING)]
            if running:
                raise Busy(f"backtest job {running[0]['id']} is still running; wait for it to finish")
            job_id = len(self.jobs) + 1
            job = {"id": job_id, "status": QUEUED, "step": "waiting to start", "run_id": None, "error": None,
                   "started_at": datetime.now().isoformat(timespec="seconds"), "finished_at": None}
            self.jobs[job_id] = job
            thread = threading.Thread(target=self._run, args=(job_id, config), name=f"backtest-{job_id}", daemon=True)
            self._threads[job_id] = thread
        thread.start()
        return self.get(job_id)

    def get(self, job_id: int) -> dict:
        with self._lock:
            if job_id not in self.jobs:
                raise KeyError(f"no backtest job {job_id}")
            return dict(self.jobs[job_id])         # a copy, so callers never see it change mid-read

    def wait(self, job_id: int, timeout: float = 30.0) -> dict:
        """Block until the job ends (used by tests and scripts; the UI polls instead)."""
        self._threads[job_id].join(timeout)
        return self.get(job_id)

    def _update(self, job_id: int, **changes) -> None:
        with self._lock:
            self.jobs[job_id].update(changes)

    def _run(self, job_id: int, config: AppConfig) -> None:
        try:
            assignments = assignments_from(config)
            if not assignments:
                raise ValueError("no enabled strategies to backtest")
            symbols = list(dict.fromkeys(s for a in assignments for s in a.symbols))   # unique, in order
            self._update(job_id, status=RUNNING, step=f"loading prices for {len(symbols)} symbols")
            data = self.load_data(symbols, config.data.period, config.data.interval)

            self._update(job_id, step="running the backtest")
            results = BacktestEngine.from_config(config).run(assignments, data)

            self._update(job_id, step="saving the run")
            run_id = self.store.save_run(results, source="ui", config=config)
            self._update(job_id, status=FINISHED, step="done", run_id=run_id,
                         finished_at=datetime.now().isoformat(timespec="seconds"))
            logger.info(f"backtest job {job_id} saved as run {run_id}")
        except Exception as e:                     # any failure ends the job with its reason, never the service
            logger.exception(f"backtest job {job_id} failed")
            self._update(job_id, status=FAILED, step="failed", error=f"{type(e).__name__}: {e}",
                         finished_at=datetime.now().isoformat(timespec="seconds"))
