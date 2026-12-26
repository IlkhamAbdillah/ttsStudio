"""FastAPI application: the REST API, OpenAPI docs and the static dashboard."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import FastAPI, Query, Request, Response
from fastapi import Path as PathParam
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from starlette.exceptions import HTTPException

from .. import __version__
from ..config import Config, load_config
from ..errors import NotFound, StudioError
from ..paths import temp_path
from ..schemas import (
    LANGUAGES,
    AudioRename,
    BatchManifest,
    BatchRequest,
    CredentialUpdate,
    EditRequest,
    ErrorResponse,
    ExportRequest,
    GenerateRequest,
    PreviewRequest,
    ProjectCreate,
    ProjectUpdate,
    ScriptImport,
    SettingsUpdate,
    SoundUpdate,
    VoiceCreate,
    VoiceDesign,
    VoiceDuplicate,
    VoiceUpdate,
)
from ..services.projects import describe_errors
from ..services.sounds import TYPES, Kind, sound_filename
from ..services.studio import ProviderFactory, Studio, google_factory
from .security import COOKIE, LocalGuard, load_token, session_value

log = logging.getLogger(__name__)
API = "/api/v1"
Json = dict[str, Any]
Limit = Annotated[int, Query(ge=1, le=200)]
Offset = Annotated[int, Query(ge=0)]
SoundName = Annotated[str, Query(min_length=1, max_length=500)]
PreviewId = Annotated[str, PathParam(pattern=r"^[0-9a-f]{32}$")]

DESCRIPTION = """
Local API of AI Voice Studio. Read endpoints are open to this machine; every
`POST`, `PUT`, `PATCH` and `DELETE` needs `Authorization: Bearer <token>`, where
the token is in `<data root>/.runtime/token`. Errors always have the form
`{"error": {"code", "message", "retryable", "hint"?, "details"?}}`.
"""


def create_app(
    config: Config | None = None,
    provider_factory: ProviderFactory = google_factory,
    *,
    studio: Studio | None = None,
) -> FastAPI:
    studio = studio or Studio(config or load_config(), provider_factory)
    config = studio.config
    token = load_token(config.runtime_dir)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        studio.start()
        yield
        studio.stop()

    errors: Any = {code: {"model": ErrorResponse} for code in (401, 404, 409, 422)}
    app = FastAPI(
        title="AI Voice Studio",
        version=__version__,
        description=DESCRIPTION,
        lifespan=lifespan,
        responses=errors,
    )
    app.state.studio = studio
    app.state.token = token

    @app.exception_handler(StudioError)
    async def _studio_error(_: Request, exc: StudioError) -> JSONResponse:
        headers = {"Retry-After": str(int(exc.retry_after) + 1)} if exc.retry_after else None
        return JSONResponse({"error": exc.to_dict()}, status_code=exc.http_status, headers=headers)

    @app.exception_handler(RequestValidationError)
    async def _invalid(_: Request, exc: RequestValidationError) -> JSONResponse:
        problems = describe_errors(exc.errors())
        first = problems[0] if problems else {"field": "", "problem": "invalid request"}
        message = f"{first['field']}: {first['problem']}" if first["field"] else first["problem"]
        body = {
            "code": "validation_error",
            "message": message,
            "retryable": False,
            "details": {"errors": problems},
        }
        return JSONResponse({"error": body}, status_code=422)

    @app.exception_handler(HTTPException)
    async def _http(_: Request, exc: HTTPException) -> JSONResponse:
        code = {404: "not_found", 405: "method_not_allowed"}.get(exc.status_code, "http_error")
        return JSONResponse(
            {"error": {"code": code, "message": str(exc.detail), "retryable": False}},
            status_code=exc.status_code,
        )

    @app.exception_handler(Exception)
    async def _crash(request: Request, exc: Exception) -> JSONResponse:
        log.error("Unhandled error in %s %s", request.method, request.url.path, exc_info=exc)
        body = {
            "code": "internal_error",
            "message": "Internal error. See the server log.",
            "retryable": False,
        }
        return JSONResponse({"error": body}, status_code=500)

    # -- system ------------------------------------------------------------------

    @app.get(f"{API}/health", tags=["system"])
    def health() -> Json:
        """Liveness, version and data root. Never contacts Google."""
        return studio.health()

    @app.get(f"{API}/session", tags=["system"])
    def session(request: Request, response: Response) -> Json:
        """Gives the dashboard its session cookie. Agents should use the bearer token."""
        if request.headers.get("sec-fetch-site", "same-origin") in ("same-origin", "none"):
            response.set_cookie(COOKIE, session_value(token), httponly=True, samesite="strict", path="/api")
        return {"ok": True}

    @app.get(f"{API}/status", tags=["system"])
    def status() -> Json:
        """Overview: counts, recent jobs and audio, provider-reported usage."""
        return studio.overview()

    @app.get(f"{API}/capabilities", tags=["provider"])
    def capabilities(refresh: bool = False) -> Json:
        """What the configured credentials can do. Uses free read-only calls, cached for 5 minutes."""
        return studio.capabilities(refresh)

    @app.post(f"{API}/capabilities/smoke-test", tags=["provider"])
    def smoke_test(model: str | None = None, language: Literal["en-US", "id-ID"] = "en-US") -> Json:
        """Generate one short sentence for real. Consumes a little quota."""
        return studio.smoke_test(model, language)

    @app.get(f"{API}/models", tags=["provider"])
    def models(refresh: bool = False) -> Json:
        return studio.models(refresh)

    @app.get(f"{API}/languages", tags=["provider"])
    def languages() -> Json:
        return {"languages": [{"code": k, "name": v} for k, v in LANGUAGES.items()]}

    @app.get(f"{API}/provider-voices", tags=["provider"])
    def provider_voices(search: str | None = None, language: str | None = None, gender: str | None = None,
                        limit: Annotated[int, Query(ge=1, le=2000)] = 2000, refresh: bool = False) -> Json:  # fmt: skip
        """Google's voices. `source` says whether the list is live or from documentation."""
        info, voices = studio.voices.catalogue(refresh)
        needle = (search or "").lower()
        hits = [
            v
            for v in voices
            if needle in f"{v.id} {v.name} {v.description} {v.accent or ''}".lower()
            and (not language or (v.language or "").lower().startswith(language.lower()))
            and (not gender or v.gender == gender)
        ]
        return {**info, "total": len(hits), "voices": [v.to_dict() for v in hits[:limit]]}

    # -- voice profiles -------------------------------------------------------------

    @app.get(f"{API}/voices", tags=["voices"])
    def list_voices(
        language: str | None = None, search: str | None = None, favorite: bool | None = None
    ) -> Json:
        return {"voices": studio.voices.list(language, search, favorite)}

    @app.post(f"{API}/voices", tags=["voices"], status_code=201)
    def create_voice(data: VoiceCreate) -> Json:
        return studio.voices.create(data)

    @app.post(f"{API}/voices/design", tags=["voices"], status_code=201)
    def design_voice(data: VoiceDesign) -> Json:
        """Preview feature: create a new voice at Google from a description."""
        return studio.design_voice(data)

    @app.get(f"{API}/voices/{{voice_id}}", tags=["voices"])
    def get_voice(voice_id: str) -> Json:
        return studio.voices.get(voice_id)

    @app.patch(f"{API}/voices/{{voice_id}}", tags=["voices"])
    def update_voice(voice_id: str, data: VoiceUpdate) -> Json:
        return studio.voices.update(voice_id, data)

    @app.delete(f"{API}/voices/{{voice_id}}", tags=["voices"])
    def delete_voice(voice_id: str, delete_provider_voice: bool = False) -> Json:
        return studio.voices.delete(voice_id, delete_provider_voice)

    @app.post(f"{API}/voices/{{voice_id}}/duplicate", tags=["voices"], status_code=201)
    def duplicate_voice(voice_id: str, data: VoiceDuplicate) -> Json:
        return studio.voices.duplicate(voice_id, data)

    @app.get(f"{API}/voices/{{voice_id}}/sample", tags=["voices"], response_class=FileResponse)
    def voice_sample(voice_id: str) -> FileResponse:
        """The sample Google returned when a designed voice was created."""
        return FileResponse(studio.voices.sample(voice_id), media_type="audio/wav")

    @app.post(f"{API}/previews", tags=["generation"])
    def preview(data: PreviewRequest) -> Json:
        """A short sample outside any project. Identical previews are served from disk."""
        return {**(result := studio.preview(data)), "url": f"{API}/previews/{result['preview_id']}"}

    @app.get(f"{API}/previews/{{preview_id}}", tags=["generation"], response_class=FileResponse)
    def preview_file(preview_id: PreviewId) -> FileResponse:
        path = studio.preview_file(preview_id)
        if path is None:
            raise NotFound("The preview no longer exists.")
        return FileResponse(path, media_type="audio/wav")

    # -- projects ----------------------------------------------------------------------

    @app.get(f"{API}/projects", tags=["projects"])
    def list_projects(include_archived: bool = False) -> Json:
        return {"projects": studio.projects.list(include_archived)}

    @app.post(f"{API}/projects", tags=["projects"], status_code=201)
    def create_project(data: ProjectCreate) -> Json:
        return studio.projects.create(data)

    @app.get(f"{API}/projects/{{project_id}}", tags=["projects"])
    def get_project(project_id: str) -> Json:
        return studio.projects.get(project_id)

    @app.patch(f"{API}/projects/{{project_id}}", tags=["projects"])
    def update_project(project_id: str, data: ProjectUpdate) -> Json:
        """Rename, describe, archive or unarchive."""
        return studio.projects.update(project_id, data)

    @app.delete(f"{API}/projects/{{project_id}}", tags=["projects"])
    def delete_project(project_id: str, confirm: str | None = None) -> Json:
        """Irreversible. `confirm` must repeat the project id."""
        return studio.projects.delete(project_id, confirm)

    @app.get(f"{API}/projects/{{project_id}}/manifest", tags=["projects"])
    def project_manifest(project_id: str) -> Json:
        """Scene order and file references, as stored in project.json."""
        return studio.projects.manifest(project_id)

    @app.get(f"{API}/projects/{{project_id}}/scripts", tags=["projects"])
    def list_scripts(project_id: str) -> Json:
        return {"scripts": studio.projects.scripts(project_id)}

    @app.post(f"{API}/projects/{{project_id}}/scripts", tags=["projects"], status_code=201)
    def import_script(project_id: str, data: ScriptImport) -> Json:
        return studio.projects.import_script(project_id, data)

    @app.get(f"{API}/projects/{{project_id}}/scripts/{{filename}}/manifest", tags=["projects"])
    def script_manifest(
        project_id: str, filename: str, language: str | None = None, voice_id: str | None = None
    ) -> Json:
        """A batch manifest made from a script: one scene per paragraph for text files."""
        return studio.projects.script_manifest(project_id, filename, language, voice_id)

    @app.delete(f"{API}/projects/{{project_id}}/scripts/{{filename}}", tags=["projects"])
    def delete_script(project_id: str, filename: str) -> Json:
        return studio.projects.delete_script(project_id, filename)

    # -- generation ----------------------------------------------------------------------

    @app.post(f"{API}/generate", tags=["generation"], status_code=202)
    def generate(data: GenerateRequest) -> Json:
        """Start one scene. Poll the returned job."""
        return studio.engine.generate(data)

    @app.post(f"{API}/batches", tags=["generation"], status_code=202)
    def batch(data: BatchRequest) -> Json:
        """Start a batch. An identical batch that is still running is returned instead of repeated."""
        return studio.engine.batch(
            data.manifest,
            overwrite=data.overwrite,
            scene_ids=data.scene_ids,
            create_project=data.create_project,
        )

    @app.post(f"{API}/batches/validate", tags=["generation"])
    def validate_batch(data: BatchManifest) -> Json:
        """Dry run without using quota."""
        return studio.engine.validate_batch(data)

    @app.get(f"{API}/jobs", tags=["jobs"])
    def list_jobs(
        project_id: str | None = None, status: str | None = None, limit: Limit = 50, offset: Offset = 0
    ) -> Json:
        return studio.engine.list(project_id, status, limit, offset)

    @app.get(f"{API}/jobs/{{job_id}}", tags=["jobs"])
    def get_job(job_id: str) -> Json:
        return studio.engine.get(job_id)

    @app.post(f"{API}/jobs/{{job_id}}/cancel", tags=["jobs"])
    def cancel_job(job_id: str) -> Json:
        """Stops before the next provider call. A call already in flight is finished and kept."""
        return studio.engine.cancel(job_id)

    @app.post(f"{API}/jobs/{{job_id}}/resume", tags=["jobs"], status_code=202)
    def resume_job(job_id: str) -> Json:
        """Retry only the scenes that have not succeeded."""
        return studio.engine.resume(job_id)

    # -- audio library ----------------------------------------------------------------------

    @app.get(f"{API}/audio", tags=["audio"])
    def search_audio(
        project_id: str | None = None, search: str | None = None, language: str | None = None,
        voice_id: str | None = None, order: Literal["recent", "scene"] = "recent", limit: Limit = 50, offset: Offset = 0,
    ) -> Json:  # fmt: skip
        return studio.library.search(
            project_id=project_id,
            search=search,
            language=language,
            voice_id=voice_id,
            order=order,
            limit=limit,
            offset=offset,
        )

    @app.get(f"{API}/audio/lookup", tags=["audio"])
    def lookup_audio(ref: Annotated[str, Query(max_length=1000)]) -> Json:
        """Find audio by id, `project/scene` or absolute file path."""
        return studio.library.lookup(ref)

    @app.get(f"{API}/audio/{{audio_id}}", tags=["audio"])
    def get_audio(audio_id: str) -> Json:
        """Full metadata of one generated scene."""
        return studio.library.get(audio_id)

    @app.patch(f"{API}/audio/{{audio_id}}", tags=["audio"])
    def rename_audio(audio_id: str, data: AudioRename) -> Json:
        return studio.library.rename(audio_id, data.filename)

    @app.delete(f"{API}/audio/{{audio_id}}", tags=["audio"])
    def delete_audio(audio_id: str) -> Json:
        return studio.library.delete(audio_id)

    @app.get(f"{API}/audio/{{audio_id}}/verify", tags=["audio"])
    def verify_audio(audio_id: str) -> Json:
        return studio.library.verify(audio_id)

    @app.post(f"{API}/audio/{{audio_id}}/export", tags=["audio"])
    def export_audio(audio_id: str, data: ExportRequest) -> Json:
        return studio.library.export(audio_id, data.bitrate_kbps)

    @app.get(f"{API}/audio/{{audio_id}}/file", tags=["audio"], response_class=FileResponse)
    def audio_file(
        audio_id: str, format: Literal["wav", "mp3"] = "wav", download: bool = False
    ) -> FileResponse:
        path = studio.library.file(audio_id, format)
        return FileResponse(
            path,
            media_type="audio/wav" if format == "wav" else "audio/mpeg",
            filename=path.name,
            content_disposition_type="attachment" if download else "inline",
        )

    @app.post(f"{API}/edits", tags=["audio"], status_code=201)
    def edit_audio(data: EditRequest) -> Json:
        """Cut, fade and change the volume, and save the result in a project. The source is not changed."""
        return studio.edits.create(data)

    # -- sound effects and music --------------------------------------------------------------------

    @app.get(f"{API}/sounds/{{kind}}", tags=["sounds"])
    def list_sounds(kind: Kind, search: Annotated[str | None, Query(max_length=200)] = None) -> Json:
        """Every audio file in the folder. `path` is absolute and can be used directly."""
        return studio.sounds.list(kind, search)

    @app.put(
        f"{API}/sounds/{{kind}}/file",
        tags=["sounds"],
        status_code=201,
        openapi_extra={
            "requestBody": {
                "required": True,
                "content": {"application/octet-stream": {"schema": {"type": "string", "format": "binary"}}},
            }
        },
    )
    async def add_sound(
        request: Request, kind: Kind, name: SoundName,
        description: Annotated[str, Query(max_length=1000)] = "", overwrite: bool = False,
    ) -> Json:  # fmt: skip
        """Add a file. The request body is the file itself, at most 300 MB."""
        name = sound_filename(name)
        tmp = temp_path(config.runtime_dir, Path(name).suffix)
        try:
            with tmp.open("wb") as handle:
                async for chunk in request.stream():
                    handle.write(chunk)
            return await run_in_threadpool(
                studio.sounds.add, kind, name, tmp, description.strip(), overwrite=overwrite
            )
        finally:
            tmp.unlink(missing_ok=True)

    @app.get(f"{API}/sounds/{{kind}}/file", tags=["sounds"], response_class=FileResponse)
    def sound_file(kind: Kind, name: SoundName, download: bool = False) -> FileResponse:
        path = studio.sounds.path(kind, name)
        return FileResponse(
            path,
            media_type=TYPES[path.suffix.lower()],
            filename=path.name,
            content_disposition_type="attachment" if download else "inline",
        )

    @app.patch(f"{API}/sounds/{{kind}}/file", tags=["sounds"])
    def update_sound(kind: Kind, name: SoundName, data: SoundUpdate) -> Json:
        """Rename or describe a file."""
        return studio.sounds.update(kind, name, data.new_name, data.description)

    @app.delete(f"{API}/sounds/{{kind}}/file", tags=["sounds"])
    def delete_sound(kind: Kind, name: SoundName) -> Json:
        return studio.sounds.delete(kind, name)

    # -- settings --------------------------------------------------------------------------------

    @app.get(f"{API}/settings", tags=["settings"])
    def get_settings() -> Json:
        """Never includes credential values, only whether and where they are configured."""
        return studio.settings_view()

    @app.patch(f"{API}/settings", tags=["settings"])
    def update_settings(data: SettingsUpdate) -> Json:
        return studio.update_settings(data)

    @app.put(f"{API}/settings/credentials", tags=["settings"])
    def set_credentials(data: CredentialUpdate) -> Json:
        return studio.set_credentials(data)

    @app.delete(f"{API}/settings/credentials", tags=["settings"])
    def clear_credentials() -> Json:
        return studio.clear_credentials()

    # -- dashboard ----------------------------------------------------------------------------------

    @app.get("/{path:path}", include_in_schema=False)
    def dashboard(path: str) -> Response:
        if path.startswith("api/"):
            raise HTTPException(404, "Unknown API endpoint.")
        return _static(config.frontend_dir, path)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(config.dev_origins),
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["Content-Type", "Authorization"],
    )
    app.add_middleware(LocalGuard, token=token, port=config.port, dev_origins=config.dev_origins)
    return app


def _static(root: Path, path: str) -> Response:
    if not (root / "index.html").is_file():
        return HTMLResponse(
            "<h1>AI Voice Studio</h1><p>The API is running, but the dashboard has not been built yet. Run "
            "<code>npm ci &amp;&amp; npm run build</code> in <code>frontend/</code>, then reload.</p>"
            '<p><a href="/docs">API documentation</a></p>',
            status_code=200 if not path else 404,
        )
    base = root.resolve()
    clean = path.strip("/")
    for candidate in (clean, f"{clean}.html", f"{clean}/index.html") if clean else ("index.html",):
        target = (base / candidate).resolve()
        if target.is_relative_to(base) and target.is_file():
            immutable = clean.startswith("_next/static/")
            return FileResponse(
                target,
                headers={"Cache-Control": "public, max-age=31536000, immutable" if immutable else "no-cache"},
            )
    missing = base / "404.html"
    return (
        FileResponse(missing, status_code=404)
        if missing.is_file()
        else HTMLResponse("Not found", status_code=404)
    )
