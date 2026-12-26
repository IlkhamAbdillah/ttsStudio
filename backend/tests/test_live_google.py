"""Opt-in: calls the real Google API with your own credentials and uses a little quota.

VOICE_LIVE_TESTS=1 pytest -m live
"""

from __future__ import annotations

import os

import pytest
from voice_studio.audio import inspect_wav_bytes
from voice_studio.config import load_config
from voice_studio.credentials import load_api_key
from voice_studio.providers.base import SpeechRequest, SpeechTurn
from voice_studio.services.rendering import to_wav
from voice_studio.services.studio import google_factory

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(
        os.environ.get("VOICE_LIVE_TESTS") != "1", reason="set VOICE_LIVE_TESTS=1 to call Google"
    ),
]


@pytest.fixture(scope="module")
def provider():
    config = load_config()
    provider = google_factory(config, *load_api_key(config))
    assert provider.configured, "run `voice setup` first"
    return provider, config.models


def test_models_and_voices(provider):
    google, models = provider
    report = google.check(models)
    assert report.connected, report.error
    assert {v.id for v in google.list_voices()} >= {"Kore", "Charon", "Achird"}


@pytest.mark.parametrize(
    ("voice", "text"),
    [
        ("Charon", "Welcome to our science lesson!"),
        ("Achird", "Tahukah kamu bagaimana alam semesta terbentuk?"),
    ],
)
def test_speech(provider, voice, text):
    google, models = provider
    request = SpeechRequest(models[0], (SpeechTurn(text, voice, "warm and friendly"),))
    info = inspect_wav_bytes(to_wav(google.synthesize(request, 120))[0])
    assert info.sample_rate == 24000 and info.duration_seconds > 0.5
