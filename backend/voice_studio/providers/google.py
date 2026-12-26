"""Google Gemini TTS adapter. All knowledge of Google's API lives in this file.

Two access paths, which are NOT interchangeable:

* Gemini API with an AI Studio key: Interactions API, version v1beta
  (google-genai >= 3 defaults to v1, where the TTS models return 404).
* Google Cloud (Gemini Enterprise Agent Platform) with Application Default
  Credentials: generate_content through an enterprise client, location "global".

Sources, read 2026-12-26: https://aistudio.google.com/docs/speech-generation,
.../docs/voice-design, .../docs/models/gemini-3.8-flash-tts. The Google Cloud
page could only be consulted through search extracts; see docs/ARCHITECTURE.md.
"""

from __future__ import annotations

import base64
import binascii
import logging
import re
import threading
from typing import Any

import google.auth
import google.auth.exceptions
from google import genai
from google.genai import _interactions as gi
from google.genai import errors as genai_errors
from google.genai import types

from ..db import now_iso
from ..errors import (
    CapabilityUnavailable,
    MissingCredentials,
    ProviderAuthError,
    ProviderError,
    ProviderInvalidRequest,
    ProviderNoAudio,
    ProviderNotFound,
    ProviderPermissionError,
    ProviderRateLimited,
    ProviderTimeout,
    ProviderUnavailable,
    StudioError,
)
from .base import CapabilityReport, Check, DesignedVoice, ProviderVoice, SpeechRequest, SpeechResult

log = logging.getLogger(__name__)

# The 30 prebuilt voices published in Google's speech-generation guide. Used
# only when the live catalogue cannot be read, and labelled as documentation.
DOCUMENTED_VOICES = {
    "Zephyr": "Bright", "Puck": "Upbeat", "Charon": "Informative", "Kore": "Firm", "Fenrir": "Excitable",
    "Leda": "Youthful", "Orus": "Firm", "Aoede": "Breezy", "Callirrhoe": "Easy-going", "Autonoe": "Bright",
    "Enceladus": "Breathy", "Iapetus": "Clear", "Umbriel": "Easy-going", "Algieba": "Smooth",
    "Despina": "Smooth", "Erinome": "Clear", "Algenib": "Gravelly", "Rasalgethi": "Informative",
    "Laomedeia": "Upbeat", "Achernar": "Soft", "Alnilam": "Firm", "Schedar": "Even", "Gacrux": "Mature",
    "Pulcherrima": "Forward", "Achird": "Friendly", "Zubenelgenubi": "Casual", "Vindemiatrix": "Gentle",
    "Sadachbia": "Lively", "Sadaltager": "Knowledgeable", "Sulafat": "Warm",
}  # fmt: skip

CUSTOM_VOICE_PREFIXES = ("voice_", "voicekey_")
AI_STUDIO_HINT = "Create a key at https://aistudio.google.com/apikey, then run `voice setup`. See docs/GOOGLE_AUTH_SETUP.md."
ADC_HINT = (
    "Run `gcloud auth application-default login`, set GOOGLE_CLOUD_PROJECT, enable the Gemini Enterprise "
    "(Vertex AI) API and billing. See docs/GOOGLE_AUTH_SETUP.md."
)
CLOUD_SCOPE = "https://www.googleapis.com/auth/cloud-platform"
CHECK_TIMEOUT = 15.0
FEATURES = ("speech_generation", "native_two_speaker_dialogue", "voice_catalogue", "voice_design")


