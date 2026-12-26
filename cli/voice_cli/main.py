"""The `voice` command."""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated, Any, NoReturn

import typer
from voice_studio.errors import StudioError
from voice_studio.paths import temp_path
from voice_studio.server import configure_logging

from .client import ApiError, Client

EXIT_CODES = """
Exit codes: 0 success, 1 unexpected error, 2 invalid input, 3 credentials missing or
rejected, 4 provider or audio error, 5 batch partly failed, 6 not found, 7 conflict
(output exists, already running), 8 temporary error (rate limit, timeout), 130 interrupted.
"""
app = typer.Typer(
    name="voice", no_args_is_help=True, add_completion=False, rich_markup_mode=None, pretty_exceptions_enable=False,
    help="AI Voice Studio: text-to-speech for educational video.", epilog=EXIT_CODES,
)  # fmt: skip
voice_app = typer.Typer(no_args_is_help=True, help="Manage voice profiles.")
project_app = typer.Typer(no_args_is_help=True, help="Manage projects.")
app.add_typer(voice_app, name="voice")
app.add_typer(project_app, name="project")
sfx_app = typer.Typer(no_args_is_help=True, help="Sound effects you have stored.")
music_app = typer.Typer(no_args_is_help=True, help="Background music you have stored.")
app.add_typer(sfx_app, name="sfx")
app.add_typer(music_app, name="music")

Json = Annotated[bool, typer.Option("--json", help="Print one JSON object on stdout and nothing else.")]
Overwrite = Annotated[bool, typer.Option("--overwrite", help="Replace existing successful audio.")]
NoWait = Annotated[
    bool, typer.Option("--no-wait", help="Return the job at once (needs a running `voice server`).")
]


class Exit(Exception):
    """Finish with this exit code; output has already been written."""

    def __init__(self, code: int) -> None:
        self.code = code


def code_for(error: dict[str, Any], status: int = 0) -> int:
    code = error.get("code", "")
    if code in ("missing_credentials", "authentication_failed", "permission_denied"):
        return 3
    if error.get("retryable") or code == "rate_limited":
        return 8
    if status == 404 or code in ("not_found",):
        return 6
    if status == 422 or code in ("validation_error", "unsafe_path"):
        return 2
    if status == 409 or code in ("output_exists", "conflict"):
        return 7
    if (
        status in (502, 503, 504)
        or code.startswith("provider")
        or code in ("no_audio_returned", "invalid_audio")
    ):
        return 4
    return 1


def note(message: str = "") -> None:
    print(message, file=sys.stderr, flush=True)


def emit(as_json: bool, payload: dict[str, Any], text: str) -> None:
    print(json.dumps({"ok": True, **payload}, ensure_ascii=False, indent=2) if as_json else text, flush=True)


def fail(as_json: bool, error: dict[str, Any], exit_code: int) -> NoReturn:
    if as_json:
        print(
            json.dumps({"ok": False, "error": error, "exit_code": exit_code}, ensure_ascii=False, indent=2),
            flush=True,
        )
    else:
        note(f"Error: {error['message']}")
        details = error.get("details") or {}
        for item in details.get("scenes", []) if isinstance(details.get("scenes"), list) else []:
            note(
                f"  {item['scene_id']}: {item['message']}" + (f" {item['hint']}" if item.get("hint") else "")
            )
        for item in details.get("errors", [])[:20]:
            note(f"  {item['field'] or 'input'}: {item['problem']}")
        if error.get("hint"):
            note(f"Hint: {error['hint']}")
    raise Exit(exit_code)


@contextmanager
def session(as_json: bool) -> Iterator[Client]:
    client: Client | None = None
    try:
        client = Client()
        yield client
    except ApiError as exc:
        fail(as_json, exc.error, code_for(exc.error, exc.status))
    finally:
        if client:
            client.close()


def table(rows: list[dict[str, Any]], columns: dict[str, str]) -> str:
    if not rows:
        return "(none)"
    cells = [[str(r.get(k) if r.get(k) is not None else "-") for k in columns] for r in rows]
    widths = [max(len(h), *(len(c[i]) for c in cells)) for i, h in enumerate(columns.values())]
    lines = [list(columns.values()), *cells]
    return "\n".join(
        "  ".join(c.ljust(w) for c, w in zip(line, widths, strict=True)).rstrip() for line in lines
    )


