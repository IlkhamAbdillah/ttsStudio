from __future__ import annotations

import json
from pathlib import Path

import pytest
from fake_google import GOOD_KEY


def test_mutations_need_the_token(api):
    for method, path in (
        ("post", "/generate"),
        ("delete", "/projects/x"),
        ("patch", "/settings"),
        ("put", "/settings/credentials"),
    ):
        kwargs = {} if method == "delete" else {"json": {}}
        assert getattr(api.http, method)(f"/api/v1{path}", **kwargs).status_code == 401
    assert (
        api.http.post(
            "/api/v1/projects", json={"name": "x"}, headers={"Authorization": "Bearer no"}
        ).status_code
        == 401
    )
    assert api.http.get("/api/v1/health").status_code == 200


def test_dashboard_cookie_needs_an_allowed_origin(api):
    client = api.http
    session = client.get("/api/v1/session")
    cookie = session.headers["set-cookie"]
    assert "HttpOnly" in cookie and "SameSite=strict" in cookie
    assert api.app.state.token not in cookie
    body = {"name": "From the browser"}
    assert client.post("/api/v1/projects", json=body).status_code == 401
    assert (
        client.post("/api/v1/projects", json=body, headers={"Origin": "http://localhost:9999"}).status_code
        == 401
    )
    assert (
        client.post("/api/v1/projects", json=body, headers={"Origin": "http://127.0.0.1:8765"}).status_code
        == 201
    )


