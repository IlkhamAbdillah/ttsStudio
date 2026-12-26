"""The contract between the application and any text-to-speech provider."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Literal, Protocol

# verified:    a real call with the current credentials succeeded
# documented:  the provider documents it, but these credentials have not exercised it
# unavailable: a real call was refused, or there is nothing to call with
# unknown:     the check itself could not complete (network, rate limit)
Status = Literal["verified", "documented", "unavailable", "unknown"]


@dataclass(frozen=True)
class SpeechTurn:
    text: str
    voice: str
    style: str = ""
    speaker: str | None = None


@dataclass(frozen=True)
class SpeechRequest:
    model: str
    turns: tuple[SpeechTurn, ...]

    @property
    def speakers(self) -> dict[str, str]:
        return {t.speaker: t.voice for t in self.turns if t.speaker}


@dataclass(frozen=True)
class SpeechResult:
    """Exactly what the provider returned, before any processing."""

    data: bytes
    mime_type: str
    sample_rate: int | None
    channels: int | None
    usage: dict[str, Any] | None


@dataclass(frozen=True)
class ProviderVoice:
    id: str
    name: str
    description: str = ""
    language: str | None = None
    accent: str | None = None
    gender: str | None = None
    pitch: str | None = None
    kind: str = "prebuilt"
    source: Literal["live", "documentation"] = "live"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Check:
    status: Status
    detail: str
    preview: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class CapabilityReport:
    provider: str
    credentials: dict[str, Any]
    connected: bool
    models: dict[str, Check] = field(default_factory=dict)
    features: dict[str, Check] = field(default_factory=dict)
    error: dict[str, Any] | None = None
    checked_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class DesignedVoice:
    provider_voice_id: str
    sample: SpeechResult | None


class TTSProvider(Protocol):
    name: str
    configured: bool

    def credential_status(self) -> dict[str, Any]: ...

    def synthesize(self, request: SpeechRequest, timeout: float) -> SpeechResult: ...

    def supports_native_dialogue(self, request: SpeechRequest) -> bool: ...

    def list_voices(self) -> list[ProviderVoice]: ...

    def documented_voices(self) -> list[ProviderVoice]: ...

    def check(self, models: tuple[str, ...]) -> CapabilityReport: ...

    def design_voice(
        self, *, prompt: str, name: str, language: str, gender: str | None, model: str, base_voice: str | None
    ) -> DesignedVoice: ...

    def delete_voice(self, provider_voice_id: str) -> None: ...
