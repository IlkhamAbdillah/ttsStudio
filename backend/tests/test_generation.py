from __future__ import annotations

import json
from pathlib import Path

import soundfile
from voice_studio.audio import inspect_wav


def start_batch(api, manifest, **options):
    return api.post("/batches", json={"manifest": manifest, "create_project": True, **options})


def test_english_and_indonesian_batch(api, google, manifest):
    job = api.wait(start_batch(api, manifest))
    assert job["status"] == "completed"
    assert job["counts"]["succeeded"] == 2
    for scene in job["scenes"]:
        path = Path(scene["output_path"])
        assert path.is_absolute()
        info = inspect_wav(path)
        assert (info.sample_rate, info.channels, info.encoding) == (24000, 1, "pcm_s16le")
    root = Path(api.get("/projects/science-education").json()["path"])
    listing = json.loads((root / "project.json").read_text())
    assert [s["scene_id"] for s in listing["scenes"]] == ["scene_001", "scene_002"]
    assert all((root / s["audio"]).is_file() and (root / s["metadata"]).is_file() for s in listing["scenes"])
    sent = {b["input"][0]["content"][0]["text"]: b for b in google.bodies}
    assert sent["Tahukah kamu bagaimana alam semesta terbentuk?"]["generation_config"]["speech_config"] == [
        {"voice": "Achird"}
    ]


def test_sidecar_has_every_required_field(api):
    audio = api.make("Hello", project_id="default", scene_id="one", speaker="Alex", pace="slow", style="calm")
    meta = json.loads(Path(audio["metadata_path"]).read_text())
    for key in (
        "scene_id", "project_id", "transcript", "language", "voice_profile", "provider_voice_id", "model", "style",
        "output_path", "duration_seconds", "sample_rate", "channels", "encoding", "file_size_bytes", "generated_at",
        "status", "provider_usage",
    ):  # fmt: skip
        assert key in meta, key
    assert meta["transcript"] == "Hello"
    assert meta["effective_style"] == "calm, speaking slowly"
    assert meta["voice_profile"]["id"] == "professor_alex"
    assert meta["file_size_bytes"] == Path(meta["output_path"]).stat().st_size
    assert meta["provider_usage"][0]["total_output_tokens"] == 50
    assert round(soundfile.info(meta["output_path"]).duration, 6) == meta["duration_seconds"]
    assert "word_timestamps" not in meta


def test_partial_failure_keeps_good_scenes_and_resumes(api, google, manifest):
    google.fail_text["Tahukah"] = (400, "rejected")
    job = api.wait(start_batch(api, manifest))
    assert job["status"] == "partial"
    assert [s["status"] for s in job["scenes"]] == ["succeeded", "failed"]
    assert job["scenes"][1]["error"]["code"] == "provider_rejected_request"
    assert job["scenes"][1]["attempts"] == 1  # invalid requests are not retried
    first = Path(job["scenes"][0]["output_path"])
    before = first.stat().st_mtime_ns

    google.fail_text.clear()
    count = google.generations
    done = api.wait(api.post(f"/jobs/{job['id']}/resume"))
    assert done["status"] == "completed"
    assert google.generations == count + 1
    assert first.stat().st_mtime_ns == before
    order = api.get("/projects/science-education/manifest").json()["scenes"]
    assert [s["scene_id"] for s in order] == ["scene_001", "scene_002"]
    assert api.post(f"/jobs/{job['id']}/resume").json()["error"]["code"] == "nothing_to_resume"


def test_transient_errors_are_retried_within_bounds(api, google):
    google.failures = [(503, "busy"), (429, "slow down", {"Retry-After": "0"})]
    job = api.wait(api.post("/generate", json={"text": "Hi", "voice_id": "professor_alex"}))
    assert job["status"] == "completed"
    assert job["scenes"][0]["attempts"] == 3

    google.failures = [(503, "busy")] * 20
    job = api.wait(api.post("/generate", json={"text": "Hi", "voice_id": "professor_alex"}))
    assert job["status"] == "failed"
    assert job["scenes"][0]["attempts"] == 4
    assert job["scenes"][0]["error"]["code"] == "provider_unavailable"


def test_daily_quota_is_not_retried(api, google):
    google.failures = [(429, "Quota exceeded: GenerateRequestsPerDayPerProject")]
    job = api.wait(api.post("/generate", json={"text": "Hi", "voice_id": "professor_alex"}))
    assert job["scenes"][0]["attempts"] == 1
    assert job["scenes"][0]["error"]["code"] == "rate_limited"