def test_cross_site_session_and_dns_rebinding(api):
    assert (
        "set-cookie" not in api.http.get("/api/v1/session", headers={"Sec-Fetch-Site": "cross-site"}).headers
    )
    assert api.http.get("/api/v1/health", headers={"Host": "evil.example:8765"}).status_code == 421
    reply = api.http.get("/api/v1/health", headers={"Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in reply.headers


def test_body_limits(api):
    big = json.dumps({"name": "x" * (5 * 1024 * 1024)})
    headers = {**api.headers, "Content-Type": "application/json"}
    assert api.http.post("/api/v1/projects", content=big, headers=headers).status_code == 413
    chunked = api.http.post("/api/v1/projects", content=iter([big.encode()]), headers=headers)
    assert chunked.status_code in (413, 422)


def test_key_is_never_exposed(api, home):
    reply = api.put("/settings/credentials", json={"api_key": GOOD_KEY})
    assert reply.json()["stored_in"] == "env_file"
    pages = [reply, *(api.get(p) for p in ("/settings", "/status", "/capabilities", "/provider-voices"))]
    pages.append(api.put("/settings/credentials", json={"api_key": GOOD_KEY + "\n"}))
    assert all(GOOD_KEY not in p.text for p in pages)
    assert GOOD_KEY.encode() not in (home / "data" / "voice_studio.db").read_bytes()
    assert (home / ".env").stat().st_mode & 0o777 == 0o600
    api.delete("/settings/credentials")
    assert not api.get("/settings").json()["credentials"]["configured"]


def test_environment_credentials_are_not_editable(api, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", GOOD_KEY)
    api.studio._reload()
    assert api.get("/settings").json()["credentials"]["source"] == "environment"
    assert api.delete("/settings/credentials").json()["error"]["code"] == "managed_by_environment"


def test_project_lifecycle(api):
    project = api.post("/projects", json={"name": "Física & Química!"}).json()
    assert project["id"] == "fisica-quimica"
    assert api.post("/projects", json={"name": "Dup", "id": "FISICA-quimica"}).status_code == 409
    assert api.patch("/projects/fisica-quimica", json={"name": "Science"}).json()["name"] == "Science"
    api.make("Hi", project_id="fisica-quimica")
    api.patch("/projects/fisica-quimica", json={"archived": True})
    assert api.get("/projects").json()["projects"] == []
    assert len(api.get("/projects", params={"include_archived": True}).json()["projects"]) == 1
    blocked = api.post(
        "/generate", json={"text": "x", "voice_id": "professor_alex", "project_id": "fisica-quimica"}
    )
    assert blocked.status_code == 409
    assert api.delete("/projects/fisica-quimica").json()["error"]["code"] == "confirmation_required"
    assert api.delete("/projects/fisica-quimica", params={"confirm": "fisica-quimica"}).status_code == 200
    assert not Path(project["path"]).exists()
    assert api.get("/audio").json()["total"] == 0


def test_scripts(api):
    api.post("/projects", json={"name": "P", "id": "p", "default_language": "id-ID"})
    text = "# Judul\n\nParagraf satu\nlanjut.\n\n\nParagraf dua.\n"
    assert api.post("/projects/p/scripts", json={"filename": "intro.md", "content": text}).status_code == 201
    assert api.post("/projects/p/scripts", json={"filename": "intro.md", "content": text}).status_code == 409
    assert (
        api.post("/projects/p/scripts", json={"filename": "../x.md", "content": "x"}).json()["error"]["code"]
        == "unsafe_path"
    )
    assert api.post("/projects/p/scripts", json={"filename": "bad.json", "content": "{}"}).status_code == 422
    made = api.get("/projects/p/scripts/intro.md/manifest", params={"voice_id": "narrator_indonesia"}).json()
    assert [s["text"] for s in made["scenes"]] == ["Paragraf satu lanjut.", "Paragraf dua."]
    assert api.wait(api.post("/batches", json={"manifest": made}))["status"] == "completed"
    api.delete("/projects/p/scripts/intro.md")
    assert api.get("/projects/p/scripts").json()["scripts"] == []


def test_voice_profiles(api):
    voice = {"name": "Guru Bayu", "provider_voice_id": "Bayu", "language": "id-ID", "tags": ["lesson"]}
    made = api.post("/voices", json=voice).json()
    assert made["id"] == "guru-bayu" and made["provider_voice_id"] == "Bayu"
    assert (
        api.post("/voices", json={**voice, "provider_voice_id": "Invented"}).json()["error"]["code"]
        == "invalid_voice"
    )
    copy = api.post("/voices/guru-bayu/duplicate", json={}).json()
    assert copy["name"] == "Guru Bayu (copy)" and copy["id"] != made["id"]
    assert api.patch("/voices/guru-bayu", json={"favorite": True}).json()["favorite"]
    assert (
        api.get("/voices", params={"language": "id-ID", "favorite": True}).json()["voices"][0]["id"]
        == "guru-bayu"
    )
    bilingual = api.patch("/voices/professor_alex", json={"additional_languages": ["id-ID"]})
    assert bilingual.status_code == 200
    api.make("Halo", language="id-ID")
    assert api.delete("/voices/guru-bayu").json()["deleted"]
    assert api.get("/voices/guru-bayu").status_code == 404


def test_starter_voices_stay_deleted(api):
    api.delete("/voices/professor_alex")
    api.studio.voices.seed()
    assert api.get("/voices/professor_alex").status_code == 404


def test_voice_design(api, google):
    body = {"name": "Ogre", "prompt": "A deep, booming voice of a friendly ogre.", "gender": "male"}
    made = api.post("/voices/design", json=body).json()
    assert (
        made["kind"] == "designed" and made["provider_voice_id"].startswith("voice_") and made["has_sample"]
    )
    assert google.bodies[-1]["store"] is True
    assert api.get("/capabilities").json()["features"]["voice_design"]["status"] == "verified"
    assert api.get(f"/voices/{made['id']}/sample").content[:4] == b"RIFF"
    talk = [
        {"speaker": "A", "voice_id": made["id"], "text": "Hi"},
        {"speaker": "B", "voice_id": "google:Kore", "text": "Yo"},
    ]
    job = api.wait(api.post("/generate", json={"dialogue": talk}))
    assert job["status"] == "completed" and google.generations == 2  # custom voices cannot share a request
    gone = api.delete(f"/voices/{made['id']}", params={"delete_provider_voice": True}).json()
    assert gone["provider_voice_deleted"] and not google.custom


def test_voice_design_is_capability_gated(api, google):
    google.voices_status = 403
    report = api.get("/capabilities", params={"refresh": True}).json()
    assert (
        report["features"]["voice_design"]["status"] == "unavailable"
        and report["features"]["voice_design"]["preview"]
    )
    reply = api.post("/voices/design", json={"name": "X", "prompt": "A calm and gentle storyteller."})
    assert reply.json()["error"]["code"] == "capability_unavailable"


def test_capabilities_distinguish_documented_from_verified(api, google):
    before = api.get("/capabilities").json()
    assert before["connected"] and before["features"]["speech_generation"]["status"] == "documented"
    assert before["features"]["voice_catalogue"]["status"] == "verified"
    assert google.generations == 0  # the check itself is free
    assert api.post("/capabilities/smoke-test").json()["duration_seconds"] > 0
    after = api.get("/capabilities").json()["features"]
    assert after["speech_generation"]["status"] == "verified"
    assert after["native_two_speaker_dialogue"]["status"] == "documented"


def test_unknown_model_is_reported(home, monkeypatch):
    from studio_fixtures import Api, make_api

    monkeypatch.setenv("VOICE_MODELS", "gemini-3.8-flash-tts,gemini-9-tts")
    client, app = make_api()
    with client:
        models = {m["id"]: m["status"] for m in Api(client, app).get("/models").json()["models"]}
    assert models == {"gemini-3.8-flash-tts": "verified", "gemini-9-tts": "unavailable"}


def test_previews_are_cached(api, google):
    first = api.post("/previews", json={"voice_id": "narrator_indonesia"}).json()
    second = api.post("/previews", json={"voice_id": "narrator_indonesia"}).json()
    assert not first["cached"] and second["cached"] and google.generations == 1
    assert "Halo" in google.bodies[-1]["input"][0]["content"][0]["text"]
    assert api.http.get(first["url"]).content[:4] == b"RIFF"
    assert api.get("/previews/..%2f..%2fvoice_studio.db").status_code in (404, 422)


def test_audio_library(api):
    audio = api.make("Photosynthesis is neat", scene_id="bio")
    api.make("Something else")
    hits = api.get("/audio", params={"search": "photosyn"}).json()
    assert hits["total"] == 1 and hits["items"][0]["id"] == audio["id"]
    assert api.get("/audio", params={"search": "%"}).json()["total"] == 0
    for ref in (audio["id"], "default/bio", audio["output_path"]):
        assert api.get("/audio/lookup", params={"ref": ref}).json()["id"] == audio["id"]
    assert api.get("/audio/lookup", params={"ref": "/etc/passwd"}).status_code == 404

    export = api.post(f"/audio/{audio['id']}/export", json={}).json()
    assert Path(export["output_path"]).suffix == ".mp3" and export["source"]["sample_rate"] == 24000
    renamed = api.patch(f"/audio/{audio['id']}", json={"filename": "biology.wav"}).json()
    assert Path(renamed["output_path"]).is_file() and Path(renamed["mp3_path"]).name == "biology.mp3"
    assert api.patch(f"/audio/{audio['id']}", json={"filename": "../x.wav"}).status_code == 422
    download = api.http.get(f"/api/v1/audio/{audio['id']}/file?download=1")
    assert "attachment" in download.headers["content-disposition"] and download.content[:4] == b"RIFF"

    with open(renamed["output_path"], "r+b") as f:
        f.seek(100)
        f.write(b"\x01\x02\x03")
    assert not api.get(f"/audio/{audio['id']}/verify").json()["valid"]
    api.delete(f"/audio/{audio['id']}")
    assert not Path(renamed["output_path"]).exists() and not Path(audio["metadata_path"]).exists()


def test_usage_reports_only_provider_numbers(api):
    assert api.get("/status").json()["usage"]["tokens"] is None
    api.make("Hello")
    usage = api.get("/status").json()["usage"]
    assert usage["tokens"]["output_tokens"] == 50 and usage["scenes_with_reported_usage"] == 1


def test_settings(api, home):
    reply = api.patch("/settings", json={"concurrency": 3, "port": 9001}).json()
    assert reply["preferences"]["concurrency"] == 3 and reply["restart_required"]
    assert "VOICE_PORT=9001" in (home / ".env").read_text()
    assert api.patch("/settings", json={"concurrency": 99}).status_code == 422
    assert api.patch("/settings", json={"default_voice_id": "nobody"}).status_code in (404, 422)
    api.patch("/settings", json={"default_voice_id": "professor_alex"})
    assert api.wait(api.post("/generate", json={"text": "No voice given"}))["status"] == "completed"


def test_openapi_and_dashboard_fallback(api):
    assert "/api/v1/batches" in api.http.get("/openapi.json").json()["paths"]
    assert api.http.get("/").status_code == 200
    assert api.http.get("/api/v1/nope").json()["error"]["code"] == "not_found"
    assert api.http.get("/..%2f..%2f.env").status_code == 404


def test_database_is_versioned_and_reopens(home):
    from voice_studio.db import MIGRATIONS, Database

    path = home / "x.db"
    Database(path).close()
    db = Database(path)
    with db.engine.begin() as conn:
        assert conn.exec_driver_sql("PRAGMA user_version").scalar_one() == len(MIGRATIONS)
        conn.exec_driver_sql("PRAGMA user_version = 99")
    with pytest.raises(RuntimeError):
        Database(path)
