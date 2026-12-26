"""Choosing the output folder, and moving existing projects there."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from studio_fixtures import make_api
from voice_studio.db import Job
from voice_studio.services import relocate


def files(folder: Path) -> dict[str, bytes]:
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob("*") if p.is_file()}


@pytest.fixture
def old(home):
    return home / "data" / "projects"


def test_move_takes_projects_along_and_survives_a_restart(api, home, old):
    audio = api.make(scene_id="one")
    api.post(f"/audio/{audio['id']}/export", json={})
    api.post("/projects/default/scripts", json={"filename": "a.txt", "content": "Hi"})
    (old / "unrelated.txt").write_text("keep me")
    before = files(old / "default")
    new = home / "My Drive" / "voices"

    reply = api.patch("/settings", json={"output_folder": str(new)}).json()
    assert reply["moved"] == {"projects": 1, "files": len(before), "left_behind": []}
    assert reply["output_folder"]["path"] == str(new) and not reply["restart_required"]
    after = files(new / "default")
    assert after.keys() == before.keys()
    assert all(after[k] == before[k] for k in before if not k.endswith(".json"))
    assert not (old / "default").exists() and (old / "unrelated.txt").exists()

    moved = api.get(f"/audio/{audio['id']}").json()
    assert moved["output_path"] == str(new / "default/audio/one.wav") and moved["file_exists"]
    sidecar = json.loads((new / "default/metadata/one.json").read_text())
    assert sidecar["output_path"] == moved["output_path"]
    assert sidecar["mp3_export"]["path"] == moved["mp3_path"]
    assert api.get(f"/audio/{audio['id']}/verify").json()["valid"]
    assert api.get("/audio/lookup", params={"ref": moved["output_path"]}).json()["id"] == audio["id"]
    assert api.make(scene_id="two")["output_path"].startswith(str(new))

    client, app = make_api()
    with client:
        assert app.state.studio.layout.projects_root == new
    api.patch("/settings", json={"output_folder": None})
    assert (old / "default/audio/two.wav").is_file() and not (new / "default").exists()


def test_refused_moves_change_nothing(api, home, old):
    api.make(scene_id="one")
    before = files(old)
    taken = home / "taken"
    (taken / "default").mkdir(parents=True)
    (taken / "default" / "mine.txt").write_text("mine")
    for folder, status in (
        (str(taken), 409),
        ("relative/folder", 422),
        (str(old / "default" / "audio"), 422),
        (str(home / "data" / ".runtime"), 422),
        ("/proc/nope", 500),
    ):
        reply = api.patch("/settings", json={"output_folder": folder})
        assert reply.status_code == status, (folder, reply.json())
    with api.studio.db.session() as s:
        s.add(
            Job(
                id="job_busy",
                kind="single",
                project_id="default",
                status="running",
                fingerprint="x",
                heartbeat=9e12,
            )
        )
    assert api.patch("/settings", json={"output_folder": str(home / "new")}).status_code == 409
    assert files(old) == before and files(taken) == {"default/mine.txt": b"mine"}
    assert api.get("/settings").json()["output_folder"]["is_default"]


def test_failure_during_the_switch_rolls_back(api, home, old, monkeypatch):
    audio = api.make(scene_id="one")
    before = files(old)

    def broken(*_):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(relocate, "write_project_manifest", broken)
    reply = api.patch("/settings", json={"output_folder": str(home / "new")})
    assert reply.json()["error"]["code"] == "output_folder_failed"
    assert files(old) == before and not files(home / "new")
    assert api.get(f"/audio/{audio['id']}").json()["file_exists"]


def test_a_missing_folder_is_reported_before_quota_is_used(api, google, home):
    api.make(scene_id="one")
    new = home / "usb"
    api.patch("/settings", json={"output_folder": str(new)})
    shutil.move(new, home / "unplugged")
    calls = len(google.bodies)
    reply = api.post("/generate", json={"text": "Hi", "voice_id": "professor_alex"})
    assert reply.json()["error"]["code"] == "output_folder_missing"
    assert len(google.bodies) == calls and not new.exists()
    assert not api.get("/settings").json()["output_folder"]["available"]


def test_existing_folders_never_become_projects(api, home, old):
    (old / "photos").mkdir(parents=True)
    (old / "photos" / "me.jpg").write_text("x")
    assert api.post("/projects", json={"name": "P", "id": "photos"}).status_code == 409
    assert api.post("/projects", json={"name": "Photos"}).json()["id"] == "photos-2"


def test_windows_paths_under_wsl(tmp_path, monkeypatch):
    monkeypatch.setattr(relocate, "_wslpath", lambda flag, path: str(tmp_path) if path == "C:\\" else None)
    assert relocate.parse_folder("C:\\Users\\me\\My Audio\\") == tmp_path / "Users/me/My Audio"
    with pytest.raises(relocate.ValidationFailed):
        relocate.parse_folder("Q:\\Audio")
