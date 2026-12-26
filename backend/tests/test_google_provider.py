"""The adapter against a local HTTP server, through the real SDK."""

from __future__ import annotations

import google.auth
import google.auth.exceptions
import pytest
from fake_google import GOOD_KEY
from google.oauth2.credentials import Credentials
from voice_studio.errors import MissingCredentials, ProviderAuthError, ProviderTimeout, ProviderUnavailable
from voice_studio.providers.base import SpeechRequest, SpeechTurn
from voice_studio.providers.google import GoogleProvider

HELLO = SpeechRequest("gemini-3.8-flash-tts", (SpeechTurn("Hello", "Kore", "cheerful"),))
DUO = SpeechRequest(
    "gemini-3.8-flash-tts", (SpeechTurn("Hi", "Kore", "", "Ann"), SpeechTurn("Yo", "Puck", "dry", "Ben"))
)


@pytest.fixture
def cloud(google, no_credentials, monkeypatch):
    monkeypatch.setattr("google.auth.default", lambda scopes=None: (Credentials("test-token"), "p"))
    return GoogleProvider(project="my-project", base_url=google.url)


def test_api_key_request_shape(google, no_credentials):  # noqa: F811
    provider = GoogleProvider(api_key=GOOD_KEY, base_url=google.url)
    result = provider.synthesize(HELLO, 10)
    assert result.data[:4] == b"RIFF" and result.usage["total_output_tokens"] == 50
    assert google.requests[-1]["path"] == "/v1beta/interactions"
    assert google.bodies[-1] == {
        "model": "gemini-3.8-flash-tts",
        "input": [{"type": "user_input", "content": [{
            "type": "text", "text": "Hello", "annotations": [{"type": "speech_metadata", "style": "cheerful"}]}]}],
        "response_format": {"type": "audio"},
        "generation_config": {"speech_config": [{"voice": "Kore"}]},
        "store": False,
    }  # fmt: skip


def test_google_cloud_request_shape(cloud, google):  # noqa: F811
    assert cloud.mode == "adc"
    result = cloud.synthesize(DUO, 10)
    assert result.data[:4] == b"RIFF" and result.usage["total_token_count"] == 18
    path = google.requests[-1]["path"]
    assert path.endswith(
        "/projects/my-project/locations/global/publishers/google/models/gemini-3.8-flash-tts:generateContent"
    )
    body = google.bodies[-1]
    assert body["contents"][0]["parts"][1] == {
        "text": "Yo",
        "speechMetadata": {"speaker": "Ben", "style": "dry"},
    }
    speakers = body["generationConfig"]["speechConfig"]["multiSpeakerVoiceConfig"]["speakerVoiceConfigs"]
    # The SDK sends this one field in snake_case; protobuf JSON accepts both spellings.
    assert speakers[0] == {"speaker": "Ann", "voiceConfig": {"prebuiltVoiceConfig": {"voice_name": "Kore"}}}


def test_missing_adc_is_actionable(no_credentials, monkeypatch):
    def nothing(scopes=None):
        raise google.auth.exceptions.DefaultCredentialsError("none")

    monkeypatch.setattr("google.auth.default", nothing)
    with pytest.raises(MissingCredentials) as caught:
        GoogleProvider(project="my-project").synthesize(HELLO, 5)
    assert "gcloud auth application-default login" in caught.value.hint


def test_failures_are_classified(google, no_credentials):  # noqa: F811
    with pytest.raises(ProviderAuthError):
        GoogleProvider(api_key="nope" * 6, base_url=google.url).synthesize(HELLO, 5)
    provider = GoogleProvider(api_key=GOOD_KEY, base_url=google.url)
    google.delay = 1.0
    with pytest.raises(ProviderTimeout):
        provider.synthesize(HELLO, 0.2)
    with pytest.raises(ProviderUnavailable):
        GoogleProvider(api_key=GOOD_KEY, base_url="http://127.0.0.1:9").synthesize(HELLO, 5)


def test_keys_are_redacted():
    provider = GoogleProvider(api_key=GOOD_KEY)
    text = provider._redact(f"bad {GOOD_KEY} and AIza{'x' * 35}")
    assert text == "bad [redacted] and [redacted]"
    assert GOOD_KEY not in str(provider.credential_status())


def test_offline_check_is_unknown_not_unavailable(no_credentials):
    report = GoogleProvider(api_key=GOOD_KEY, base_url="http://127.0.0.1:9").check(("a", "b"))
    assert not report.connected and report.error["code"] == "provider_unavailable"
    assert {c.status for c in [*report.models.values(), *report.features.values()]} == {"unknown"}
