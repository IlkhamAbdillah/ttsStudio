"""The CLI as an agent uses it: a separate process, judged by stdout and exit code."""

from __future__ import annotations

import io
import json
import os
import signal
import socket
import subprocess
import sys
import time
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

import httpx
import pytest
from fake_google import GOOD_KEY
from voice_cli.main import main

COMMANDS = [
    "setup", "doctor", "models", "voices", "generate", "batch", "voice list", "voice create", "project create",
    "project list", "project show", "status", "inspect", "export", "server", "cancel",
]  # fmt: skip


def run_process(*args, stdin=""):
    """A real process: what an agent's shell sees."""
    done = subprocess.run(
        [sys.executable, "-m", "voice_cli.main", *args],
        input=stdin,
        capture_output=True,
        text=True,
        timeout=60,
        env=os.environ,
    )
    return done.returncode, json.loads(done.stdout) if "--json" in args else None, done


def run(*args, stdin=""):
    """The same entry point without paying for an interpreter start each time."""
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err), pytest.MonkeyPatch.context() as patch:
        patch.setattr("sys.stdin", io.StringIO(stdin))
        code = main(list(args))
    done = subprocess.CompletedProcess(args, code, out.getvalue(), err.getvalue())
    return code, json.loads(done.stdout) if "--json" in args else None, done


@pytest.fixture
def manifest_file(tmp_path, manifest):
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(manifest))
    return path


def test_every_command_has_help(capsys):
    for command in COMMANDS:
        assert main([*command.split(), "--help"]) == 0
        assert "Usage: voice" in capsys.readouterr().out, command


def test_setup_doctor_and_discovery(home, google):
    (home / ".env").unlink()
    code, data, done = run("doctor", "--json")
    assert code == 3 and not data["ok"] and not data["capabilities"]["connected"]

    code, data, _ = run("setup", "--api-key-stdin", "--json", stdin="a-key-google-does-not-know\n")
    assert code == 3 and data["ok"] is False and data["error"]["code"] == "authentication_failed"
    code, data, done = run("setup", "--api-key-stdin", "--json", stdin=GOOD_KEY + "\n")
    assert code == 0 and data["connected"] and data["key_stored_in"] == "env_file"
    assert GOOD_KEY not in done.stdout + done.stderr

    code, data, _ = run("doctor", "--live", "--json")
    assert code == 0 and data["smoke_test"]["ok"]
    assert data["capabilities"]["features"]["speech_generation"]["status"] == "verified"
    assert run("models", "--json")[1]["models"][0]["status"] == "verified"
    assert run("voices", "--search", "firm", "--json")[1]["voices"][0]["id"] == "Kore"
    assert len(run("voice", "list", "--language", "id-ID", "--json")[1]["voices"]) == 1


def test_generate_both_languages(home):
    code, data, _ = run_process("generate", "Hello, class!", "--voice", "professor_alex", "--mp3", "--json")
    assert code == 0 and Path(data["outputs"][0]).is_file() and Path(data["mp3_path"]).is_file()
    code, data, _ = run_process(
        "generate", "-", "-v", "narrator_indonesia", "-l", "id-ID", "--json", stdin="Halo, semuanya!\n"
    )
    assert code == 0 and data["audio"]["transcript"] == "Halo, semuanya!"


def test_batch_resume_inspect_export(home, google, manifest_file, tmp_path):
    assert run("project", "create", "--id", "science-education", "--json")[0] == 0
    google.fail_text["Tahukah"] = (400, "rejected")
    code, data, done = run("batch", str(manifest_file), "--json")
    assert code == 5 and not data["ok"] and len(data["outputs"]) == 1
    assert "scene_002 failed" in done.stderr
    google.fail_text.clear()
    code, data, _ = run("batch", "--resume", data["job"]["id"], "--json")
    assert code == 0 and len(data["outputs"]) == 2 and all(os.path.isabs(p) for p in data["outputs"])

    code, data, _ = run("inspect", data["outputs"][1], "--json")
    assert code == 0 and data["verification"]["valid"] and data["audio"]["language"] == "id-ID"
    target = tmp_path / "out.mp3"
    assert run("export", "science-education/scene_001", "--to", str(target), "--json")[1][
        "output_path"
    ] == str(target)
    assert target.is_file()
    assert run("export", "science-education/scene_001", "--to", str(target), "--json")[0] == 7
    code, _, done = run("project", "show", "science-education")
    assert code == 0 and "scene_002" in done.stdout


