"""Local-only protection: token auth, browser session cookie, body limits, headers.

Listening on 127.0.0.1 is not enough on its own, because any web page the user
visits can send requests to localhost. Hence:

* the Host header must be a loopback name (stops DNS rebinding);
* every mutating request needs the random local token, or the dashboard's
  HttpOnly SameSite=Strict cookie together with an allowed Origin.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
from pathlib import Path

from fastapi import Request
from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

COOKIE = "voice_studio_session"
MAX_BODY = 4 * 1024 * 1024
MAX_UPLOAD = 300 * 1024 * 1024  # sound effects and music files
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
LOOPBACK_NAMES = {"127.0.0.1", "localhost", "[::1]"}
CSP = (
    "default-src 'self'; img-src 'self' data:; media-src 'self' blob:; style-src 'self' 'unsafe-inline'; "
    "script-src 'self' 'unsafe-inline'; connect-src 'self' blob:; frame-ancestors 'none'; base-uri 'none'; "
    "form-action 'self'"
)


def load_token(runtime_dir: Path) -> str:
    """The per-installation API token, created on first use and readable only by the user."""
    path = runtime_dir / "token"
    runtime_dir.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        token = path.read_text("ascii").strip()
        if len(token) >= 32:
            return token
        path.unlink()
        return load_token(runtime_dir)
    token = secrets.token_urlsafe(32)
    with os.fdopen(fd, "w") as handle:
        handle.write(token)
    return token


def session_value(token: str) -> str:
    """Derived from the token, so the browser never holds the token itself."""
    return hmac.new(token.encode(), b"dashboard-session", hashlib.sha256).hexdigest()


def _error(status: int, code: str, message: str, hint: str | None = None) -> JSONResponse:
    body = {"code": code, "message": message, "retryable": False}
    if hint:
        body["hint"] = hint
    return JSONResponse({"error": body}, status_code=status)


def _host_name(value: str) -> str:
    return value.rsplit(":", 1)[0] if not value.endswith("]") else value


class LocalGuard:
    def __init__(self, app: ASGIApp, token: str, port: int, dev_origins: tuple[str, ...]) -> None:
        self.app = app
        self.token = token
        self.session = session_value(token)
        self.origins = {f"http://{h}:{port}" for h in ("127.0.0.1", "localhost")} | set(dev_origins)

    def _authorised(self, request: Request) -> bool:
        header = request.headers.get("authorization", "")
        if header.lower().startswith("bearer "):
            return secrets.compare_digest(header[7:].strip().encode(), self.token.encode())
        cookie = request.cookies.get(COOKIE, "")
        return request.headers.get("origin") in self.origins and secrets.compare_digest(
            cookie.encode(), self.session.encode()
        )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        request = Request(scope)
        response: JSONResponse | None = None
        upload = request.method == "PUT" and scope["path"].startswith("/api/v1/sounds/")
        limit = MAX_UPLOAD if upload else MAX_BODY
        if _host_name(request.headers.get("host", "")) not in LOOPBACK_NAMES:
            response = _error(421, "invalid_host", "AI Voice Studio only answers on localhost.")
        elif request.method not in SAFE_METHODS and not self._authorised(request):
            response = _error(
                401,
                "unauthorized",
                "This request needs the local API token.",
                "Send 'Authorization: Bearer <token>' with the token stored in <data root>/.runtime/token.",
            )
        elif (length := request.headers.get("content-length", "0")).isdigit() and int(length) > limit:
            response = _error(
                413, "payload_too_large", f"The request is larger than {limit // 1024 // 1024} MB."
            )
        if response is not None:
            return await response(scope, receive, send)

        received = 0
        too_large = False

        async def limited() -> Message:
            nonlocal received, too_large
            message = await receive()
            received += len(message.get("body", b""))
            if received > limit:  # chunked uploads carry no content-length
                too_large = True
                return {"type": "http.request", "body": b"", "more_body": False}
            return message

        async def guarded(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers["X-Content-Type-Options"] = "nosniff"
                headers["Referrer-Policy"] = "same-origin"
                headers["Cross-Origin-Resource-Policy"] = "same-site"
                if not scope["path"].startswith(("/docs", "/redoc")):
                    headers["Content-Security-Policy"] = CSP
                if scope["path"].startswith("/api/") and "cache-control" not in Headers(
                    raw=message["headers"]
                ):
                    headers["Cache-Control"] = "no-store"
            await send(message)

        await self.app(scope, limited, guarded)