def test_rejected_key_stops_the_batch_without_leaking_it(api, google, home, manifest):
    bad = "wrong-key-9876543210-zyxwvutsrq"
    assert api.put("/settings/credentials", json={"api_key": bad}).status_code == 200
    manifest["scenes"] = [
        {"id": f"s{n}", "text": f"Line {n}", "voice_id": "professor_alex"} for n in range(12)
    ]
    job = api.wait(start_batch(api, manifest))
    assert job["status"] == "failed"
    assert {s["error"]["code"] for s in job["scenes"]} == {"authentication_failed"}
    assert google.generations <= 2  # at most one per worker, not one per scene
    assert bad not in json.dumps(job)


def test_existing_output_is_reused_protected_and_overwritten(api, google, manifest):
    api.wait(start_batch(api, manifest))
    count = google.generations
    again = api.wait(start_batch(api, manifest))
    assert again["status"] == "completed" and again["counts"]["skipped"] == 2
    assert google.generations == count

    manifest["scenes"][0]["text"] = "A new line."
    check = api.post("/batches/validate", json=manifest).json()
    assert [s["action"] for s in check["scenes"]] == ["needs_overwrite", "reuse"]
    refused = api.wait(start_batch(api, manifest))
    assert refused["status"] == "partial"
    assert refused["scenes"][0]["error"]["code"] == "output_exists"
    assert (
        api.get("/audio/lookup", params={"ref": "science-education/scene_001"})
        .json()["transcript"]
        .startswith("Welcome")
    )

    redo = api.wait(start_batch(api, manifest, overwrite=True, scene_ids=["scene_001"]))
    assert redo["total"] == 1 and redo["status"] == "completed"
    assert (
        api.get("/audio/lookup", params={"ref": "science-education/scene_001"}).json()["transcript"]
        == "A new line."
    )
    order = api.get("/projects/science-education/manifest").json()["scenes"]
    assert [s["scene_id"] for s in order] == ["scene_001", "scene_002"]


def test_failed_overwrite_keeps_the_old_audio(api, google):
    audio = api.make("First", scene_id="keep")
    google.audio = {"data": "UklGRg=="}  # "RIFF" and nothing else
    job = api.wait(
        api.post(
            "/generate",
            json={"text": "Second", "voice_id": "professor_alex", "scene_id": "keep", "overwrite": True},
        )
    )
    assert job["scenes"][0]["error"]["code"] == "invalid_audio"
    assert api.get(f"/audio/{audio['id']}/verify").json()["valid"]
    folder = Path(audio["output_path"]).parent
    assert [p.name for p in folder.iterdir()] == ["keep.wav"]  # no temporary files left


def test_missing_audio_and_incomplete_status(api, google):
    google.audio = {}
    job = api.wait(api.post("/generate", json={"text": "Hi", "voice_id": "professor_alex"}))
    assert job["scenes"][0]["error"]["code"] == "no_audio_returned"
    google.audio, google.status = None, "incomplete"
    job = api.wait(api.post("/generate", json={"text": "Hi", "voice_id": "professor_alex"}))
    assert job["scenes"][0]["error"]["code"] == "no_audio_returned"


def test_raw_pcm_is_wrapped_and_the_original_kept(api, google):
    import base64

    from fake_google import tone

    pcm = tone(0.25)
    google.audio = {"mime_type": "audio/l16", "data": base64.b64encode(pcm).decode(), "sample_rate": 24000}
    audio = api.make("Raw")
    assert audio["duration_seconds"] == 0.25
    assert audio["processing"]["delivery"][0]["header"] == "added_locally"
    root = Path(audio["output_path"]).parents[1]
    assert (root / audio["processing"]["originals"][0]).read_bytes() == pcm


def test_conversion_is_explicit_and_recorded(api):
    assert api.patch("/settings", json={"output_sample_rate": 48000, "output_channels": 2}).status_code == 200
    audio = api.make("Convert me")
    assert (audio["sample_rate"], audio["channels"]) == (48000, 2)
    assert audio["processing"]["source"]["sample_rate"] == 24000
    assert audio["processing"]["destination"]["sample_rate"] == 48000
    assert audio["processing"]["operations"] == ["converted_with_ffmpeg"]
    root = Path(audio["output_path"]).parents[1]
    assert inspect_wav(root / audio["processing"]["originals"][0]).sample_rate == 24000


def dialogue(*speakers):
    voices = {"Ann": "google:Kore", "Ben": "google:Puck", "Cid": "google:Charon"}
    return [{"speaker": s, "voice_id": voices[s], "text": f"I am {s}.", "style": "calm"} for s in speakers]


