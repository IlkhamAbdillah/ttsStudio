"""Process configuration.

Order of precedence: real environment variables, then the .env file. Anything a
user can change at runtime (default model, retry limits ...) lives in the
database instead; see services/settings.py.
"""

from __future__ import annotations

import ipaddress
import os
import re
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import dotenv_values

from .errors import ValidationFailed

# Verified against the official Gemini API docs on 2026-12-26. Override with
# VOICE_MODELS; nothing else in the code depends on these IDs.
DEFAULT_MODELS = ("gemini-3.8-flash-tts", "gemini-3.8-flash-lite-tts")
AUTH_MODES = ("auto", "api_key", "adc")


def default_home() -> Path:
    """The repository root for a source checkout, or the current directory."""
    root = Path(__file__).resolve().parents[2]
    return root if (root / "pyproject.toml").is_file() else Path.cwd()


@dataclass(frozen=True)
class Config:
    home: Path
    data_root: Path
    env_file: Path
    host: str = "127.0.0.1"
    port: int = 8765
    dev_origins: tuple[str, ...] = ()
    models: tuple[str, ...] = DEFAULT_MODELS
    auth_mode: str = "auto"
    gemini_api_key: str | None = field(default=None, repr=False)
    google_project: str | None = None
    google_location: str = "global"
    log_level: str = "INFO"
    # Names set in the real environment, which edits to .env cannot change.
    env_locked: frozenset[str] = frozenset()

    @property
    def frontend_dir(self) -> Path:
        return self.home / "frontend" / "out"

    @property
    def runtime_dir(self) -> Path:
        return self.data_root / ".runtime"


def _csv(value: str | None) -> tuple[str, ...]:
    return tuple(dict.fromkeys(v.strip() for v in (value or "").split(",") if v.strip()))


def is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def load_config(environ: Mapping[str, str] | None = None) -> Config:
    real = dict(os.environ if environ is None else environ)
    home = Path(real.get("VOICE_STUDIO_HOME") or default_home()).expanduser().resolve()
    env_file = Path(real.get("VOICE_ENV_FILE") or home / ".env").expanduser().resolve()
    file_values = {k: v for k, v in dotenv_values(env_file).items() if v} if env_file.is_file() else {}
    env = {**file_values, **{k: v for k, v in real.items() if v}}

    host = env.get("VOICE_HOST", "127.0.0.1")
    if not is_loopback(host):
        raise ValidationFailed(
            f"VOICE_HOST={host!r} is not a loopback address.",
            hint="AI Voice Studio only serves the local machine. Use 127.0.0.1 (or an SSH tunnel for remote use).",
        )
    try:
        port = int(env.get("VOICE_PORT", "8765"))
        if not 1 <= port <= 65535:
            raise ValueError
    except ValueError:
        raise ValidationFailed("VOICE_PORT must be a number between 1 and 65535.") from None
    auth_mode = env.get("VOICE_GOOGLE_AUTH_MODE", "auto").lower()
    if auth_mode not in AUTH_MODES:
        raise ValidationFailed(f"VOICE_GOOGLE_AUTH_MODE must be one of: {', '.join(AUTH_MODES)}.")
    origins = _csv(env.get("VOICE_DEV_ORIGINS"))
    for origin in origins:
        if not re.fullmatch(r"http://(localhost|127\.0\.0\.1)(:\d+)?", origin):
            raise ValidationFailed(f"VOICE_DEV_ORIGINS may only contain localhost origins, got {origin!r}.")

    data_root = Path(env.get("VOICE_DATA_ROOT") or home / "data").expanduser()
    if not data_root.is_absolute():
        data_root = home / data_root
    return Config(
        home=home,
        data_root=data_root.resolve(),
        env_file=env_file,
        host=host,
        port=port,
        dev_origins=origins,
        models=_csv(env.get("VOICE_MODELS")) or DEFAULT_MODELS,
        auth_mode=auth_mode,
        gemini_api_key=env.get("GEMINI_API_KEY"),
        google_project=env.get("GOOGLE_CLOUD_PROJECT"),
        google_location=env.get("GOOGLE_CLOUD_LOCATION", "global"),
        log_level=env.get("VOICE_LOG_LEVEL", "INFO").upper(),
        env_locked=frozenset(k for k, v in real.items() if v),
    )


def update_env_file(path: Path, changes: Mapping[str, str | None]) -> None:
    """Set or remove keys in a .env file, keeping comments, with mode 0600."""
    for key, value in changes.items():
        if value is not None and any(c in value for c in "\r\n\0"):
            raise ValidationFailed(f"{key} must be a single line.")
    lines = path.read_text("utf-8").splitlines() if path.is_file() else []
    pending = dict(changes)
    out: list[str] = []
    for line in lines:
        match = re.match(r"\s*(?:export\s+)?([A-Za-z_]\w*)\s*=", line)
        if match and match[1] in changes:
            value = pending.pop(match[1], None)
            if value is not None:
                out.append(f"{match[1]}={_quote(value)}")
        else:
            out.append(line)
    out += [f"{k}={_quote(v)}" for k, v in pending.items() if v is not None]
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".env.")  # created 0600
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write("\n".join(out) + "\n")
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _quote(value: str) -> str:
    if re.fullmatch(r"[\w./:@,+-]*", value):
        return value
    return "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"