class GoogleProvider:
    name = "google"

    def __init__(
        self,
        *,
        api_key: str | None = None,
        api_key_source: str | None = None,
        project: str | None = None,
        location: str = "global",
        auth_mode: str = "auto",
        base_url: str | None = None,
    ) -> None:
        self._api_key = api_key
        self._key_source = api_key_source
        self._project = project
        self._location = location
        self._base_url = base_url
        self.mode = auth_mode if auth_mode != "auto" else ("adc" if project and not api_key else "api_key")
        self._client: genai.Client | None = None
        self._lock = threading.Lock()

    # -- credentials -------------------------------------------------------

    @property
    def configured(self) -> bool:
        return bool(self._api_key) if self.mode == "api_key" else bool(self._project)

    def credential_status(self) -> dict[str, Any]:
        """Describe the credentials without revealing any part of them."""
        return {
            "mode": self.mode,
            "configured": self.configured,
            "source": self._key_source if self.mode == "api_key" else "application_default_credentials",
            "project": self._project if self.mode == "adc" else None,
            "location": self._location if self.mode == "adc" else None,
            "api": "Gemini API (AI Studio key)"
            if self.mode == "api_key"
            else "Google Cloud Agent Platform (ADC)",
        }

    def _get_client(self) -> genai.Client:
        with self._lock:
            if self._client is not None:
                return self._client
            # Retries are handled by the job engine; never let the SDK multiply them.
            options: dict[str, Any] = {"retry_options": types.HttpRetryOptions(attempts=1)}
            if self._base_url:
                options["base_url"] = self._base_url
            if self.mode == "api_key":
                if not self._api_key:
                    raise MissingCredentials(
                        "No Gemini API key is configured.",
                        hint=f"{AI_STUDIO_HINT} To use Google Cloud instead: {ADC_HINT}",
                    )
                options["api_version"] = "v1beta"
                self._client = genai.Client(
                    enterprise=False, api_key=self._api_key, http_options=types.HttpOptions(**options)
                )
            else:
                if not self._project:
                    raise MissingCredentials(
                        "No Google credentials are configured.",
                        hint=f"{AI_STUDIO_HINT} For Google Cloud: {ADC_HINT}",
                    )
                try:
                    credentials, _ = google.auth.default(scopes=[CLOUD_SCOPE])
                except google.auth.exceptions.GoogleAuthError as exc:
                    raise MissingCredentials(
                        "Application Default Credentials were not found.", hint=ADC_HINT
                    ) from exc
                self._client = genai.Client(
                    enterprise=True,
                    project=self._project,
                    location=self._location,
                    credentials=credentials,
                    http_options=types.HttpOptions(**options),
                )
            return self._client

    # -- synthesis -----------------------------------------------------------

    def supports_native_dialogue(self, request: SpeechRequest) -> bool:
        """One request takes exactly two speakers, prebuilt voices only."""
        voices = request.speakers
        return len(voices) == 2 and not any(v.startswith(CUSTOM_VOICE_PREFIXES) for v in voices.values())

    def synthesize(self, request: SpeechRequest, timeout: float) -> SpeechResult:
        if len(request.turns) > 1 and not self.supports_native_dialogue(request):
            raise ProviderInvalidRequest("This dialogue must be generated one turn at a time.")
        client = self._get_client()
        try:
            if self.mode == "api_key":
                return self._interactions(client, request, timeout)
            return self._generate_content(client, request, timeout)
        except StudioError:
            raise
        except Exception as exc:
            raise self._translate(exc) from exc

    def _interactions(self, client: genai.Client, request: SpeechRequest, timeout: float) -> SpeechResult:
        dialogue = len(request.turns) > 1
        content = []
        for turn in request.turns:
            item: dict[str, Any] = {"type": "text", "text": turn.text}
            note = {"speaker": turn.speaker if dialogue else None, "style": turn.style}
            note = {k: v for k, v in note.items() if v}
            if note:
                item["annotations"] = [{"type": "speech_metadata", **note}]
            content.append(item)
        speech: Any = (
            {"speakers": [{"speaker": s, "voice": v} for s, v in request.speakers.items()]}
            if dialogue
            else [{"voice": request.turns[0].voice}]
        )
        result: Any = client.interactions.create(
            model=request.model,
            input=[{"type": "user_input", "content": content}],
            response_format={"type": "audio"},
            generation_config={"speech_config": speech},
            store=False,  # do not keep the user's scripts on Google's side
            timeout=timeout,
        )
        if result.status not in (None, "completed"):
            raise ProviderNoAudio(
                f"The provider finished with status {str(result.status)!r}, so the audio may be incomplete.",
                hint="Shorten the text or simplify the style, then try again.",
            )
        audio = result.output_audio
        if audio is None or not audio.data:
            raise _no_audio()
        usage = result.usage.model_dump(mode="json", exclude_none=True) if result.usage else None
        return SpeechResult(
            _decode(audio.data), str(audio.mime_type or ""), audio.sample_rate, audio.channels, usage or None
        )

    def _generate_content(self, client: genai.Client, request: SpeechRequest, timeout: float) -> SpeechResult:
        dialogue = len(request.turns) > 1

        def voice(value: str) -> types.VoiceConfig:
            if value.startswith(CUSTOM_VOICE_PREFIXES):
                return types.VoiceConfig(voice=value)
            return types.VoiceConfig(prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=value))

        parts = []
        for turn in request.turns:
            speaker = turn.speaker if dialogue else None
            note = (
                types.SpeechMetadata(speaker=speaker, style=turn.style or None)
                if speaker or turn.style
                else None
            )
            parts.append(types.Part(text=turn.text, speech_metadata=note))
        speech = (
            types.SpeechConfig(
                multi_speaker_voice_config=types.MultiSpeakerVoiceConfig(
                    speaker_voice_configs=[
                        types.SpeakerVoiceConfig(speaker=s, voice_config=voice(v))
                        for s, v in request.speakers.items()
                    ]
                )
            )
            if dialogue
            else types.SpeechConfig(voice_config=voice(request.turns[0].voice))
        )
        response = client.models.generate_content(
            model=request.model,
            contents=types.Content(role="user", parts=parts),
            config=types.GenerateContentConfig(
                response_modalities=["AUDIO"],
                speech_config=speech,
                http_options=types.HttpOptions(timeout=int(timeout * 1000)),
            ),
        )
        candidate = response.candidates[0] if response.candidates else None
        reason = candidate.finish_reason if candidate else None
        if reason not in (None, types.FinishReason.STOP):
            raise ProviderNoAudio(
                f"The provider stopped early ({reason.value}), so the audio may be incomplete.",
                hint="Shorten or rephrase the text, then try again.",
            )
        blobs = [
            p.inline_data
            for p in (candidate.content.parts if candidate and candidate.content else None) or []
            if p.inline_data and p.inline_data.data
        ]
        if not blobs:
            raise _no_audio()
        if len(blobs) > 1:
            raise ProviderError(
                "The provider returned several audio parts, which is not a documented response."
            )
        usage = (
            response.usage_metadata.model_dump(mode="json", exclude_none=True)
            if response.usage_metadata
            else None
        )
        return SpeechResult(blobs[0].data, blobs[0].mime_type or "", None, None, usage or None)

    # -- voices --------------------------------------------------------------

    def documented_voices(self) -> list[ProviderVoice]:
        return [
            ProviderVoice(id=n, name=n, description=d, source="documentation")
            for n, d in DOCUMENTED_VOICES.items()
        ]

    def list_voices(self) -> list[ProviderVoice]:
        client = self._get_client()
        voices: list[ProviderVoice] = []
        token: str | None = None
        try:
            for _ in range(20):
                page = client.voices.list(
                    page_size=1000, timeout=CHECK_TIMEOUT, **({"page_token": token} if token else {})
                )
                for v in page.voices or []:
                    if v.id:
                        voices.append(
                            ProviderVoice(
                                id=v.id,
                                name=v.display_name or v.id,
                                description=v.description or v.persona or DOCUMENTED_VOICES.get(v.id, ""),
                                language=v.language_code,
                                accent=v.accent,
                                gender=v.gender,
                                pitch=str(v.pitch) if v.pitch else None,
                                kind=str(v.type),
                            )
                        )
                token = page.next_page_token
                if not token:
                    break
        except Exception as exc:
            raise self._translate(exc) from exc
        return voices

    def design_voice(
        self, *, prompt: str, name: str, language: str, gender: str | None, model: str, base_voice: str | None
    ) -> DesignedVoice:
        client = self._get_client()
        prompted = {"input": prompt, **({"base_voice": base_voice} if base_voice else {})}
        voice: Any = {
            "type": "prompted",
            "model": model,
            "display_name": name,
            "language_code": language,
            "prompted": prompted,
            **({"gender": gender} if gender else {}),
        }
        try:
            created = client.voices.create(store=True, voice=voice, timeout=180.0)
        except Exception as exc:
            error = self._translate(exc)
            if isinstance(error, ProviderPermissionError | ProviderNotFound):
                raise CapabilityUnavailable(
                    f"Voice design is not available with these credentials: {error.message}", hint=error.hint
                ) from exc
            raise error from exc
        if not created.id:
            raise ProviderError("The provider did not return a voice id.")
        sample = created.sample_audio
        result = None
        if sample is not None and sample.data:
            result = SpeechResult(_decode(sample.data), str(sample.mime_type or ""), None, None, None)
        return DesignedVoice(created.id, result)

    def delete_voice(self, provider_voice_id: str) -> None:
        client = self._get_client()
        try:
            client.voices.delete(id=provider_voice_id, timeout=CHECK_TIMEOUT)
        except Exception as exc:
            error = self._translate(exc)
            if not isinstance(error, ProviderNotFound):
                raise error from exc

    # -- capability check ------------------------------------------------------

    def check(self, models: tuple[str, ...]) -> CapabilityReport:
        """Probe with free read-only calls. Generation itself is only proven by a smoke test."""
        report = CapabilityReport(self.name, self.credential_status(), connected=False, checked_at=now_iso())
        fatal: StudioError | None = None
        try:
            client = self._get_client()
        except StudioError as exc:
            fatal = exc
        else:
            for model in models:
                try:
                    client.models.get(
                        model=model,
                        config=types.GetModelConfig(
                            http_options=types.HttpOptions(timeout=int(CHECK_TIMEOUT * 1000))
                        ),
                    )
                    report.models[model] = Check("verified", "The model is visible to these credentials.")
                    report.connected = True
                except Exception as exc:
                    error = self._translate(exc)
                    if isinstance(error, MissingCredentials | ProviderAuthError):
                        fatal = error
                        break
                    if isinstance(error, ProviderTimeout | ProviderUnavailable):
                        # Offline: do not wait for the same timeout once per model.
                        report.error = error.to_dict()
                        report.connected = False
                        report.models = {m: Check("unknown", error.message) for m in models}
                        for feature in FEATURES:
                            report.features[feature] = Check(
                                "unknown", error.message, preview=feature == "voice_design"
                            )
                        return report
                    if error.retryable:
                        report.models[model] = Check("unknown", error.message)
                    else:
                        report.models[model] = Check("unavailable", error.message)
                        report.connected = report.connected or isinstance(error, ProviderNotFound)
                    report.error = report.error or error.to_dict()
        if fatal is not None:
            report.connected = False
            report.error = fatal.to_dict()
            report.models = {m: Check("unavailable", fatal.message) for m in models}
            for feature in (
                "speech_generation",
                "native_two_speaker_dialogue",
                "voice_catalogue",
                "voice_design",
            ):
                report.features[feature] = Check(
                    "unavailable", fatal.message, preview=feature == "voice_design"
                )
            return report

        usable = any(c.status == "verified" for c in report.models.values())
        generation = (
            Check("documented", "Run a smoke test to verify it with these credentials (uses a little quota).")
            if usable
            else Check("unavailable", "None of the configured models is accessible.")
        )
        report.features["speech_generation"] = generation
        report.features["native_two_speaker_dialogue"] = Check(
            generation.status,
            "Exactly two speakers with prebuilt voices; other dialogue is generated turn by turn.",
        )
        try:
            count = len(self.list_voices())
            report.features["voice_catalogue"] = Check("verified", f"{count} voices listed.")
            report.features["voice_design"] = Check(
                "documented",
                "The Voices API is reachable. Creating a voice has not been tested with these credentials.",
                preview=True,
            )
        except StudioError as error:
            status = "unknown" if error.retryable else "unavailable"
            report.features["voice_catalogue"] = Check(
                status, f"{error.message} The documented prebuilt voices are shown instead."
            )
            report.features["voice_design"] = Check(status, f"Voices API: {error.message}", preview=True)
        return report

    # -- errors ----------------------------------------------------------------

    def _translate(self, exc: Exception) -> StudioError:
        if isinstance(exc, StudioError):
            return exc
        if isinstance(exc, google.auth.exceptions.TransportError):
            return ProviderUnavailable("Could not reach Google's authentication service.")
        if isinstance(exc, google.auth.exceptions.GoogleAuthError):
            return ProviderAuthError("Google rejected the Application Default Credentials.", hint=ADC_HINT)

        status: int | None = None
        body: Any = None
        if isinstance(exc, genai_errors.APIError):
            status, body = exc.code, exc.details
        elif isinstance(exc, gi.APIError):
            if isinstance(exc, gi.APITimeoutError):
                return ProviderTimeout("The request to Google timed out.")
            if isinstance(exc, gi.APIConnectionError):
                return ProviderUnavailable("Could not connect to Google.")
            status, body = exc.status_code, exc.body
        else:
            kind = type(exc).__name__
            if "Timeout" in kind:
                return ProviderTimeout("The request to Google timed out.")
            if any(word in kind for word in ("Connect", "Network", "Protocol", "ReadError", "WriteError")):
                return ProviderUnavailable("Could not connect to Google.")
            log.error("Unexpected provider failure: %s: %s", kind, self._redact(str(exc)))
            return ProviderError(f"Unexpected provider failure ({kind}). See the server log.")

        response = getattr(exc, "response", None)
        message = self._redact(_message(body) or str(exc))[:500]
        details = {"http_status": status}
        lowered = message.lower()
        login_hint = AI_STUDIO_HINT if self.mode == "api_key" else ADC_HINT
        if status == 401 or (status in (400, 403) and ("api key" in lowered or "api_key" in lowered)):
            return ProviderAuthError(
                f"Google rejected the credentials: {message}", hint=login_hint, details=details
            )
        if status == 403:
            return ProviderPermissionError(
                f"Google denied access: {message}", hint=login_hint, details=details
            )
        if status == 404:
            return ProviderNotFound(
                f"Google could not find the model or voice: {message}",
                hint="Run `voice models` and `voice voices` to see what these credentials can use.",
                details=details,
            )
        if status == 429:
            return ProviderRateLimited(
                f"Google rate limit or quota reached: {message}",
                hint="Wait and resume the job, lower the concurrency, or raise your quota.",
                details=details,
                retry_after=_retry_after(response, body),
                # A spent daily quota will not recover within our backoff window.
                retryable=not re.search(r"per[ _-]?day", str(body), re.I),
            )
        if status in (408, 504):
            return ProviderTimeout(f"Google timed out: {message}", details=details)
        if status is not None and status >= 500:
            return ProviderUnavailable(f"Google had a temporary problem: {message}", details=details,
                                       retry_after=_retry_after(response, body))  # fmt: skip
        return ProviderInvalidRequest(f"Google rejected the request: {message}", details=details)

    def _redact(self, text: str) -> str:
        if self._api_key:
            text = text.replace(self._api_key, "[redacted]")
        return re.sub(r"AIza[\w-]{20,}|AQ\.[\w-]{20,}|ya29\.[\w.-]+", "[redacted]", text)


def _no_audio() -> ProviderNoAudio:
    return ProviderNoAudio(
        "The provider answered without any audio.",
        hint="The text may have been declined, or read as instructions. Rephrase it and keep directions in the style field.",
    )


def _decode(data: str | bytes) -> bytes:
    if isinstance(data, bytes) and data[:4] == b"RIFF":
        return data
    try:
        return base64.b64decode(data, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ProviderError("The provider returned audio that is not valid base64.") from exc


def _message(body: Any) -> str | None:
    if isinstance(body, list) and body:
        body = body[0]
    if isinstance(body, dict):
        inner = body.get("error", body)
        if isinstance(inner, dict):
            return inner.get("message")
        return str(inner)
    return None


def _retry_after(response: Any, body: Any) -> float | None:
    header = getattr(response, "headers", {}).get("retry-after") if response is not None else None
    if header and str(header).strip().isdigit():
        return float(header)
    match = re.search(r"retryDelay['\"]?\s*:\s*['\"](\d+(?:\.\d+)?)s", str(body))
    return float(match[1]) if match else None
