from __future__ import annotations

import pytest
from voice_studio.audio import concatenate, inspect_wav_bytes
from voice_studio.errors import InvalidAudio, StudioError, UnsafePath
from voice_studio.paths import safe_join, validate_filename, validate_id


def post_batch(api, manifest):
    return api.post("/batches", json={"manifest": manifest, "create_project": True})


def test_duplicate_scene_ids(api, google, manifest):
    manifest["scenes"][1]["id"] = "SCENE_001"
    response = post_batch(api, manifest)
    assert response.status_code == 422
    assert "duplicate scene id" in response.json()["error"]["message"]
    assert google.generations == 0


def test_duplicate_output_names(api, manifest):
    manifest["scenes"][0]["output_filename"] = "Scene_002.wav"
    assert "duplicate output filename" in post_batch(api, manifest).json()["error"]["message"]


def test_all_invalid_scenes_are_reported_before_spending_quota(api, google, manifest):
    manifest["scenes"][0]["voice_id"] = "nobody"
    manifest["scenes"][1]["voice_id"] = "professor_alex"  # English voice, Indonesian text
    manifest["scenes"].append({"id": "ok", "text": "Fine", "voice_id": "google:Kore"})
    error = post_batch(api, manifest).json()["error"]
    assert error["code"] == "invalid_scenes"
    assert {s["scene_id"]: s["code"] for s in error["details"]["scenes"]} == {
        "scene_001": "invalid_voice",
        "scene_002": "voice_language_mismatch",
    }
    assert google.generations == 0


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"voice_id": "google:Nobody"}, "invalid_voice"),
        ({"model": "gemini-imaginary"}, "invalid_model"),
        ({"language": "fr-FR"}, "validation_error"),
        ({"text": "   "}, "validation_error"),
        ({"text": "x" * 8001}, "validation_error"),
        ({"output_filename": "../evil.wav"}, "unsafe_path"),
        ({"output_filename": "/etc/evil.wav"}, "unsafe_path"),
        ({"output_filename": "a.exe"}, "unsafe_path"),
        ({"output_filename": "..\\evil.wav"}, "unsafe_path"),
        ({"scene_id": "../evil"}, "validation_error"),
        ({"project_id": ".."}, "validation_error"),
        ({"project_id": "missing"}, "not_found"),
        ({"voice_id": None}, "invalid_voice"),
        ({"unknown_field": 1}, "validation_error"),
        ({"dialogue": [{"speaker": "A", "voice_id": "google:Kore", "text": "x"}]}, "validation_error"),
    ],
)
def test_bad_generate_requests(api, google, change, code):
    body = {"text": "Hello", "voice_id": "professor_alex", **change}
    error = api.post("/generate", json=body).json()["error"]
    assert error["code"] == code, error
    assert google.generations == 0


def test_missing_credentials(api_without_credentials):
    api = api_without_credentials
    response = api.post("/generate", json={"text": "Hello", "voice_id": "professor_alex"})
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "missing_credentials"
    report = api.get("/capabilities").json()
    assert not report["connected"]
    assert {f["status"] for f in report["features"].values()} == {"unavailable"}
    voices = api.get("/provider-voices").json()
    assert voices["source"] == "documentation" and voices["warning"] and len(voices["voices"]) == 30


@pytest.mark.parametrize("name", ["..", "a/b", "", "a" * 65, "con", ".hidden", "a b", "é"])
def test_bad_ids(name):
    with pytest.raises(UnsafePath):
        validate_id(name)


def test_file_names_and_joins(tmp_path):
    assert validate_filename("Lesson 1.final.wav", (".wav",))
    for bad in ("a..wav", "nul.wav", "a/b.wav", "a\0.wav", ".wav", " a.wav", "a .wav"):
        with pytest.raises(UnsafePath):
            validate_filename(bad, (".wav",))
    outside = tmp_path / "outside"
    outside.mkdir()
    root = tmp_path / "root"
    root.mkdir()
    (root / "link").symlink_to(outside)
    for parts in (("..", "outside"), ("link", "x"), ("/etc/passwd",)):
        with pytest.raises(UnsafePath):
            safe_join(root, *parts)


def test_wav_validation():
    from fake_google import tone, wav

    good = wav(tone(0.1))
    assert inspect_wav_bytes(good).frames == 2400
    for bad in (
        b"",
        b"not audio at all" * 10,
        good[:-100],
        wav(b""),
        wav(b"\0" * 4800),
        good[:20] + b"\x07\0" + good[22:],
    ):
        with pytest.raises(InvalidAudio):
            inspect_wav_bytes(bad)


def test_joining_handles_headers_and_formats():
    from fake_google import tone, wav

    a, b = wav(tone(0.1)), wav(tone(0.2))
    assert inspect_wav_bytes(concatenate([a, b], gap_ms=100)).frames == 2400 * 4
    with pytest.raises(InvalidAudio):
        concatenate([a, wav(tone(0.1, rate=16000), rate=16000)])


@pytest.mark.parametrize("host", ["0.0.0.0", "192.168.1.5", "example.com", "::"])
def test_public_bind_is_refused(no_credentials, monkeypatch, host):
    from voice_studio.config import load_config

    monkeypatch.setenv("VOICE_HOST", host)
    with pytest.raises(StudioError):
        load_config()


def test_env_file_updates_round_trip(tmp_path):
    from dotenv import dotenv_values
    from voice_studio.config import update_env_file

    path = tmp_path / ".env"
    path.write_text("# keep me\nA=1\nB=2\n")
    update_env_file(path, {"A": "it's a \\ test # x", "B": None, "C": "/data/dir"})
    assert dotenv_values(path) == {"A": "it's a \\ test # x", "C": "/data/dir"}
    assert "# keep me" in path.read_text()
    assert path.stat().st_mode & 0o777 == 0o600
    with pytest.raises(StudioError):
        update_env_file(path, {"A": "x\nGEMINI_API_KEY=evil"})


def test_shared_schemas_are_up_to_date(no_credentials):
    import json
    import runpy
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    build = runpy.run_path(str(root / "scripts" / "export_schemas.py"))["build"]
    for name, schema in build().items():
        stored = json.loads((root / "shared" / "schemas" / name).read_text("utf-8"))
        assert stored == schema, f"{name} is stale: run python scripts/export_schemas.py"


def test_example_manifests_are_valid():
    from pathlib import Path

    from voice_studio.schemas import BatchManifest

    for path in (Path(__file__).resolve().parents[2] / "shared" / "examples").glob("*.json"):
        BatchManifest.model_validate_json(path.read_text("utf-8"))
