"""Turn a resolved scene into validated audio bytes: provider calls, retries, assembly."""

from __future__ import annotations

import hashlib
import json
import logging
import random
import re
import threading
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from ..audio import AudioInfo, concatenate, inspect_wav_bytes, wrap_pcm16
from ..errors import InvalidAudio, StudioError
from ..providers.base import SpeechRequest, SpeechResult, SpeechTurn, TTSProvider

log = logging.getLogger(__name__)
DOCUMENTED_PCM_RATE = 24000
MAX_BACKOFF = 60.0
PACE_STYLE = {"slow": "speaking slowly", "normal": "", "fast": "speaking rapidly"}


def effective_style(style: str, pace: str) -> str:
    """Gemini has no numeric pace control; its documentation expresses pace through style."""
    return ", ".join(p for p in (style.strip().rstrip(".,;"), PACE_STYLE[pace]) if p)


def fingerprint(value: Any) -> str:
    canonical = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


def to_wav(result: SpeechResult) -> tuple[bytes, dict[str, Any]]:
    """Return WAV bytes plus how the header was obtained. Samples are never altered."""
    if result.data[:4] == b"RIFF":
        return result.data, {"provider_mime_type": result.mime_type or "audio/wav", "header": "provider"}
    mime = result.mime_type.lower()
    if not re.match(r"audio/(l16|pcm)\b", mime):
        raise InvalidAudio(
            f"The provider returned an unsupported audio type: {result.mime_type or 'unspecified'}."
        )
    declared = re.search(r"rate=(\d+)", mime)
    rate = result.sample_rate or (int(declared[1]) if declared else None)
    info = {
        "provider_mime_type": result.mime_type,
        "header": "added_locally",
        "sample_rate_source": "provider" if rate else "provider_documentation",
    }
    return wrap_pcm16(result.data, rate or DOCUMENTED_PCM_RATE, result.channels or 1), info


@dataclass
class Rendered:
    wav: bytes
    info: AudioInfo
    originals: list[tuple[str, bytes]]  # provider bytes, kept when they differ from the output
    strategy: str
    delivery: list[dict[str, Any]]
    usage: list[dict[str, Any]]
    timings: list[dict[str, Any]] | None


class Renderer:
    def __init__(self, provider: Callable[[], TTSProvider], backoff_base: float = 1.0) -> None:
        self.provider = provider
        self.backoff_base = backoff_base
        self._slots = threading.BoundedSemaphore(8)

    def call(
        self,
        request: SpeechRequest,
        *,
        timeout: float,
        max_attempts: int,
        wait: Callable[[float], None],
        on_attempt: Callable[[], None] = lambda: None,
    ) -> SpeechResult:
        """One provider request with bounded retries. `wait` sleeps, and raises if cancelled."""
        attempt = 0
        while True:
            attempt += 1
            wait(0)
            on_attempt()
            try:
                with self._slots:
                    return self.provider().synthesize(request, timeout)
            except StudioError as exc:
                if not exc.retryable or attempt >= max_attempts or (exc.retry_after or 0) > 2 * MAX_BACKOFF:
                    raise
                delay = min(MAX_BACKOFF, self.backoff_base * 2 ** (attempt - 1)) * random.uniform(0.5, 1.0)  # noqa: S311
                delay = max(delay, exc.retry_after or 0)
                log.warning(
                    "Attempt %d/%d failed (%s); retrying in %.1fs", attempt, max_attempts, exc.code, delay
                )
                wait(delay)

    def render(self, turns: list[dict[str, Any]], model: str, gap_ms: int, **call_options: Any) -> Rendered:
        speech = tuple(
            SpeechTurn(t["text"], t["provider_voice_id"], t["effective_style"], t.get("speaker"))
            for t in turns
        )
        whole = SpeechRequest(model, speech)
        if len(speech) == 1 or self.provider().supports_native_dialogue(whole):
            result = self.call(whole, **call_options)
            wav, delivery = to_wav(result)
            info = inspect_wav_bytes(wav)
            changed = delivery["header"] != "provider"
            return Rendered(
                wav=wav,
                info=info,
                originals=[("provider.pcm", result.data)] if changed else [],
                strategy="single_request" if len(speech) == 1 else "native_two_speaker",
                delivery=[delivery],
                usage=[result.usage] if result.usage else [],
                timings=None,
            )

        wavs, originals, deliveries, usage = [], [], [], []
        for index, turn in enumerate(speech, 1):
            result = self.call(SpeechRequest(model, (turn,)), **call_options)
            wav, delivery = to_wav(result)
            inspect_wav_bytes(wav)
            wavs.append(wav)
            deliveries.append(delivery)
            suffix = "wav" if delivery["header"] == "provider" else "pcm"
            originals.append((f"turn_{index:03d}.{suffix}", result.data))
            if result.usage:
                usage.append(result.usage)
        joined = concatenate(wavs, gap_ms)
        timings, cursor = [], 0.0
        for index, (turn, wav) in enumerate(zip(speech, wavs, strict=True), 1):
            info = inspect_wav_bytes(wav)
            end = cursor + info.duration_seconds
            timings.append(
                {
                    "turn": index,
                    "speaker": turn.speaker,
                    "start_seconds": round(cursor, 3),
                    "end_seconds": round(end, 3),
                }
            )
            cursor = end + int(info.sample_rate * gap_ms / 1000) / info.sample_rate
        return Rendered(
            joined, inspect_wav_bytes(joined), originals, "turn_by_turn", deliveries, usage, timings
        )
