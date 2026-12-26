"""Where the Gemini API key lives: environment, .env (mode 0600) or the OS keyring. Never the database."""

from __future__ import annotations

import logging
import os
from typing import Any

from .config import Config, update_env_file
from .errors import StudioError

log = logging.getLogger(__name__)
SERVICE = "ai-voice-studio"
ENTRY = "GEMINI_API_KEY"


def _keyring() -> Any | None:
    """The keyring module, or None when the OS offers no secure backend."""
    if os.environ.get("VOICE_DISABLE_KEYRING"):
        return None
    try:
        import keyring

        if keyring.get_keyring().priority < 1:
            return None
        return keyring
    except Exception as exc:  # backends raise all sorts of errors while probing
        log.debug("No usable keyring: %s", type(exc).__name__)
        return None


def keyring_available() -> bool:
    return _keyring() is not None


def load_api_key(config: Config) -> tuple[str | None, str | None]:
    """Return (key, source)."""
    if config.gemini_api_key:
        return config.gemini_api_key, "environment" if ENTRY in config.env_locked else "env_file"
    ring = _keyring()
    if ring is not None:
        try:
            value = ring.get_password(SERVICE, ENTRY)
        except Exception as exc:
            log.warning("Could not read the OS keyring: %s", type(exc).__name__)
            value = None
        if value:
            return value, "keyring"
    return None, None


def _refuse_if_locked(config: Config) -> None:
    if ENTRY in config.env_locked:
        raise StudioError(
            "GEMINI_API_KEY is set in the process environment, which takes precedence.",
            code="managed_by_environment",
            hint="Change or unset the environment variable, then restart AI Voice Studio.",
        )


def store_api_key(config: Config, key: str, storage: str) -> str:
    _refuse_if_locked(config)
    ring = _keyring()
    if storage == "keyring" and ring is None:
        raise StudioError(
            "This system has no secure keyring available.",
            code="keyring_unavailable",
            hint="Use the env_file storage instead; it writes .env readable only by you.",
        )
    if ring is not None and storage in ("auto", "keyring"):
        try:
            ring.set_password(SERVICE, ENTRY, key)
            update_env_file(config.env_file, {ENTRY: None})
            return "keyring"
        except Exception as exc:
            if storage == "keyring":
                raise StudioError(
                    "The OS keyring refused to store the key.", code="keyring_unavailable"
                ) from exc
            log.warning("Keyring write failed (%s); using the .env file.", type(exc).__name__)
    update_env_file(config.env_file, {ENTRY: key})
    return "env_file"


def delete_api_key(config: Config) -> None:
    _refuse_if_locked(config)
    if config.env_file.is_file():
        update_env_file(config.env_file, {ENTRY: None})
    ring = _keyring()
    if ring is not None:
        try:
            ring.delete_password(SERVICE, ENTRY)
        except Exception as exc:
            log.debug("Keyring entry not deleted: %s", type(exc).__name__)
