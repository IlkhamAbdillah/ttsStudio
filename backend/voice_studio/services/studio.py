"""Wires every service together. The API is a thin layer over this object."""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from typing import Any

from .. import __version__
from ..audio import ffmpeg_path, inspect_wav, inspect_wav_bytes
from ..config import Config, load_config
from ..credentials import delete_api_key, keyring_available, load_api_key, store_api_key
from ..db import Database, now_iso
from ..errors import StudioError, ValidationFailed
from ..paths import Layout, safe_join, write_atomic, write_json_atomic
from ..providers.base import SpeechRequest, SpeechTurn, TTSProvider
from ..providers.google import GoogleProvider
from ..schemas import CredentialUpdate, PreviewRequest, SettingsUpdate, VoiceDesign
from .editing import EditService
from .engine import Engine
from .library import LibraryService
from .projects import ProjectService
from .relocate import display_folder, move_output_folder, open_output_folder
from .rendering import Renderer, effective_style, fingerprint, to_wav
from .settings import ENV_FIELDS, SettingsService
from .sounds import SoundService
from .voices import VoiceService

log = logging.getLogger(__name__)
CAPABILITY_TTL = 300
PREVIEW_LINES = {
    "en": "Hello! This is how I will sound in your next lesson.",
    "id": "Halo! Beginilah suara saya di pelajaran berikutnya.",
}

ProviderFactory = Callable[[Config, str | None, str | None], TTSProvider]


def google_factory(config: Config, key: str | None, source: str | None) -> TTSProvider:
    return GoogleProvider(
        api_key=key,
        api_key_source=source,
        project=config.google_project,
        location=config.google_location,
        auth_mode=config.auth_mode,
    )


