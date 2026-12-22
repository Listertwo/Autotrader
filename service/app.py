from __future__ import annotations

from collections import deque
from dataclasses import asdict
from pathlib import Path

from fastapi import Body, FastAPI, Query, Request, Response
from fastapi.responses import JSONResponse

from config import LOG_DIR, PROJECT_ROOT
from service.jobs import BacktestJobs, Busy, download
from storage.run_store import RunStore
from strategies.registry import STRATEGIES
from utils.config_loader import ConfigError, config_to_dict, load_config, parse_config, save_config

DEFAULT_CONFIG = PROJECT_ROOT / "autotrade.yaml"
LOGS = {"application": "application.log", "error": "error.log"}


def describe_strategy(name: str) -> dict:
    """What the Strategies screen needs to offer one strategy: its name, what it does, and its params."""
    cls = STRATEGIES[name]
    lines = (cls.__doc__ or "").strip().splitlines()
    return {
        "name": name,
        "description": lines[0] if lines else "",
        "default_params": dict(cls.default_params),
        "warmup": cls().warmup,
    }


def trade_dict(trade) -> dict:
    t = asdict(trade)
    t["entry_date"], t["exit_date"] = trade.entry_date.isoformat(), trade.exit_date.isoformat()
    return t


def tail(path: Path, lines: int) -> list[str]:
    """The last `lines` lines of a log file, oldest first, without reading the whole file into memory."""
    if not path.exists():
        return []
    with path.open(encoding="utf-8", errors="replace") as f:
        return [line.rstrip("\n") for line in deque(f, maxlen=lines)]


def create_app(config_path: str | Path = DEFAULT_CONFIG, store: RunStore | None = None, load_data=download,
               log_dir: str | Path = LOG_DIR) -> FastAPI:
    app = FastAPI(title="AutoTrade engine service")
    app.state.config_path = Path(config_path)
    app.state.log_dir = Path(log_dir)
    app.state.store = store or RunStore()
    app.state.jobs = BacktestJobs(app.state.store, load_data)

    @app.exception_handler(ConfigError)
    async def config_error(request: Request, exc: ConfigError) -> JSONResponse:
        """Any problem with the settings comes back as 422 with the loader's own message."""
        return JSONResponse(status_code=422, content={"error": str(exc)})
    
    @app.exception_handler(KeyError)
    async def not_found(request: Request, exc: KeyError) -> JSONResponse:
        """An unknown run or job id: 404 with the store's message."""
        return JSONResponse(status_code=404, content={"error": str(exc.args[0]) if exc.args else "not found"})

    @app.exception_handler(Busy)
    async def busy(request: Request, exc: Busy) -> JSONResponse:
        """409 Conflict: the request is fine, but it clashes with what's already happening."""
        return JSONResponse(status_code=409, content={"error": str(exc)})
    
    @app.get("/health")
    def health() -> dict:
        return {"status": "ok"}

    @app.get("/config")
    def get_config() -> dict:
        return config_to_dict(load_config(app.state.config_path))

    @app.put("/config")
    def put_config(raw: dict = Body(...)) -> dict:
        """Check the new settings exactly as if they'd been typed into the file, then save them."""
        config = parse_config(raw)
        save_config(config, app.state.config_path)
        return config_to_dict(config)

    @app.get("/strategies")
    def list_strategies() -> list[dict]:
        return [describe_strategy(name) for name in STRATEGIES]

    # ------------------------------------------------------------- backtests
    @app.post("/backtests", status_code=202)
    def start_backtest(raw: dict | None = Body(None)) -> dict:
        """Backtest the saved settings, or the settings sent: the Backtest screen can try changes without saving them."""
        config = parse_config(raw) if raw else load_config(app.state.config_path)
        return app.state.jobs.start(config)

    @app.get("/backtests/{job_id}")
    def get_backtest(job_id: int) -> dict:
        return app.state.jobs.get(job_id)

    # ------------------------------------------------------------- stored runs
    @app.get("/runs")
    def list_runs() -> list[dict]:
        return app.state.store.list_runs()

    @app.get("/runs/{run_id}")
    def get_run(run_id: int) -> dict:
        return app.state.store.load_run(run_id)

    @app.get("/runs/{run_id}/equity")
    def get_equity(run_id: int) -> dict:
        """The equity curve and its buy-and-hold benchmark on the same dates, ready for a chart."""
        app.state.store.load_run(run_id)                       # 404 if the run doesn't exist
        equity = app.state.store.load_equity(run_id)
        benchmark = app.state.store.load_benchmark(run_id).reindex(equity.index)
        return {
            "dates": [d.isoformat() for d in equity.index],
            "equity": [float(v) for v in equity],
            "benchmark": [None if v != v else float(v) for v in benchmark],   # v != v only for NaN
        }

    @app.get("/runs/{run_id}/pnl")
    def get_pnl(run_id: int) -> dict:
        """Profit and loss over time, on the same dates: the portfolio, buy & hold, and each strategy with each of its symbols."""
        run = app.state.store.load_run(run_id)                 # 404 if the run doesn't exist
        start = run["initial_cash"]
        equity = app.state.store.load_equity(run_id)
        benchmark = app.state.store.load_benchmark(run_id).reindex(equity.index)
        strategies: dict[str, dict] = {}
        for (label, symbol), curve in app.state.store.load_pnl_curves(run_id).items():
            values = curve.reindex(equity.index).ffill().fillna(0.0)
            entry = strategies.setdefault(label, {"total": [0.0] * len(equity), "symbols": {}})
            entry["symbols"][symbol] = [float(v) for v in values]
            entry["total"] = [t + float(v) for t, v in zip(entry["total"], values)]
        return {
            "dates": [d.isoformat() for d in equity.index],
            "portfolio": [float(v) - start for v in equity],
            "benchmark": [None if v != v else float(v) - start for v in benchmark],
            "strategies": strategies,
        }

    @app.get("/runs/{run_id}/trades")
    def get_trades(run_id: int) -> list[dict]:
        app.state.store.load_run(run_id)
        return [trade_dict(t) for t in app.state.store.load_trades(run_id)]

    @app.get("/runs/{run_id}/orders")
    def get_orders(run_id: int) -> list[dict]:
        app.state.store.load_run(run_id)
        return app.state.store.load_orders(run_id)

    @app.get("/runs/{run_id}/risk-events")
    def get_risk_events(run_id: int) -> list[dict]:
        app.state.store.load_run(run_id)
        return app.state.store.load_risk_events(run_id)

    @app.delete("/runs/{run_id}", status_code=204)
    def delete_run(run_id: int) -> Response:
        app.state.store.load_run(run_id)
        app.state.store.delete_run(run_id)
        return Response(status_code=204)

    # ------------------------------------------------------------- logs
    @app.get("/logs/{name}")
    def get_log(name: str, lines: int = Query(200, ge=1, le=5000)) -> dict:
        """The newest lines of application.log or error.log, for the Logs screen."""
        if name not in LOGS:
            raise KeyError(f"no log called {name!r}; choose from {', '.join(LOGS)}")
        return {"name": name, "lines": tail(app.state.log_dir / LOGS[name], lines)}

    return app