def finish_job(
    client: Client, job: dict[str, Any], as_json: bool, no_wait: bool, extra: dict[str, Any] | None = None
) -> None:
    if no_wait:
        if client.in_process:
            note("No server is running, so this command waits for the job to finish.")
        else:
            return emit(as_json, {"job": job}, job["id"])
    seen: dict[str, str] = {}

    def progress(state: dict[str, Any]) -> None:
        for scene in state["scenes"]:
            if seen.get(scene["scene_id"]) != scene["status"] and scene["status"] != "pending":
                seen[scene["scene_id"]] = scene["status"]
                done = sum(s in ("succeeded", "skipped", "failed", "cancelled") for s in seen.values())
                reason = f": {scene['error']['message']}" if scene["error"] else ""
                note(f"[{done}/{state['total']}] {scene['scene_id']} {scene['status']}{reason}")

    try:
        job = client.wait(job, progress)
    except KeyboardInterrupt:
        where = "It keeps running on the server." if not client.in_process else "Finished scenes are kept."
        note(f"\nInterrupted. {where} Continue with: voice batch --resume {job['id']}")
        raise
    outputs = [s["output_path"] for s in job["scenes"] if s["output_path"]]
    payload = {"status": job["status"], "outputs": outputs, "job": job, **(extra or {})}
    if job["status"] == "completed":
        return emit(as_json, payload, "\n".join(outputs))
    bad = [s for s in job["scenes"] if s["error"]]
    exit_code = (
        5 if job["status"] == "partial" else 130 if job["status"] in ("cancelled", "interrupted") else 4
    )
    if job["status"] == "failed" and bad:
        exit_code = code_for(bad[0]["error"])
    if as_json:
        first = bad[0]["error"] if len(bad) == 1 else None
        error = first or {
            "code": f"job_{job['status']}",
            "message": f"{len(bad)} of {job['total']} scenes failed.",
        }
        print(
            json.dumps(
                {"ok": False, **payload, "error": error, "exit_code": exit_code}, ensure_ascii=False, indent=2
            )
        )
    else:
        if outputs:
            print("\n".join(outputs))
        note(f"Job {job['id']} {job['status']}: {len(outputs)} of {job['total']} scenes have audio.")
        for hint in dict.fromkeys(s["error"].get("hint") for s in bad if s["error"].get("hint")):
            note(f"Hint: {hint}")
        note(f"Retry the rest with: voice batch --resume {job['id']}")
    raise Exit(exit_code)