class Studio:
    def __init__(
        self, config: Config, provider_factory: ProviderFactory = google_factory, *, backoff_base: float = 1.0
    ) -> None:
        self.config = config
        self.layout = Layout(config.data_root)
        self.layout.ensure()
        self.db = Database(config.data_root / "voice_studio.db")
        self._factory = provider_factory
        self._provider = self._build_provider()
        self._report: tuple[float, dict[str, Any]] | None = None
        self._preview_lock = threading.Lock()
        self.settings = SettingsService(self.db)
        open_output_folder(self.db, self.layout)
        self.projects = ProjectService(self.db, self.layout)
        self.voices = VoiceService(self.db, self.layout, lambda: self._provider)
        self.library = LibraryService(self.db, self.layout)
        self.sounds = SoundService(self.db, self.layout)
        self.edits = EditService(self.db, self.layout, self.library, self.sounds)
        self.renderer = Renderer(lambda: self._provider, backoff_base)
        self.engine = Engine(
            db=self.db,
            projects=self.projects,
            voices=self.voices,
            library=self.library,
            settings=self.settings,
            renderer=self.renderer,
            config=lambda: self.config,
            provider=lambda: self._provider,
            on_success=self._remember_success,
        )
        self.voices.seed()

    def start(self) -> None:
        self.engine.start()

    def stop(self, grace: float = 15.0) -> None:
        self.engine.stop(grace)
        self.db.close()

    # -- provider ------------------------------------------------------------------

    def _build_provider(self) -> TTSProvider:
        key, source = load_api_key(self.config)
        return self._factory(self.config, key, source)

    def _reload(self) -> None:
        """Pick up credentials and Google settings; port and data root wait for a restart."""
        fresh = load_config()
        kept = {"data_root": self.config.data_root, "port": self.config.port, "host": self.config.host}
        self.config = Config(**{**{f: getattr(fresh, f) for f in fresh.__dataclass_fields__}, **kept})
        self._provider = self._build_provider()
        self._report = None
        self.settings.put_raw("proven", {})
        self.voices.invalidate()

    def _remember_success(self, model: str, strategy: str) -> None:
        """Real generations are the only proof that generation works."""
        proven = self.settings.raw("proven", {})
        mode = self._provider.credential_status()["mode"]
        key = f"{mode}:{model}:{strategy}"
        if key not in proven:
            self.settings.put_raw("proven", {**proven, key: now_iso()})
            self._report = None

    def capabilities(self, refresh: bool = False) -> dict[str, Any]:
        if self._report and not refresh and time.monotonic() - self._report[0] < CAPABILITY_TTL:
            return self._report[1]
        report = self._provider.check(self.config.models).to_dict()
        proven = self.settings.raw("proven", {})
        mode = report["credentials"]["mode"]
        for feature, strategies in (
            ("speech_generation", ("single_request", "turn_by_turn", "native_two_speaker")),
            ("native_two_speaker_dialogue", ("native_two_speaker",)),
            ("voice_design", ("voice_design",)),
        ):
            hits = [
                (at, key.split(":")[1])
                for key, at in proven.items()
                if key.startswith(f"{mode}:") and key.split(":")[2] in strategies
            ]
            if hits and report["connected"] and report["features"][feature]["status"] != "unavailable":
                at, model = max(hits)
                report["features"][feature]["status"] = "verified"
                report["features"][feature]["detail"] = (
                    f"Last worked with {model} on {at[:16].replace('T', ' ')} UTC."
                )
        self._report = (time.monotonic(), report)
        return report

    def models(self, refresh: bool = False) -> dict[str, Any]:
        report = self.capabilities(refresh)
        default = self.settings.values(self.config)["default_model"]
        return {
            "default_model": default,
            "models": [
                {"id": m, "provider": report["provider"], "default": m == default, **report["models"][m]}
                for m in self.config.models
                if m in report["models"]
            ],
        }

    def smoke_test(self, model: str | None = None, language: str = "en-US") -> dict[str, Any]:
        """One short real generation. Uses a little quota."""
        result = self._render_sample(
            text=PREVIEW_LINES[language[:2]],
            provider_voice="Kore",
            style="",
            model=model or self._default_model(),
        )
        return {"ok": True, **result}

    # -- previews --------------------------------------------------------------------

    def _default_model(self) -> str:
        return self.settings.values(self.config)["default_model"]

    def preview(self, data: PreviewRequest) -> dict[str, Any]:
        language = data.language
        if language is None:
            language = "en-US"
            if not data.voice_id.startswith("google:"):
                try:
                    language = self.voices.get(data.voice_id)["language"]
                except StudioError:
                    pass  # resolve() below reports the unknown voice properly
        voice = self.voices.resolve(data.voice_id, language)
        model = data.model or self._default_model()
        if model not in self.config.models:
            raise ValidationFailed(f"Unknown model {model!r}.", code="invalid_model")
        style = data.style if data.style is not None else voice.default_style
        return self._render_sample(
            text=data.text or PREVIEW_LINES[language[:2]],
            provider_voice=voice.provider_voice_id,
            style=effective_style(style, data.pace or voice.default_pace),
            model=model,
            cached=True,
        )

    def _render_sample(
        self, *, text: str, provider_voice: str, style: str, model: str, cached: bool = False
    ) -> dict[str, Any]:
        key = fingerprint([text, provider_voice, style, model])[:32]
        path = self.layout.root / "previews" / f"{key}.wav"
        base = {
            "preview_id": key,
            "model": model,
            "provider_voice_id": provider_voice,
            "output_path": str(path),
        }
        with self._preview_lock:
            if cached and path.is_file():
                return {**base, "cached": True, **inspect_wav(path).to_dict()}
            timeout = float(self.settings.values(self.config)["request_timeout_seconds"])
            result = self.renderer.call(
                SpeechRequest(model, (SpeechTurn(text, provider_voice, style),)),
                timeout=min(timeout, 120.0),
                max_attempts=2,
                wait=time.sleep,
            )
            wav, _ = to_wav(result)
            info = inspect_wav_bytes(wav)
            write_atomic(path, wav)
            write_json_atomic(path.with_suffix(".json"), {**base, "text": text, "effective_style": style,
                                                          "provider_usage": result.usage, **info.to_dict()})  # fmt: skip
        self._remember_success(model, "single_request")
        return {**base, "cached": False, "provider_usage": result.usage, **info.to_dict()}

    def preview_file(self, preview_id: str):
        path = safe_join(self.layout.root, "previews", f"{preview_id}.wav")
        return path if path.is_file() else None

    # -- settings ----------------------------------------------------------------------

    def settings_view(self) -> dict[str, Any]:
        c = self.config
        return {
            "preferences": self.settings.values(c),
            "google": {
                "auth_mode": c.auth_mode,
                "google_project": c.google_project,
                "google_location": c.google_location,
            },
            "output_folder": {
                "path": str(self.layout.base),
                "display_path": display_folder(self.layout.base),
                "is_default": self.layout.base == self.layout.root,
                "available": self.layout.base.is_dir(),
            },
            "server": {
                "host": c.host,
                "port": c.port,
                "data_root": str(c.data_root),
                "env_file": str(c.env_file),
            },
            "credentials": self._provider.credential_status(),
            "keyring_available": keyring_available(),
            "managed_by_environment": sorted(
                [k for k, v in ENV_FIELDS.items() if v in c.env_locked]
                + (["api_key"] if "GEMINI_API_KEY" in c.env_locked else [])
            ),
            "configured_models": list(c.models),
            "ffmpeg_available": ffmpeg_path() is not None,
        }

    def update_settings(self, data: SettingsUpdate) -> dict[str, Any]:
        changes = data.model_dump(exclude_unset=True)
        if changes.get("default_voice_id"):
            ref = changes["default_voice_id"]
            language = self.voices.get(ref)["language"] if not ref.startswith("google:") else "en-US"
            self.voices.resolve(ref, language)
        moved = None
        if "output_folder" in changes:
            moved = move_output_folder(self.db, self.layout, changes.pop("output_folder"))
        # Null clears an optional preference and is ignored for everything else.
        nullable = {"default_voice_id", "default_model", "google_project"}
        changes = {k: v for k, v in changes.items() if v is not None or k in nullable}
        restart = self.settings.update(self.config, changes)
        if changes.keys() & {"auth_mode", "google_project", "google_location"}:
            self._reload()
        return {**self.settings_view(), "restart_required": restart, "moved": moved}

    def set_credentials(self, data: CredentialUpdate) -> dict[str, Any]:
        stored = store_api_key(self.config, data.api_key, data.storage)
        self._reload()
        return {"stored_in": stored, "credentials": self._provider.credential_status()}

    def clear_credentials(self) -> dict[str, Any]:
        delete_api_key(self.config)
        self._reload()
        return {"credentials": self._provider.credential_status()}

    def design_voice(self, data: VoiceDesign) -> dict[str, Any]:
        model = data.model or self._default_model()
        if model not in self.config.models:
            raise ValidationFailed(f"Unknown model {model!r}.", code="invalid_model")
        made = self.voices.design(data, model)
        self._remember_success(model, "voice_design")
        return made

    # -- overview ------------------------------------------------------------------------

    def health(self) -> dict[str, Any]:
        return {
            "status": "ok",
            "app": "ai-voice-studio",
            "version": __version__,
            "data_root": str(self.config.data_root),
        }

    def overview(self) -> dict[str, Any]:
        projects = self.projects.list(include_archived=True)
        return {
            **self.health(),
            "project_count": sum(not p["archived"] for p in projects),
            "archived_project_count": sum(p["archived"] for p in projects),
            "voice_profile_count": len(self.voices.list()),
            "active_jobs": [
                j
                for j in self.engine.list(None, None, 20, 0)["items"]
                if j["status"] in ("queued", "running")
            ],
            "recent_jobs": self.engine.list(None, None, 8, 0)["items"],
            "recent_audio": self.library.search(limit=6)["items"],
            "usage": self.library.usage(),
            "credentials": self._provider.credential_status(),
            "ffmpeg_available": ffmpeg_path() is not None,
        }
