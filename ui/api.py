"""
EngineClient: how the UI talks to the engine service. Every screen goes through here; none of them
imports the engine, the config loader or the database directly.

The methods are async: NiceGUI runs every page on one event loop, and an `await` lets other pages
keep responding while a request is on its way.
"""
from __future__ import annotations

import httpx


class ServiceError(Exception):
    """The service answered but refused (bad settings, unknown run, a backtest already running)."""

    def __init__(self, message: str, status: int):
        super().__init__(message)
        self.status = status


class ServiceUnavailable(ServiceError):
    """Nothing answered: the engine service isn't running."""

    def __init__(self, url: str):
        super().__init__(f"The engine service isn't running at {url}. Start it with: python -m service", 0)


class EngineClient:
    def __init__(self, base_url: str = "http://127.0.0.1:8765", transport: httpx.AsyncBaseTransport | None = None,
                 timeout: float = 10.0):
        self.base_url = base_url.rstrip("/")
        self.transport = transport              # tests pass the service app itself, so no server is needed
        self.timeout = timeout

    async def _request(self, method: str, path: str, **kwargs):
        try:
            async with httpx.AsyncClient(base_url=self.base_url, transport=self.transport, timeout=self.timeout) as http:
                response = await http.request(method, path, **kwargs)
        except httpx.TransportError:            # refused, timed out, reset: nobody is listening
            raise ServiceUnavailable(self.base_url) from None
        if response.status_code >= 400:
            try:
                message = response.json().get("error") or response.text
            except ValueError:
                message = response.text
            raise ServiceError(message, response.status_code)
        return response.json() if response.content else None

    # ------------------------------------------------------------- service
    async def is_up(self) -> bool:
        try:
            return (await self._request("GET", "/health")) == {"status": "ok"}
        except ServiceError:
            return False

    # ------------------------------------------------------------- settings
    async def get_config(self) -> dict:
        return await self._request("GET", "/config")

    async def save_config(self, config: dict) -> dict:
        return await self._request("PUT", "/config", json=config)

    async def strategies(self) -> list[dict]:
        return await self._request("GET", "/strategies")

    # ------------------------------------------------------------- backtests
    async def start_backtest(self, config: dict | None = None) -> dict:
        """Start a backtest of the saved settings, or of `config` without saving it. Returns the job."""
        if config is None:
            return await self._request("POST", "/backtests")
        return await self._request("POST", "/backtests", json=config)

    async def backtest(self, job_id: int) -> dict:
        return await self._request("GET", f"/backtests/{job_id}")

    # ------------------------------------------------------------- stored runs
    async def runs(self) -> list[dict]:
        return await self._request("GET", "/runs")

    async def run(self, run_id: int) -> dict:
        return await self._request("GET", f"/runs/{run_id}")

    async def equity(self, run_id: int) -> dict:
        return await self._request("GET", f"/runs/{run_id}/equity")

    async def pnl(self, run_id: int) -> dict:
        return await self._request("GET", f"/runs/{run_id}/pnl")
    
    async def trades(self, run_id: int) -> list[dict]:
        return await self._request("GET", f"/runs/{run_id}/trades")

    async def orders(self, run_id: int) -> list[dict]:
        return await self._request("GET", f"/runs/{run_id}/orders")

    async def risk_events(self, run_id: int) -> list[dict]:
        return await self._request("GET", f"/runs/{run_id}/risk-events")

    async def delete_run(self, run_id: int) -> None:
        await self._request("DELETE", f"/runs/{run_id}")

    # ------------------------------------------------------------- logs
    async def log(self, name: str, lines: int = 200) -> list[str]:
        return (await self._request("GET", f"/logs/{name}", params={"lines": lines}))["lines"]