def read_input(source: str, what: str) -> str:
    try:
        return sys.stdin.read() if source == "-" else Path(source).expanduser().read_text("utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        reason = exc.strerror if isinstance(exc, OSError) else "it is not UTF-8 text"
        raise StudioError(f"Cannot read the {what} {source!r}: {reason}.", code="validation_error") from None


# -- setup and diagnosis ---------------------------------------------------------


@app.command()
def setup(
    api_key_stdin: Annotated[
        bool, typer.Option("--api-key-stdin", help="Read a Gemini API key from stdin.")
    ] = False,
    storage: Annotated[str, typer.Option(help="auto, keyring or env_file.")] = "auto",
    google_project: Annotated[
        str | None, typer.Option(help="Google Cloud project, for ADC credentials.")
    ] = None,
    google_location: Annotated[str | None, typer.Option(help="Google Cloud location (TTS: global).")] = None,
    auth_mode: Annotated[str | None, typer.Option(help="auto, api_key or adc.")] = None,
    output_folder: Annotated[
        str | None,
        typer.Option(
            help="Folder for projects, sfx and background music. Existing files are moved. '' restores the default."
        ),
    ] = None,
    as_json: Json = False,
) -> None:
    """Prepare the data directory, choose the output folder and store Google credentials.

    Asks for an API key only in an interactive terminal; never when other options or --json are used.
    The key is never accepted as an argument, because arguments end up in shell history.
    """
    with session(as_json) as client:
        key = sys.stdin.readline().strip() if api_key_stdin else None
        changes = {
            "google_project": google_project,
            "google_location": google_location,
            "auth_mode": auth_mode,
            "output_folder": output_folder,
        }
        changes = {k: v for k, v in changes.items() if v is not None}
        settings = client.get("/settings")
        ask = not (api_key_stdin or changes or as_json) and sys.stdin.isatty()
        if ask:
            state = "already configured" if settings["credentials"]["configured"] else "not configured yet"
            note(f"Google credentials are {state}. Create a key at https://aistudio.google.com/apikey")
            key = typer.prompt("Gemini API key (hidden, Enter to skip)", default="", show_default=False, hide_input=True,
                               err=True).strip()  # fmt: skip
        stored = moved = None
        if changes:
            moved = client.request("PATCH", "/settings", body=changes)["moved"]
        if key or api_key_stdin:
            stored = client.request(
                "PUT", "/settings/credentials", body={"api_key": key, "storage": storage}
            )["stored_in"]
        settings = client.get("/settings")
        report = client.get("/capabilities", refresh=True) if settings["credentials"]["configured"] else None
        payload = {
            "data_root": settings["server"]["data_root"],
            "output_folder": settings["output_folder"]["path"],
            "moved": moved,
            "key_stored_in": stored,
            "credentials": settings["credentials"],
            "connected": bool(report and report["connected"]),
            "connection_error": report["error"] if report and not report["connected"] else None,
        }
        lines = [
            f"Data directory: {payload['data_root']}",
            f"Output folder: {settings['output_folder']['display_path']}",
        ]
        if moved:
            lines.append(f"Moved {moved['files']} files, including {moved['projects']} projects")
            lines += [f"Could not delete the old copy: {path}" for path in moved["left_behind"]]
        if stored:
            place = "the OS keyring" if stored == "keyring" else settings["server"]["env_file"]
            lines.append(f"API key stored in {place}")
        if payload["connected"]:
            lines.append("Google accepted the credentials. Next: voice doctor")
        elif report:
            lines.append(
                f"Google did not accept the credentials: {(report['error'] or {}).get('message', 'unknown reason')}"
            )
        else:
            lines.append("No Google credentials yet. See docs/GOOGLE_AUTH_SETUP.md")
        if stored and not payload["connected"]:
            error = payload["connection_error"] or {
                "code": "provider_error",
                "message": "Google did not answer.",
            }
            exit_code = code_for(error)
            if as_json:
                print(json.dumps({"ok": False, **payload, "error": error, "exit_code": exit_code}, indent=2))
            else:
                print("\n".join(lines))
            raise Exit(exit_code)
        emit(as_json, payload, "\n".join(lines))


@app.command()
def doctor(
    live: Annotated[
        bool, typer.Option("--live", help="Also generate one short sentence (uses a little quota).")
    ] = False,
    as_json: Json = False,
) -> None:
    """Check the installation and what the credentials can really access."""
    with session(as_json) as client:
        settings = client.get("/settings")
        report = client.get("/capabilities", refresh=True)
        smoke: dict[str, Any] | None = None
        if live and report["connected"]:
            try:
                smoke = client.post("/capabilities/smoke-test")
                report = client.get("/capabilities")
            except ApiError as exc:
                smoke = {"ok": False, "error": exc.error}
        data_root = Path(settings["server"]["data_root"])
        folder = settings["output_folder"]
        checks = [
            {"name": "data directory", "ok": os.access(data_root, os.W_OK), "detail": str(data_root)},
            {"name": "output folder", "ok": os.access(folder["path"], os.W_OK), "detail": folder["display_path"]},
            {"name": "ffmpeg", "ok": settings["ffmpeg_available"], "optional": True,
             "detail": "needed only for MP3 export and format conversion"},
            {"name": "dashboard", "ok": (client.config.frontend_dir / "index.html").is_file(), "optional": True,
             "detail": "built" if (client.config.frontend_dir / "index.html").is_file() else "run: npm ci && npm run build (in frontend/)"},
            {"name": "server", "ok": not client.in_process, "optional": True,
             "detail": client.server_url or "not running (the CLI works without it)"},
            {"name": "credentials", "ok": report["credentials"]["configured"],
             "detail": f"{report['credentials']['api']}, source: {report['credentials']['source'] or 'none'}"},
            {"name": "connection", "ok": report["connected"],
             "detail": "Google accepted the credentials" if report["connected"] else (report["error"] or {}).get("message", "failed")},
        ]  # fmt: skip
        if smoke is not None:
            detail = f"{smoke['duration_seconds']}s of audio" if smoke["ok"] else smoke["error"]["message"]
            checks.append({"name": "live generation", "ok": smoke["ok"], "detail": detail})
        healthy = all(c["ok"] or c.get("optional") for c in checks)
        lines = [
            f"[{'ok' if c['ok'] else '--' if c.get('optional') else 'FAIL'}] {c['name']}: {c['detail']}"
            for c in checks
        ]
        lines += [
            "",
            "Models:",
            *(f"  {k}: {v['status']}. {v['detail']}" for k, v in report["models"].items()),
        ]
        lines += ["", "Features:"]
        lines += [
            f"  {k}{' (Preview)' if v['preview'] else ''}: {v['status']}. {v['detail']}"
            for k, v in report["features"].items()
        ]
        error = (smoke or {}).get("error") or report["error"]
        if not healthy and error and error.get("hint"):
            lines += ["", f"Hint: {error['hint']}"]
        payload = {"healthy": healthy, "checks": checks, "capabilities": report, "smoke_test": smoke}
        exit_code = 0 if healthy else code_for(error or {}) if error else 1
        if as_json:
            print(
                json.dumps({"ok": healthy, **payload, "exit_code": exit_code}, ensure_ascii=False, indent=2)
            )
        else:
            print("\n".join(lines))
        if exit_code:
            raise Exit(exit_code)


@app.command()
def models(
    refresh: Annotated[bool, typer.Option("--refresh", help="Ignore the cached check.")] = False,
    as_json: Json = False,
) -> None:
    """List configured models and whether your credentials can use them."""
    with session(as_json) as client:
        data = client.get("/models", refresh=refresh)
        emit(
            as_json,
            data,
            table(
                data["models"], {"id": "MODEL", "status": "ACCESS", "default": "DEFAULT", "detail": "DETAIL"}
            ),
        )


@app.command()
def voices(
    search: Annotated[str | None, typer.Option(help="Match name or description.")] = None,
    language: Annotated[str | None, typer.Option(help="Catalogue language, e.g. id or en-US.")] = None,
    gender: Annotated[str | None, typer.Option(help="female, male or neutral.")] = None,
    limit: Annotated[int, typer.Option(min=1, max=2000)] = 100,
    refresh: Annotated[bool, typer.Option("--refresh", help="Ignore the cached list.")] = False,
    as_json: Json = False,
) -> None:
    """List Google's voices. For your own profiles use `voice voice list`."""
    with session(as_json) as client:
        data = client.get(
            "/provider-voices", search=search, language=language, gender=gender, limit=limit, refresh=refresh
        )
        if data["warning"]:
            note(data["warning"])
        columns = {
            "id": "ID",
            "name": "NAME",
            "language": "LANGUAGE",
            "gender": "GENDER",
            "kind": "KIND",
            "description": "DESCRIPTION",
        }
        text = table(data["voices"], columns)
        if data["total"] > len(data["voices"]):
            text += f"\n({len(data['voices'])} of {data['total']} shown)"
        emit(as_json, data, text)


# -- generation --------------------------------------------------------------------


@app.command()
def generate(
    text: Annotated[str | None, typer.Argument(help="Text to speak, or '-' to read stdin.")] = None,
    text_file: Annotated[
        str | None, typer.Option("--text-file", "-f", help="Read the text from a UTF-8 file.")
    ] = None,
    voice: Annotated[str | None, typer.Option("--voice", "-v", help="Profile id, or google:<name>.")] = None,
    language: Annotated[
        str | None, typer.Option("--language", "-l", help="en-US (default), en-GB, en-AU, en-IN or id-ID.")
    ] = None,
    project: Annotated[str, typer.Option("--project", "-p")] = "default",
    scene: Annotated[
        str | None, typer.Option("--scene", help="Scene id; a new one is made up when omitted.")
    ] = None,
    style: Annotated[str | None, typer.Option("--style", "-s", help="Emotion and delivery.")] = None,
    pace: Annotated[str | None, typer.Option("--pace", help="slow, normal or fast.")] = None,
    model: Annotated[str | None, typer.Option("--model", "-m")] = None,
    output_filename: Annotated[
        str | None, typer.Option("--output-filename", help="Name inside the project, ending in .wav.")
    ] = None,
    mp3: Annotated[bool, typer.Option("--mp3", help="Also export an MP3.")] = False,
    overwrite: Overwrite = False,
    no_wait: NoWait = False,
    as_json: Json = False,
) -> None:
    """Generate one scene and print the absolute path of the WAV file."""
    if (text is None) == (text_file is None):
        raise StudioError("Give either TEXT or --text-file.", code="validation_error")
    content = read_input(text_file or "-", "text") if text_file or text == "-" else text
    body = {
        "project_id": project, "scene_id": scene, "text": content.strip(), "language": language, "voice_id": voice,
        "style": style, "pace": pace, "model": model, "output_filename": output_filename, "overwrite": overwrite,
    }  # fmt: skip
    with session(as_json) as client:
        job = client.post("/generate", {k: v for k, v in body.items() if v is not None})
        if no_wait and not client.in_process:
            return finish_job(client, job, as_json, True)
        extra: dict[str, Any] = {}
        job = client.wait(job, lambda _: None)
        if job["status"] == "completed":
            audio_id = job["scenes"][0]["audio_id"]
            if mp3:
                extra["mp3_path"] = client.post(f"/audio/{audio_id}/export", {})["output_path"]
            extra["audio"] = client.get(f"/audio/{audio_id}")
        finish_job(client, job, as_json, False, extra)


@app.command()
def batch(
    manifest: Annotated[str | None, typer.Argument(help="Path of a JSON manifest, or '-' for stdin.")] = None,
    resume: Annotated[
        str | None, typer.Option("--resume", metavar="JOB_ID", help="Retry the unfinished scenes of a job.")
    ] = None,
    scene: Annotated[
        list[str] | None, typer.Option("--scene", help="Generate only this scene (repeatable).")
    ] = None,
    create_project: Annotated[
        bool, typer.Option("--create-project", help="Create the project if it is missing.")
    ] = False,
    dry_run: Annotated[
        bool, typer.Option("--dry-run", help="Validate and show the plan without generating.")
    ] = False,
    overwrite: Overwrite = False,
    no_wait: NoWait = False,
    as_json: Json = False,
) -> None:
    """Generate every scene of a manifest, or resume an unfinished job.

    Scenes that already have matching audio are reused. Scenes whose text or voice changed are
    refused unless --overwrite is given.
    """
    if (manifest is None) == (resume is None):
        raise StudioError("Give either a MANIFEST or --resume JOB_ID.", code="validation_error")
    data: Any = None
    if manifest is not None:
        try:
            data = json.loads(read_input(manifest, "manifest"))
        except json.JSONDecodeError as exc:
            raise StudioError(f"The manifest is not valid JSON: {exc}", code="validation_error") from None
    with session(as_json) as client:
        if resume is not None:
            return finish_job(client, client.post(f"/jobs/{resume}/resume"), as_json, no_wait)
        if dry_run:
            plan = client.post("/batches/validate", data)
            return emit(
                as_json,
                plan,
                table(plan["scenes"], {"scene_id": "SCENE", "action": "ACTION", "output_filename": "FILE"}),
            )
        body = {"manifest": data, "overwrite": overwrite, "create_project": create_project}
        if scene:
            body["scene_ids"] = scene
        finish_job(client, client.post("/batches", body), as_json, no_wait)


@app.command()
def status(
    job_id: Annotated[str | None, typer.Argument(help="Show one job in detail.")] = None,
    as_json: Json = False,
) -> None:
    """Show the overview, or the progress of one job."""
    with session(as_json) as client:
        if job_id:
            job = client.get(f"/jobs/{job_id}")
            rows = [{**s, "message": (s["error"] or {}).get("message")} for s in job["scenes"]]
            columns = {
                "scene_id": "SCENE",
                "status": "STATUS",
                "attempts": "TRIES",
                "output_path": "OUTPUT",
                "message": "ERROR",
            }
            return emit(as_json, {"job": job}, f"{job['id']}: {job['status']}\n{table(rows, columns)}")
        data = {**client.get("/status"), "server_url": client.server_url}
        lines = [
            f"Server: {client.server_url or 'not running (CLI works without it)'}",
            f"Credentials: {'configured' if data['credentials']['configured'] else 'missing'} ({data['credentials']['api']})",
            f"Data: {data['data_root']}",
            f"Projects: {data['project_count']}   Voices: {data['voice_profile_count']}   "
            f"Audio: {data['usage']['scenes']} files, {data['usage']['audio_seconds']}s",
            "",
            table(data["recent_jobs"], {"id": "JOB", "status": "STATUS", "project_id": "PROJECT", "total": "SCENES", "created_at": "CREATED"}),
        ]  # fmt: skip
        emit(as_json, data, "\n".join(lines))


@app.command()
def cancel(job_id: str, as_json: Json = False) -> None:
    """Stop a job before its next provider call."""
    with session(as_json) as client:
        emit(as_json, {"job": client.post(f"/jobs/{job_id}/cancel")}, "Cancelling.")


# -- audio -----------------------------------------------------------------------------


def resolve_ref(ref: str) -> str:
    return str(Path(ref).resolve()) if ref.lower().endswith((".wav", ".mp3")) else ref


@app.command()
def inspect(
    ref: Annotated[str, typer.Argument(help="Audio id, PROJECT/SCENE, or path of a generated file.")],
    as_json: Json = False,
) -> None:
    """Show the metadata of generated audio and verify the file."""
    with session(as_json) as client:
        audio = client.get("/audio/lookup", ref=resolve_ref(ref))
        check = client.get(f"/audio/{audio['id']}/verify")
        keys = ("output_path", "metadata_path", "transcript", "language", "provider_voice_id", "model", "effective_style",
                "duration_seconds", "sample_rate", "channels", "encoding", "file_size_bytes", "generated_at")  # fmt: skip
        lines = [f"{k}: {audio[k]}" for k in keys if audio[k] is not None]
        lines.append(f"integrity: {'ok' if check['valid'] else '; '.join(check['problems'])}")
        if check["valid"]:
            return emit(as_json, {"audio": audio, "verification": check}, "\n".join(lines))
        if as_json:
            error = {"code": "invalid_audio", "message": " ".join(check["problems"])}
            print(
                json.dumps(
                    {"ok": False, "error": error, "audio": audio, "verification": check, "exit_code": 4},
                    ensure_ascii=False,
                    indent=2,
                )
            )
        else:
            print("\n".join(lines))
        raise Exit(4)


@app.command()
def export(
    ref: Annotated[str, typer.Argument(help="Audio id, PROJECT/SCENE, or path of a generated file.")],
    format: Annotated[str, typer.Option("--format", help="mp3 or wav.")] = "mp3",
    to: Annotated[Path | None, typer.Option("--to", help="Copy to this file or existing directory.")] = None,
    bitrate: Annotated[int, typer.Option(help="MP3 bitrate in kbps: 96, 128, 192, 256 or 320.")] = 192,
    overwrite: Annotated[bool, typer.Option("--overwrite", help="Replace the file given by --to.")] = False,
    as_json: Json = False,
) -> None:
    """Export as MP3, or copy the WAV somewhere else."""
    if format not in ("mp3", "wav"):
        raise StudioError("--format must be mp3 or wav.", code="validation_error")
    with session(as_json) as client:
        audio = client.get("/audio/lookup", ref=resolve_ref(ref))
        result: dict[str, Any] = {"id": audio["id"], "output_path": audio["output_path"]}
        if format == "mp3":
            result = client.post(f"/audio/{audio['id']}/export", {"bitrate_kbps": bitrate})
        if to is not None:
            source = Path(result["output_path"])
            target = to.expanduser().resolve()
            target = target / source.name if target.is_dir() else target
            if target.exists() and not overwrite:
                raise StudioError(
                    f"{target} already exists.", code="output_exists", hint="Use --overwrite to replace it."
                )
            try:
                tmp = temp_path(target.parent, target.suffix)
                try:
                    shutil.copyfile(source, tmp)
                    os.chmod(tmp, 0o644)
                    os.replace(tmp, target)
                finally:
                    tmp.unlink(missing_ok=True)
            except OSError as exc:
                raise StudioError(
                    f"Cannot write {target}: {exc.strerror}.", code="validation_error"
                ) from None
            result = {**result, "output_path": str(target)}
        emit(as_json, result, result["output_path"])


def seconds(value: str | None) -> float | None:
    """'83.5', '1:23.5' or '0:01:23.5'."""
    if value is None:
        return None
    parts = value.strip().split(":")
    try:
        numbers = [float(p) for p in parts]
        if len(parts) > 3 or any(not re.fullmatch(r"\d+(\.\d+)?", p) for p in parts):
            raise ValueError
        if any("." in p for p in parts[:-1]) or any(n >= 60 for n in numbers[1:]):
            raise ValueError
    except ValueError:
        raise StudioError(
            f"{value!r} is not a time.",
            code="validation_error",
            hint="Use seconds (83.5) or m:ss.mmm (1:23.500).",
        ) from None
    return sum(n * 60**i for i, n in enumerate(reversed(numbers)))


@app.command()
def edit(
    source: Annotated[
        str, typer.Argument(help="Audio id, PROJECT/SCENE, path of a generated file, sfx:FILE or music:FILE.")
    ],
    project: Annotated[str, typer.Option("--project", "-p", help="Project to save the result in.")],
    name: Annotated[str, typer.Option("--name", "-n", help="File name of the result; .wav is added.")],
    start: Annotated[str, typer.Option(help="Start time: 83.5 or 1:23.500.")] = "0",
    end: Annotated[str | None, typer.Option(help="End time; default is the end of the audio.")] = None,
    fade_in: Annotated[float, typer.Option(help="Seconds.")] = 0,
    fade_out: Annotated[float, typer.Option(help="Seconds.")] = 0,
    volume: Annotated[float, typer.Option(help="Percent, 1 to 400. 100 keeps the volume.")] = 100,
    overwrite: Annotated[bool, typer.Option("--overwrite", help="Replace an earlier edit.")] = False,
    as_json: Json = False,
) -> None:
    """Cut, fade or change the volume, and save a new file in a project. Uses no quota."""
    body = {
        "source": source if source.startswith(("sfx:", "music:")) else resolve_ref(source),
        "project_id": project,
        "filename": name if name.lower().endswith(".wav") else f"{name}.wav",
        "start_seconds": seconds(start),
        "end_seconds": seconds(end),
        "fade_in_seconds": fade_in,
        "fade_out_seconds": fade_out,
        "volume_percent": volume,
        "overwrite": overwrite,
    }
    with session(as_json) as client:
        audio = client.post("/edits", body)
        if clipped := audio["edit"]["clipped_samples"]:
            note(f"Warning: {clipped} samples were too loud and are distorted. Lower --volume.")
        emit(as_json, {"outputs": [audio["output_path"]], "audio": audio}, audio["output_path"])


# -- sound effects and music ----------------------------------------------------------------


def sound_list(kind: str, search: str | None, as_json: bool) -> None:
    with session(as_json) as client:
        data = client.get(f"/sounds/{kind}", search=search)
        columns = {
            "name": "NAME",
            "duration_seconds": "SECONDS",
            "description": "DESCRIPTION",
            "path": "PATH",
        }
        emit(as_json, data, f"{data['folder']}\n{table(data['items'], columns)}")


def sound_add(
    kind: str, file: Path, name: str | None, description: str, overwrite: bool, as_json: bool
) -> None:
    try:
        content = file.expanduser().read_bytes()
    except OSError as exc:
        raise StudioError(f"Cannot read {str(file)!r}: {exc.strerror}.", code="validation_error") from None
    params = {"name": name or file.name, "description": description, "overwrite": overwrite}
    with session(as_json) as client:
        made = client.request("PUT", f"/sounds/{kind}/file", params=params, content=content)
        emit(as_json, {"sound": made}, made["path"])


Search = Annotated[str | None, typer.Option(help="Words in the file name or description.")]
SoundFile = Annotated[Path, typer.Argument(help="A .wav, .mp3, .flac or .ogg file to copy in.")]
SoundNameOption = Annotated[str | None, typer.Option("--name", help="Store under another file name.")]
SoundNote = Annotated[str, typer.Option(help="What it sounds like, to find it later.")]


@sfx_app.command("list")
def sfx_list(search: Search = None, as_json: Json = False) -> None:
    """List stored sound effects with their paths."""
    sound_list("sfx", search, as_json)


@sfx_app.command("add")
def sfx_add(
    file: SoundFile, name: SoundNameOption = None, description: SoundNote = "", overwrite: Overwrite = False,
    as_json: Json = False,
) -> None:  # fmt: skip
    """Copy a sound effect into the library."""
    sound_add("sfx", file, name, description, overwrite, as_json)


@music_app.command("list")
def music_list(search: Search = None, as_json: Json = False) -> None:
    """List stored background music with its paths."""
    sound_list("music", search, as_json)


@music_app.command("add")
def music_add(
    file: SoundFile, name: SoundNameOption = None, description: SoundNote = "", overwrite: Overwrite = False,
    as_json: Json = False,
) -> None:  # fmt: skip
    """Copy background music into the library."""
    sound_add("music", file, name, description, overwrite, as_json)


# -- voice profiles -----------------------------------------------------------------------


@voice_app.command("list")
def voice_list(
    language: Annotated[str | None, typer.Option(help="Only voices set up for this language.")] = None,
    search: Annotated[str | None, typer.Option()] = None,
    as_json: Json = False,
) -> None:
    """List voice profiles."""
    with session(as_json) as client:
        data = client.get("/voices", language=language, search=search)
        columns = {
            "id": "ID",
            "name": "NAME",
            "language": "LANGUAGE",
            "provider_voice_id": "PROVIDER VOICE",
            "kind": "KIND",
        }
        emit(as_json, data, table(data["voices"], columns))


@voice_app.command("create")
def voice_create(
    name: Annotated[str, typer.Argument(help="Display name.")],
    provider_voice: Annotated[
        str | None, typer.Option("--provider-voice", help="A voice id from `voice voices`.")
    ] = None,
    design: Annotated[
        str | None, typer.Option("--design", help="Preview: describe a new voice for Google to create.")
    ] = None,
    voice_id: Annotated[str | None, typer.Option("--id")] = None,
    language: Annotated[str, typer.Option("--language", "-l")] = "en-US",
    also: Annotated[
        list[str] | None, typer.Option("--also", help="Additional language (repeatable).")
    ] = None,
    accent: Annotated[str, typer.Option()] = "",
    description: Annotated[str, typer.Option(help="Character description.")] = "",
    style: Annotated[str, typer.Option(help="Default style.")] = "",
    pace: Annotated[str, typer.Option(help="Default pace: slow, normal or fast.")] = "normal",
    as_json: Json = False,
) -> None:
    """Create a profile from a provider voice, or design a new voice (Preview)."""
    if (provider_voice is None) == (design is None):
        raise StudioError("Give either --provider-voice or --design.", code="validation_error")
    body: dict[str, Any] = {
        "name": name, "language": language, "additional_languages": also or [], "accent": accent,
        "character_description": description, "default_style": style, "default_pace": pace,
        **({"id": voice_id} if voice_id else {}),
    }  # fmt: skip
    with session(as_json) as client:
        if design is not None:
            made = client.post("/voices/design", {**body, "prompt": design})
        else:
            made = client.post("/voices", {**body, "provider_voice_id": provider_voice})
        emit(as_json, {"voice": made}, made["id"])


# -- projects --------------------------------------------------------------------------------


@project_app.command("create")
def project_create(
    name: Annotated[str | None, typer.Argument(help="Display name; defaults to the id.")] = None,
    project_id: Annotated[str | None, typer.Option("--id", help="Defaults to a slug of the name.")] = None,
    description: Annotated[str, typer.Option()] = "",
    language: Annotated[str, typer.Option("--language", "-l")] = "en-US",
    as_json: Json = False,
) -> None:
    """Create a project."""
    if not (name or project_id):
        raise StudioError("Give a NAME or --id.", code="validation_error")
    body = {"name": name or project_id, "description": description, "default_language": language}
    with session(as_json) as client:
        made = client.post("/projects", {**body, **({"id": project_id} if project_id else {})})
        emit(as_json, {"project": made}, f"{made['id']}\n{made['path']}")


@project_app.command("list")
def project_list(
    include_archived: Annotated[bool, typer.Option("--archived", help="Include archived projects.")] = False,
    as_json: Json = False,
) -> None:
    """List projects."""
    with session(as_json) as client:
        data = client.get("/projects", include_archived=include_archived)
        columns = {
            "id": "ID",
            "name": "NAME",
            "scene_count": "SCENES",
            "total_duration_seconds": "SECONDS",
            "path": "PATH",
        }
        emit(as_json, data, table(data["projects"], columns))


@project_app.command("show")
def project_show(project_id: str, as_json: Json = False) -> None:
    """Show a project's scenes in order, with file references."""
    with session(as_json) as client:
        project = client.get(f"/projects/{project_id}")
        manifest = client.get(f"/projects/{project_id}/manifest")
        columns = {
            "order": "#",
            "scene_id": "SCENE",
            "duration_seconds": "SECONDS",
            "language": "LANGUAGE",
            "audio": "AUDIO",
        }
        emit(
            as_json,
            {"project": project, "manifest": manifest},
            f"{project['path']}\n{table(manifest['scenes'], columns)}",
        )


@app.command()
def server() -> None:
    """Run the dashboard and REST API until Ctrl+C. There is no --json: it does not return."""
    from voice_studio.config import load_config
    from voice_studio.server import serve

    config = load_config()
    note(f"AI Voice Studio: http://{config.host}:{config.port}   (API docs at /docs, Ctrl+C to stop)")
    serve(config)


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    as_json = "--json" in args
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")  # Windows consoles default to a legacy code page
    configure_logging(
        os.environ.get("VOICE_LOG_LEVEL", "WARNING").upper() if args[:1] != ["server"] else "INFO"
    )
    try:
        try:
            result = typer.main.get_command(app).main(args, prog_name="voice", standalone_mode=False)
            return result if isinstance(result, int) else 0
        except StudioError as exc:
            fail(as_json, exc.to_dict(), code_for(exc.to_dict(), exc.http_status))
        except Exception as exc:
            if isinstance(exc, Exit):
                raise
            if type(exc).__name__ in ("Abort", "NoArgsIsHelpError"):
                return 130 if type(exc).__name__ == "Abort" else 2
            if not hasattr(exc, "format_message"):
                raise
            fail(
                as_json,
                {"code": "usage_error", "message": exc.format_message(), "hint": "Add --help for usage."},
                2,
            )
    except Exit as exc:
        return exc.code
    except KeyboardInterrupt:
        return 130
    except Exception as exc:
        import logging

        logging.getLogger("voice").exception("Unexpected error")
        try:
            fail(as_json, {"code": "internal_error", "message": f"Unexpected error: {type(exc).__name__}"}, 1)
        except Exit as done:
            return done.code
    return 0


def entrypoint() -> NoReturn:
    sys.exit(main())


if __name__ == "__main__":
    entrypoint()
