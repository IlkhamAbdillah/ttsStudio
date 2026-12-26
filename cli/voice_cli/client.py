"""One client for the REST API.

If the local server is running for the same data directory, requests go to it
over HTTP. Otherwise the very same FastAPI application runs inside this
process. Either way the CLI contains no business logic of its own.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Callable
from typing import Any

import httpx
from voice_studio.config import Config, load_config

ACTIVE = ("queued", "running")


class ApiError(Exception):
    def __init__(self, status: int, error: dict[str, Any]) -> None:
        super().__init__(error.get("message", "Request failed"))
        self.status = status
        self.error = error


class Client:
    def __init__(self, config: Config | None = None) -> None:
        self.config = config or load_config()
        self.server_url = self._find_server()
        self._app: Any = None
        self._runner: asyncio.Runner | None = None
        if self.server_url:
            token = (self.config.runtime_dir / "token").read_text("ascii").strip()
            self._http = httpx.Client(
                base_url=self.server_url, timeout=httpx.Timeout(960, connect=5), trust_env=False
            )
        else:
            from voice_studio.api.app import create_app

            self._app = create_app(self.config)
            self._app.state.studio.start()
            token = self._app.state.token
            self._runner = asyncio.Runner()
            self._async = httpx.AsyncClient(
                transport=httpx.ASGITransport(self._app), base_url="http://127.0.0.1", timeout=960
            )
        self._headers = {"Authorization": f"Bearer {token}"}

    @property
    def in_process(self) -> bool:
        return self._app is not None

    def _find_server(self) -> str | None:
        try:
            url = json.loads((self.config.runtime_dir / "server.json").read_text("utf-8"))["url"]
            health = httpx.get(f"{url}/api/v1/health", timeout=3, trust_env=False).json()
        except (OSError, ValueError, KeyError, httpx.HTTPError):
            return None
        same = health.get("app") == "ai-voice-studio" and health.get("data_root") == str(
            self.config.data_root
        )
        return url if same else None

    def request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        body: Any = None,
        content: bytes | None = None,
    ) -> Any:
        params = {k: v for k, v in (params or {}).items() if v is not None}
        options = {
            "params": params,
            "headers": self._headers,
            **({"json": body} if body is not None else {}),
            **({"content": content} if content is not None else {}),
        }
        url = f"/api/v1{path}"
        try:
            if self._runner:
                response = self._runner.run(self._async.request(method, url, **options))
            else:
                response = self._http.request(method, url, **options)
        except httpx.HTTPError as exc:
            message = f"Lost the connection to the local server ({type(exc).__name__})."
            raise ApiError(0, {"code": "server_unreachable", "message": message, "retryable": True}) from exc
        payload = response.json()
        if response.is_error:
            raise ApiError(response.status_code, payload["error"])
        return payload

    def get(self, path: str, **params: Any) -> Any:
        return self.request("GET", path, params=params)

    def post(self, path: str, body: Any = None, **params: Any) -> Any:
        return self.request("POST", path, params=params, body=body)

    def wait(self, job: dict[str, Any], progress: Callable[[dict[str, Any]], None]) -> dict[str, Any]:
        while True:
            progress(job)
            if job["status"] not in ACTIVE:
                return job
            time.sleep(0.3)
            job = self.get(f"/jobs/{job['id']}")

    def close(self) -> None:
        if self._runner:
            self._runner.run(self._async.aclose())
            self._runner.close()
            self._app.state.studio.stop()
        else:
            self._http.close()
