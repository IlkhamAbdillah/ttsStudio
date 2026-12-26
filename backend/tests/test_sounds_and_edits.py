"""The sound effects and music folders, and the audio editor."""

from __future__ import annotations

import io
from pathlib import Path

import numpy as np
import pytest
import soundfile


def tone(seconds=2.0, rate=44100, channels=2, fmt="WAV", level=0.25) -> bytes:
    t = np.arange(round(seconds * rate)) / rate
    data = np.repeat((level * np.sin(2 * np.pi * 440 * t))[:, None], channels, axis=1)
    out = io.BytesIO()
    soundfile.write(out, data, rate, format=fmt)
    return out.getvalue()


def add(api, name, content, kind="sfx", **params):
    return api.put(f"/sounds/{kind}/file", params={"name": name, **params}, content=content)


def edit(api, source, name="cut.wav", **fields):
    return api.post("/edits", json={"source": source, "project_id": "p", "filename": name, **fields})


@pytest.fixture
def project(api):
    api.post("/projects", json={"name": "P", "id": "p"})


def read(audio):
    return soundfile.read(audio["output_path"], dtype="int16", always_2d=True)


def test_add_find_rename_delete(api, home):
    made = add(api, "Hujan deras (1).mp3", tone(fmt="MP3"), "music", description="Rain")
    assert made.status_code == 201, made.json()
    assert made.json()["path"] == str(home / "data/background/Hujan deras (1).mp3")
    assert made.json()["duration_seconds"] == pytest.approx(2, abs=0.1) and made.json()["channels"] == 2
    assert add(api, "hujan DERAS (1).mp3", tone(fmt="MP3"), "music").status_code == 409
    assert api.get("/sounds/sfx").json()["total"] == 0
    assert api.get("/sounds/music", params={"search": "rain hujan"}).json()["total"] == 1
    name = {"name": "Hujan deras (1).mp3"}
    assert api.get("/sounds/music/file", params=name).headers["content-type"] == "audio/mpeg"
    renamed = api.patch("/sounds/music/file", params=name, json={"new_name": "rain.mp3"}).json()
    assert renamed["description"] == "Rain" and renamed["ref"] == "music:rain.mp3"
    assert api.get("/sounds/music/file", params=name).status_code == 404
    assert (
        api.patch("/sounds/music/file", params={"name": "rain.mp3"}, json={"new_name": "x.wav"}).status_code
        == 422
    )
    assert api.delete("/sounds/music/file", params={"name": "rain.mp3"}).json()["deleted"]
    assert not any((home / "data/background").iterdir()) and not list((home / "data/.runtime").glob(".tmp*"))


def test_files_copied_in_by_hand_appear(api, home):
    folder = home / "data/sfx"
    (folder / "pack").mkdir()
    (folder / "pack/élan ♪.flac").write_bytes(tone(fmt="FLAC"))
    (folder / "broken.wav").write_text("nope")
    (folder / "notes.txt").write_text("ignored")
    (folder / ".hidden.wav").write_bytes(tone())
    items = {i["name"]: i for i in api.get("/sounds/sfx").json()["items"]}
    assert items.keys() == {"pack/élan ♪.flac", "broken.wav"}
    assert items["pack/élan ♪.flac"]["readable"] and not items["broken.wav"]["readable"]
    assert api.get("/sounds/sfx/file", params={"name": "pack/élan ♪.flac"}).status_code == 200


def test_bad_uploads_and_paths(api, home):
    assert add(api, "a.wav", b"not audio").json()["error"]["code"] == "unsupported_audio"
    for name in ("../a.wav", "a/b.wav", "a.exe", ".a.wav", "con.wav", "a?.wav"):
        assert add(api, name, tone()).status_code == 422, name
    (home / "data/secret.wav").write_bytes(tone())
    for name in ("../secret.wav", "..", "/etc/passwd", ".hidden.wav", "nope.wav"):
        assert api.get("/sounds/sfx/file", params={"name": name}).status_code in (404, 422), name
        assert api.delete("/sounds/sfx/file", params={"name": name}).status_code in (404, 422), name
    assert api.get("/sounds/other").status_code == 422
    assert api.http.put("/api/v1/sounds/sfx/file?name=a.wav", content=tone()).status_code == 401
    big = b"0" * (5 * 1024 * 1024)
    assert add(api, "big.wav", big).json()["error"]["code"] == "unsupported_audio"  # allowed above 4 MB
    assert api.post("/edits", content=big).status_code == 413
    assert (home / "data/secret.wav").exists() and not any((home / "data/sfx").iterdir())