@pytest.mark.parametrize(
    ("args", "code"),
    [
        (["generate", "--json"], 2),
        (["generate", "x", "--voice", "nobody", "--json"], 2),
        (["generate", "x", "--bogus", "--json"], 2),
        (["batch", "missing.json", "--json"], 2),
        (["batch", "--resume", "job_x", "--json"], 6),
        (["inspect", "nothing", "--json"], 6),
        (["nonsense", "--json"], 2),
    ],
)
def test_errors_are_json_with_exit_codes(home, args, code):
    actual, data, _ = run(*args)
    assert actual == code and data["ok"] is False and data["error"]["message"]


def test_dry_run_and_output_protection(home, google, manifest_file, manifest):
    code, data, _ = run("batch", str(manifest_file), "--dry-run", "--json")
    assert code == 0 and [s["action"] for s in data["scenes"]] == ["generate", "generate"]
    assert google.generations == 0
    assert run("batch", str(manifest_file), "--json")[0] == 6  # the project does not exist yet
    assert run("batch", str(manifest_file), "--create-project", "--json")[0] == 0
    manifest["scenes"] = [{**manifest["scenes"][0], "text": "Changed"}]
    assert run("batch", "-", "--json", stdin=json.dumps(manifest))[0] == 7
    assert run("batch", "-", "--overwrite", "--json", stdin=json.dumps(manifest))[0] == 0


@pytest.mark.skipif(os.name == "nt", reason="uses POSIX signals")
def test_cli_uses_a_running_server_which_stops_cleanly(home, google, monkeypatch):
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    monkeypatch.setenv("VOICE_PORT", str(port))
    server = subprocess.Popen(
        [sys.executable, "-m", "voice_cli.main", "server"], stdout=subprocess.PIPE, stderr=subprocess.PIPE
    )
    try:
        for _ in range(100):
            try:
                httpx.get(f"http://127.0.0.1:{port}/api/v1/health", trust_env=False)
                break
            except httpx.HTTPError:
                time.sleep(0.1)
        assert run_process("status", "--json")[1]["server_url"] == f"http://127.0.0.1:{port}"
        code, data, _ = run_process(
            "generate", "Through the server", "-v", "professor_alex", "--no-wait", "--json"
        )
        assert code == 0 and data["job"]["id"].startswith("job_")
        assert run_process("generate", "And waiting", "-v", "professor_alex", "--json")[0] == 0
        second = subprocess.run(
            [sys.executable, "-m", "voice_cli.main", "server"], capture_output=True, text=True, timeout=30
        )
        assert second.returncode != 0 and "already in use" in second.stderr
    finally:
        server.send_signal(signal.SIGTERM)
        out, _ = server.communicate(timeout=20)
    assert out == b""
    assert not (home / "data" / ".runtime" / "server.json").exists()


def test_setup_output_folder(home, tmp_path):
    folder = tmp_path / "Audio Out"
    code, data, _ = run("setup", "--output-folder", str(folder), "--json")
    assert code == 0 and data["output_folder"] == str(folder) and data["moved"]["projects"] == 0
    code, data, _ = run("project", "create", "Demo", "--json")
    assert code == 0 and (folder / "projects" / "demo" / "project.json").is_file()


def test_sounds_and_edit(home, tmp_path):
    code, data, _ = run("generate", "Hello there", "--voice", "professor_alex", "--scene", "hi", "--json")
    voice = data["outputs"][0]
    code, data, _ = run("sfx", "add", voice, "--name", "ding dong.wav", "--description", "Doorbell", "--json")
    assert code == 0 and Path(data["sound"]["path"]).is_file()
    assert run("sfx", "add", voice, "--name", "ding dong.wav", "--json")[0] == 7
    code, data, _ = run("sfx", "list", "--search", "doorbell", "--json")
    assert [i["ref"] for i in data["items"]] == ["sfx:ding dong.wav"]
    assert run("music", "list", "--json")[1]["total"] == 0
    cut = [
        "-p",
        "default",
        "--start",
        "0:00.1",
        "--end",
        "0.4",
        "--fade-out",
        "0.1",
        "--volume",
        "50",
        "--json",
    ]
    code, data, _ = run("edit", "sfx:ding dong.wav", "-n", "bell", *cut)
    assert code == 0 and data["outputs"][0].endswith("/projects/default/audio/bell.wav")
    assert data["audio"]["duration_seconds"] == 0.3
    assert run("edit", voice, "-n", "bell", *cut)[0] == 7
    assert run("edit", voice, "-n", "bell", "--overwrite", *cut)[0] == 0
    assert run("edit", "default/hi", "-p", "default", "-n", "x", "--start", "1:75", "--json")[0] == 2
    assert run("inspect", "default/edit_bell", "--json")[0] == 0
