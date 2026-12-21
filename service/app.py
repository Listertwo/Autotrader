from __future__ import annotations

from pathlib import Path

from fastapi import Body, FastAPI, Request
from fastapi.responses import JSONResponse

from config import PROJECT_ROOT
from strategies.registry import STRATEGIES
from utils.config_loader import ConfigError, config_to_dict, load_config, parse_config, save_config

DEFAULT_CONFIG = PROJECT_ROOT / "autotrade.yaml"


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


def create_app(config_path: str | Path = DEFAULT_CONFIG) -> FastAPI:
    app = FastAPI(title="AutoTrade engine service")
    app.state.config_path = Path(config_path)

    @app.exception_handler(ConfigError)
    async def config_error(request: Request, exc: ConfigError) -> JSONResponse:
        """Any problem with the settings comes back as 422 with the loader's own message."""
        return JSONResponse(status_code=422, content={"error": str(exc)})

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

    return app
