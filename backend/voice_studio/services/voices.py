"""Voice profiles, the provider catalogue, and voice resolution."""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select

from ..audio import inspect_wav_bytes
from ..db import Database, Setting, VoiceProfile
from ..errors import Conflict, InvalidVoice, LanguageMismatch, NotFound, StudioError
from ..paths import Layout, slugify, validate_id, write_atomic
from ..providers.base import ProviderVoice, TTSProvider
from ..schemas import VoiceCreate, VoiceDesign, VoiceDuplicate, VoiceUpdate
from .rendering import to_wav

log = logging.getLogger(__name__)
CATALOGUE_TTL = 600

# Installed once, on first run. Edit or delete them freely. The provider voices
# are documented Gemini prebuilt voices; the character text is ours.
STARTERS = [
    dict(id="professor_alex", name="Professor Alex", provider_voice_id="Charon", language="en-US",
         character_description="Knowledgeable, approachable science presenter.",
         default_style="Warm, curious, educational documentary narration", tags=["education", "narration"]),
    dict(id="narrator_indonesia", name="Narrator Indonesia", provider_voice_id="Achird", language="id-ID",
         character_description="Friendly Indonesian narrator for lessons.",
         default_style="Friendly, enthusiastic, clear Indonesian narration", tags=["education", "narration"]),
]  # fmt: skip


@dataclass(frozen=True)
class ResolvedVoice:
    provider: str
    provider_voice_id: str
    profile: dict[str, Any] | None  # snapshot, stored in metadata
    default_style: str = ""
    default_pace: str = "normal"
    language: str | None = None


def base_language(tag: str) -> str:
    return tag.split("-")[0].lower()