def test_cut_is_exact_and_leaves_the_source_alone(api, project):
    content = tone()
    path = Path(add(api, "tone.wav", content).json()["path"])
    reply = edit(api, "sfx:tone.wav", start_seconds=0.5, end_seconds=1.25)
    assert reply.status_code == 201, reply.json()
    made = reply.json()
    data, rate = read(made)
    source, _ = soundfile.read(io.BytesIO(content), dtype="int16", always_2d=True)
    assert rate == 44100 and np.array_equal(data, source[22050:55125])
    assert path.read_bytes() == content
    assert made["edit"]["source"] == "sfx:tone.wav" and made["transcript"] == "" and made["language"] is None
    assert api.get(f"/audio/{made['id']}/verify").json()["valid"]
    scene = api.get("/projects/p/manifest").json()["scenes"][0]
    assert scene["edited_from"] == "sfx:tone.wav" and scene["audio"] == "audio/cut.wav"
    assert api.post(f"/audio/{made['id']}/export", json={}).status_code == 200


def test_fades_volume_and_clipping(api, project):
    add(api, "tone.wav", tone(seconds=3, rate=48000, channels=1))
    made = edit(api, "sfx:tone.wav", fade_in_seconds=1, fade_out_seconds=0.5, volume_percent=200).json()
    data = np.abs(read(made)[0][:, 0].astype(float)) / 32768

    def peak(at):
        return data[round(at * 48000) - 240 : round(at * 48000) + 240].max()

    assert data[0] == 0 and data[-1] == 0 and made["edit"]["clipped_samples"] == 0
    assert peak(0.5) == pytest.approx(0.25, abs=0.01)
    assert peak(1.5) == pytest.approx(0.5, abs=0.01)
    assert peak(2.75) == pytest.approx(0.25, abs=0.01)
    assert edit(api, "sfx:tone.wav", "loud.wav", volume_percent=400).json()["edit"]["clipped_samples"] == 0
    add(api, "hot.wav", tone(level=0.9))
    loud = edit(api, "sfx:hot.wav", "hot.wav", volume_percent=300).json()
    assert loud["edit"]["clipped_samples"] > 0 and read(loud)[0].max() == 32767


def test_invalid_edits(api, project):
    add(api, "tone.wav", tone())
    for fields in (
        {"start_seconds": 2.5},
        {"start_seconds": 1, "end_seconds": 1},
        {"end_seconds": 9},
        {"start_seconds": -1},
        {"end_seconds": 1, "fade_in_seconds": 0.6, "fade_out_seconds": 0.6},
        {"volume_percent": 0},
    ):
        assert edit(api, "sfx:tone.wav", **fields).status_code == 422, fields
    assert edit(api, "sfx:tone.wav", "../x.wav").status_code == 422
    assert edit(api, "sfx:nope.wav").status_code == 404 and edit(api, "nope").status_code == 404
    bad = {"source": "sfx:tone.wav", "project_id": "nope", "filename": "a.wav"}
    assert api.post("/edits", json=bad).status_code == 404
    assert api.get("/audio").json()["total"] == 0


def test_generated_audio_is_edited_but_never_replaced(api, project):
    voice = api.make("One two three four five", scene_id="line", project_id="p")
    assert edit(api, voice["id"], "line.wav", overwrite=True).status_code == 409
    first = edit(api, "p/line", end_seconds=0.2).json()
    assert first["transcript"] == voice["transcript"] and first["edit"]["transcript_may_be_incomplete"]
    assert first["provider_usage"] is None and first["voice_profile"]["id"] == "professor_alex"
    assert edit(api, "p/line").json()["error"]["code"] == "output_exists"
    again = edit(api, first["id"], overwrite=True, volume_percent=50).json()  # over its own source
    assert again["id"] == first["id"] and again["duration_seconds"] == 0.2
    assert api.get(f"/audio/{voice['id']}/verify").json()["valid"]
    assert api.get("/audio").json()["total"] == 2