def test_two_speakers_use_one_native_request(api, google):
    job = api.wait(api.post("/generate", json={"dialogue": dialogue("Ann", "Ben", "Ann"), "scene_id": "duo"}))
    assert job["status"] == "completed", job
    assert google.generations == 1
    body = google.bodies[-1]
    assert body["generation_config"]["speech_config"] == {
        "speakers": [{"speaker": "Ann", "voice": "Kore"}, {"speaker": "Ben", "voice": "Puck"}]
    }
    assert body["input"][0]["content"][1]["annotations"] == [
        {"type": "speech_metadata", "speaker": "Ben", "style": "calm"}
    ]
    assert body["store"] is False


def test_three_speakers_are_split_and_joined(api, google):
    job = api.wait(
        api.post("/generate", json={"dialogue": dialogue("Ann", "Ben", "Cid"), "scene_id": "trio"})
    )
    assert job["status"] == "completed", job
    assert google.generations == 3
    audio = api.get(f"/audio/{job['scenes'][0]['audio_id']}").json()
    assert audio["processing"]["strategy"] == "turn_by_turn"
    root = Path(audio["output_path"]).parents[1]
    parts = [inspect_wav(root / p) for p in audio["processing"]["originals"]]
    assert len(parts) == 3
    assert abs(audio["duration_seconds"] - (sum(p.duration_seconds for p in parts) + 0.5)) < 0.001
    timings = audio["turn_timings"]
    assert timings[1]["start_seconds"] == round(timings[0]["end_seconds"] + 0.25, 3)


def test_cancel_and_resume(api, google, manifest):
    google.delay = 0.3
    manifest["scenes"] = [
        {"id": f"s{n}", "text": f"Line {n}", "voice_id": "professor_alex"} for n in range(8)
    ]
    response = start_batch(api, manifest)
    api.post(f"/jobs/{response.json()['id']}/cancel")
    job = api.wait(response)
    assert job["status"] == "cancelled"
    assert job["counts"]["cancelled"] >= 6
    google.delay = 0
    done = api.wait(api.post(f"/jobs/{job['id']}/resume"))
    assert done["status"] == "completed"


def test_no_duplicate_work_while_running(api, google, manifest):
    google.delay = 0.3
    first = start_batch(api, manifest)
    twin = start_batch(api, manifest)
    assert twin.json()["id"] == first.json()["id"] and twin.json()["deduplicated"]
    manifest["scenes"][0]["text"] = "Different"
    clash = start_batch(api, manifest)
    assert clash.status_code == 409 and clash.json()["error"]["code"] == "already_running"
    assert (
        api.delete("/projects/science-education", params={"confirm": "science-education"}).status_code == 409
    )
    api.wait(first)
    assert google.generations == 2


def test_job_of_a_dead_process_becomes_resumable(api, google, manifest):
    from sqlalchemy import update
    from voice_studio.db import Job, JobScene

    google.fail_text["Tahukah"] = (400, "rejected")
    job = api.wait(start_batch(api, manifest))
    with api.studio.db.session() as s:  # what a crash would leave behind
        s.execute(update(Job).values(status="running", heartbeat=0))
        s.execute(update(JobScene).where(JobScene.scene_id == "scene_002").values(status="running"))
    google.fail_text.clear()
    done = api.wait(api.post(f"/jobs/{job['id']}/resume"))
    assert done["status"] == "completed"


def test_shutdown_leaves_the_batch_resumable(home, google, manifest):
    from studio_fixtures import Api, make_api

    google.delay = 0.3
    manifest["scenes"] = [
        {"id": f"s{n}", "text": f"Line {n}", "voice_id": "professor_alex"} for n in range(6)
    ]
    client, app = make_api()
    with client:
        job_id = start_batch(Api(client, app), manifest).json()["id"]
    google.delay = 0
    client, app = make_api()
    with client:
        api = Api(client, app)
        job = api.get(f"/jobs/{job_id}").json()
        assert job["status"] == "interrupted" and job["resumable"]
        assert api.wait(api.post(f"/jobs/{job_id}/resume"))["counts"]["succeeded"] == 6


def test_batches_append_after_existing_scenes(api, manifest):
    api.wait(start_batch(api, manifest))
    second = {**manifest, "scenes": [{**s, "id": f"b_{s['id']}"} for s in reversed(manifest["scenes"])]}
    api.wait(start_batch(api, second))
    order = [s["scene_id"] for s in api.get("/projects/science-education/manifest").json()["scenes"]]
    assert order == ["scene_001", "scene_002", "b_scene_002", "b_scene_001"]
