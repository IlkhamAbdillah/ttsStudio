"""Run the local server. Ctrl+C or SIGTERM shuts it down gracefully."""

from __future__ import annotations

import json
import logging
import os
import signal
import socket
import sys

import uvicorn

from .api.app import create_app
from .config import Config, load_config
from .errors import StudioError
from .paths import write_json_atomic


def configure_logging(level: str) -> None:
    """Diagnostics always go to stderr, so stdout stays machine-readable."""
    logging.basicConfig(
        level=level, stream=sys.stderr, format="%(asctime)s %(levelname)-7s %(name)s: %(message)s"
    )
    for noisy in ("httpx", "httpcore", "httpx2", "google_genai", "google.auth", "asyncio"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def _port_is_free(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET6 if ":" in host else socket.AF_INET) as probe:
        if os.name != "nt":
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind((host, port))
        except OSError:
            return False
    return True


def serve(config: Config | None = None) -> None:
    config = config or load_config()
    configure_logging(config.log_level)
    if not _port_is_free(config.host, config.port):
        raise StudioError(
            f"Port {config.port} is already in use.",
            code="port_in_use",
            hint="AI Voice Studio may already be running (`voice status`). Otherwise set VOICE_PORT.",
        )
    app = create_app(config)
    marker = config.runtime_dir / "server.json"

    def leave(*_: object) -> None:
        raise SystemExit(0)

    # After its own graceful shutdown uvicorn re-raises the signal. The default
    # SIGTERM action would then kill the process before the cleanup below.
    signal.signal(signal.SIGTERM, leave)
    write_json_atomic(marker, {"pid": os.getpid(), "url": f"http://{config.host}:{config.port}"})
    try:
        uvicorn.run(app, host=config.host, port=config.port, log_config=None, access_log=False,
                    timeout_graceful_shutdown=5, server_header=False)  # fmt: skip
    finally:
        try:
            if json.loads(marker.read_text("utf-8")).get("pid") == os.getpid():
                marker.unlink()
        except (OSError, ValueError):
            pass


if __name__ == "__main__":
    serve()
