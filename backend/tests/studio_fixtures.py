"""Shared fixtures: a clean installation, the fake Google API, and an API client."""

from __future__ import annotations

import time

import pytest
from fake_google import GOOD_KEY, FakeGoogle
from fastapi.testclient import TestClient
from voice_studio.api.app import create_app
from voice_studio.config import load_config
from voice_studio.services.studio import Studio

GOOGLE_VARS = (
    "GEMINI_API_KEY", "GOOGLE_API_KEY", "GOOGLE_CLOUD_PROJECT", "GOOGLE_CLOUD_LOCATION", "GOOGLE_GENAI_USE_VERTEXAI",
    "GOOGLE_GENAI_USE_ENTERPRISE", "GOOGLE_APPLICATION_CREDENTIALS", "GOOGLE_GEMINI_BASE_URL", "GOOGLE_VERTEX_BASE_URL",
    "VOICE_DATA_ROOT", "VOICE_PORT", "VOICE_HOST", "VOICE_MODELS", "VOICE_GOOGLE_AUTH_MODE", "VOICE_DEV_ORIGINS",
)  # fmt: skip


@pytest.fixture
def google():
    fake = FakeGoogle().start()
    yield fake
    fake.stop()


@pytest.fixture
def no_credentials(tmp_path, monkeypatch):
    """A clean installation that cannot see the developer's own .env, keyring or data."""
    for name in GOOGLE_VARS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("VOICE_DISABLE_KEYRING", "1")
    monkeypatch.setenv("VOICE_STUDIO_HOME", str(tmp_path))
    monkeypatch.setenv("VOICE_ENV_FILE", str(tmp_path / ".env"))
    return tmp_path


@pytest.fixture
def home(no_credentials, google, monkeypatch):
    """A clean installation with a working key stored in its .env file."""
    monkeypatch.setenv("GOOGLE_GEMINI_BASE_URL", google.url)
    (no_credentials / ".env").write_text(f"GEMINI_API_KEY={GOOD_KEY}\n")
    return no_credentials


class Api:
    """Test client that authenticates and can wait for jobs."""

    def __init__(self, client: TestClient, app) -> None:
        self.http = client
        self.app = app
        self.studio: Studio = app.state.studio
        self.headers = {"Authorization": f"Bearer {app.state.token}"}

    def __getattr__(self, method):
        def call(path, **kwargs):
            return getattr(self.http, method)(f"/api/v1{path}", headers=self.headers, **kwargs)

        return call

    def delete(self, path, **kwargs):
        return self.http.delete(f"/api/v1{path}", headers=self.headers, **kwargs)

    def wait(self, response, timeout: float = 15):
        body = response.json()
        assert response.status_code == 202, body
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            job = self.get(f"/jobs/{body['id']}").json()
            if job["status"] not in ("queued", "running"):
                return job
            time.sleep(0.02)
        raise AssertionError(f"job did not finish: {job}")

    def make(self, text="Hello there", **fields):
        job = self.wait(self.post("/generate", json={"text": text, "voice_id": "professor_alex", **fields}))
        assert job["status"] == "completed", job
        return self.get(f"/audio/{job['scenes'][0]['audio_id']}").json()


def make_api():
    studio = Studio(load_config(), backoff_base=0.01)
    app = create_app(studio=studio)
    return TestClient(app, base_url="http://127.0.0.1:8765"), app


@pytest.fixture
def api(home):
    client, app = make_api()
    with client:
        yield Api(client, app)


@pytest.fixture
def api_without_credentials(no_credentials):
    client, app = make_api()
    with client:
        yield Api(client, app)


@pytest.fixture
def manifest():
    return {
        "project_id": "science-education",
        "default_language": "en-US",
        "scenes": [
            {
                "id": "scene_001",
                "text": "Welcome to our science lesson!",
                "language": "en-US",
                "voice_id": "professor_alex",
                "style": "Warm, curious, educational documentary narration",
            },
            {
                "id": "scene_002",
                "text": "Tahukah kamu bagaimana alam semesta terbentuk?",
                "language": "id-ID",
                "voice_id": "narrator_indonesia",
                "style": "Friendly, enthusiastic, clear Indonesian narration",
            },
        ],
    }
