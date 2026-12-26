"""Runtime preferences (database) and process settings (.env)."""

from __future__ import annotations

from typing import Any

from ..config import Config, update_env_file
from ..db import Database, Setting
from ..errors import StudioError, ValidationFailed

DEFAULTS: dict[str, Any] = {
    "default_model": None,
    "default_language": "en-US",
    "default_voice_id": None,
    "output_sample_rate": 0,
    "output_channels": 0,
    "auto_export_mp3": False,
    "concurrency": 2,
    "max_attempts": 4,
    "request_timeout_seconds": 300,
    "dialogue_gap_ms": 250,
}
ENV_FIELDS = {
    "auth_mode": "VOICE_GOOGLE_AUTH_MODE",
    "google_project": "GOOGLE_CLOUD_PROJECT",
    "google_location": "GOOGLE_CLOUD_LOCATION",
    "port": "VOICE_PORT",
    "data_root": "VOICE_DATA_ROOT",
}
NEEDS_RESTART = {"port", "data_root"}


class SettingsService:
    def __init__(self, db: Database) -> None:
        self.db = db

    def raw(self, key: str, default: Any = None) -> Any:
        with self.db.session() as s:
            row = s.get(Setting, key)
            return default if row is None else row.value

    def put_raw(self, key: str, value: Any) -> None:
        with self.db.session() as s:
            s.merge(Setting(key=key, value=value))

    def values(self, config: Config) -> dict[str, Any]:
        with self.db.session() as s:
            stored = {r.key: r.value for r in s.query(Setting).filter(Setting.key.in_(DEFAULTS))}
        out = {**DEFAULTS, **stored}
        if out["default_model"] not in config.models:
            out["default_model"] = config.models[0]
        return out

    def update(self, config: Config, changes: dict[str, Any]) -> bool:
        """Apply changes; returns True when a restart is needed for some of them."""
        if (model := changes.get("default_model")) and model not in config.models:
            raise ValidationFailed(
                f"Unknown model {model!r}.", hint="Configured models: " + ", ".join(config.models)
            )
        env = {ENV_FIELDS[k]: v for k, v in changes.items() if k in ENV_FIELDS}
        if locked := sorted(env.keys() & config.env_locked):
            raise StudioError(
                f"{', '.join(locked)} is set in the process environment, which takes precedence.",
                code="managed_by_environment",
                hint="Change the environment variable and restart instead.",
            )
        if env:
            update_env_file(
                config.env_file, {k: (str(v) if v not in (None, "") else None) for k, v in env.items()}
            )
        with self.db.session() as s:
            for key in changes.keys() & DEFAULTS.keys():
                s.merge(Setting(key=key, value=changes[key]))
        return bool(changes.keys() & NEEDS_RESTART)