class VoiceService:
    def __init__(self, db: Database, layout: Layout, provider: Callable[[], TTSProvider]) -> None:
        self.db = db
        self.layout = layout
        self.provider = provider
        self._lock = threading.Lock()
        self._cache: tuple[float, dict[str, Any], list[ProviderVoice]] | None = None

    def seed(self) -> None:
        with self.db.session() as s:
            if s.get(Setting, "starters_installed"):
                return
            for item in STARTERS:
                s.add(VoiceProfile(provider="google", **item))
            s.add(Setting(key="starters_installed", value=True))

    # -- provider catalogue ----------------------------------------------------

    def invalidate(self) -> None:
        with self._lock:
            self._cache = None

    def catalogue(self, refresh: bool = False) -> tuple[dict[str, Any], list[ProviderVoice]]:
        """Live voices when reachable, otherwise the documented list, clearly labelled."""
        with self._lock:
            if self._cache and not refresh and time.monotonic() - self._cache[0] < CATALOGUE_TTL:
                return self._cache[1], self._cache[2]
            provider = self.provider()
            try:
                if not provider.configured:
                    raise StudioError("No Google credentials are configured.", code="missing_credentials")
                voices = provider.list_voices()
                info: dict[str, Any] = {"source": "live", "warning": None}
                self._cache = (time.monotonic(), info, voices)
            except StudioError as exc:
                voices = provider.documented_voices()
                info = {
                    "source": "documentation",
                    "warning": f"Showing the documented prebuilt voices only. {exc.message}",
                }
                ttl_left = 30 if exc.retryable else CATALOGUE_TTL
                self._cache = (time.monotonic() - CATALOGUE_TTL + ttl_left, info, voices)
            return info, voices

    def _provider_voice(self, voice_id: str) -> ProviderVoice:
        info, voices = self.catalogue()
        match = next((v for v in voices if v.id == voice_id), None)
        if match is None:
            # Always-documented voices stay valid even if a live listing omits them.
            match = next((v for v in self.provider().documented_voices() if v.id == voice_id), None)
        if match is None:
            hint = "Run `voice voices` to list valid provider voices (names are case-sensitive)."
            if info["source"] != "live":
                hint = f"The live catalogue is unavailable, so only documented voices can be used. {hint}"
            raise InvalidVoice(f"Unknown provider voice {voice_id!r}.", hint=hint)
        return match

    # -- profiles ----------------------------------------------------------------

    def _get(self, session, voice_id: str) -> VoiceProfile:
        row = session.get(VoiceProfile, voice_id)
        if row is None:
            raise NotFound(f"Voice profile {voice_id!r} does not exist.", hint="Run `voice voice list`.")
        return row

    def list(
        self, language: str | None = None, search: str | None = None, favorite: bool | None = None
    ) -> list[dict[str, Any]]:
        with self.db.session() as s:
            rows = s.scalars(
                select(VoiceProfile).order_by(VoiceProfile.favorite.desc(), VoiceProfile.name)
            ).all()
        out = []
        for row in rows:
            haystack = " ".join(
                [row.id, row.name, row.provider_voice_id, row.character_description, *row.tags]
            ).lower()
            if language and not _speaks(row, language):
                continue
            if search and search.lower() not in haystack:
                continue
            if favorite is not None and row.favorite != favorite:
                continue
            out.append(self.to_dict(row))
        return out

    def get(self, voice_id: str) -> dict[str, Any]:
        with self.db.session() as s:
            return self.to_dict(self._get(s, voice_id))

    def create(self, data: VoiceCreate) -> dict[str, Any]:
        voice = self._provider_voice(data.provider_voice_id)
        fields = data.model_dump(exclude={"id"})
        return self._insert(data.id, fields, kind="prebuilt" if voice.kind == "prebuilt" else "designed")

    def _insert(self, wanted_id: str | None, fields: dict[str, Any], **extra: Any) -> dict[str, Any]:
        with self.db.session() as s:
            row = VoiceProfile(id=self._new_id(s, wanted_id, fields["name"]), **fields, **extra)
            s.add(row)
            s.flush()
            return self.to_dict(row)

    @staticmethod
    def _new_id(session, wanted: str | None, name: str) -> str:
        if wanted:
            validate_id(wanted, "voice id")
            if session.get(VoiceProfile, wanted):
                raise Conflict(f"Voice profile {wanted!r} already exists.")
            return wanted
        base = slugify(name, "voice")[:58]
        candidate, n = base, 2
        while session.get(VoiceProfile, candidate):
            candidate, n = f"{base}-{n}", n + 1
        return candidate

    def update(self, voice_id: str, data: VoiceUpdate) -> dict[str, Any]:
        changes = {k: v for k, v in data.model_dump(exclude_unset=True).items() if v is not None}
        kind = None
        if "provider_voice_id" in changes:
            kind = (
                "prebuilt"
                if self._provider_voice(changes["provider_voice_id"]).kind == "prebuilt"
                else "designed"
            )
        with self.db.session() as s:
            row = self._get(s, voice_id)
            if kind and changes["provider_voice_id"] != row.provider_voice_id:
                row.kind, row.sample_path = kind, None
            for key, value in changes.items():
                setattr(row, key, value)
            s.flush()
            return self.to_dict(row)

    def duplicate(self, voice_id: str, data: VoiceDuplicate) -> dict[str, Any]:
        with self.db.session() as s:
            source = self._get(s, voice_id)
            skip = {"id", "name", "favorite", "created_at", "updated_at"}
            fields = {
                c.name: getattr(source, c.name) for c in VoiceProfile.__table__.columns if c.name not in skip
            }
            name = data.name or f"{source.name} (copy)"
            row = VoiceProfile(id=self._new_id(s, data.id, name), name=name, **fields)
            s.add(row)
            s.flush()
            return self.to_dict(row)

    def delete(self, voice_id: str, delete_provider_voice: bool = False) -> dict[str, Any]:
        """Remove a profile. The provider's copy of a designed voice is kept unless asked otherwise."""
        with self.db.session() as s:
            row = self._get(s, voice_id)
            provider_voice, kind = row.provider_voice_id, row.kind
            shared = s.scalar(
                select(VoiceProfile.id).where(
                    VoiceProfile.provider_voice_id == provider_voice, VoiceProfile.id != voice_id
                )
            )
        remote = False
        if delete_provider_voice:
            if kind != "designed":
                raise InvalidVoice("Only designed voices can be deleted at the provider.")
            if shared:
                raise Conflict(f"Profile {shared!r} still uses this provider voice.")
            self.provider().delete_voice(provider_voice)
            self.invalidate()
            remote = True
        with self.db.session() as s:
            row = s.get(VoiceProfile, voice_id)
            if row is not None:
                s.delete(row)
        return {"id": voice_id, "deleted": True, "provider_voice_deleted": remote}

    def design(self, data: VoiceDesign, model: str) -> dict[str, Any]:
        with self.db.session() as s:  # fail on a taken id before spending quota
            voice_id = self._new_id(s, data.id, data.name)
        designed = self.provider().design_voice(
            prompt=data.prompt, name=data.name, language=data.language, gender=data.gender,
            model=model, base_voice=data.base_voice,
        )  # fmt: skip
        self.invalidate()
        sample_path = None
        if designed.sample is not None:
            try:
                wav, _ = to_wav(designed.sample)
                inspect_wav_bytes(wav)
                path = self.layout.root / "voice_samples" / f"{designed.provider_voice_id}.wav"
                write_atomic(path, wav)
                sample_path = self.layout.relative(path)
            except StudioError as exc:
                log.warning("The voice was created, but its sample is unusable: %s", exc.message)
        fields = data.model_dump(exclude={"id", "prompt", "gender", "model", "base_voice"})
        fields["character_description"] = fields["character_description"] or data.prompt
        fields |= {"provider": "google", "provider_voice_id": designed.provider_voice_id}
        return self._insert(data.id and voice_id, fields, kind="designed", sample_path=sample_path)

    # -- resolution ----------------------------------------------------------------

    def resolve(self, ref: str, language: str) -> ResolvedVoice:
        if ref.startswith("google:"):
            voice = self._provider_voice(ref.removeprefix("google:"))
            return ResolvedVoice("google", voice.id, None)
        with self.db.session() as s:
            row = s.get(VoiceProfile, ref)
        if row is None:
            raise InvalidVoice(
                f"Unknown voice_id {ref!r}.",
                hint="Use a profile from `voice voice list`, or 'google:<name>' for a provider voice such as google:Kore.",
            )
        if not _speaks(row, language):
            raise LanguageMismatch(
                f"Voice {ref!r} is set up for {', '.join([row.language, *row.additional_languages])}, not {language}.",
                hint="Pick another voice, or add the language to this profile's additional languages.",
            )
        profile = {
            k: getattr(row, k)
            for k in (
                "id",
                "name",
                "kind",
                "language",
                "additional_languages",
                "accent",
                "character_description",
            )
        }
        return ResolvedVoice(
            row.provider, row.provider_voice_id, profile, row.default_style, row.default_pace, row.language
        )

    def sample(self, voice_id: str):
        with self.db.session() as s:
            row = self._get(s, voice_id)
        if not row.sample_path:
            raise NotFound("This voice has no stored sample.", hint="Generate a preview instead.")
        path = self.layout.absolute(row.sample_path)
        if not path.is_file():
            raise NotFound("The stored sample file is missing.")
        return path

    @staticmethod
    def to_dict(row: VoiceProfile) -> dict[str, Any]:
        out = {
            c.name: getattr(row, c.name) for c in VoiceProfile.__table__.columns if c.name != "sample_path"
        }
        return {**out, "has_sample": bool(row.sample_path)}


def _speaks(row: VoiceProfile, language: str) -> bool:
    return base_language(language) in {
        base_language(tag) for tag in [row.language, *row.additional_languages]
    }
