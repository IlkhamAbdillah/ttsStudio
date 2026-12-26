"""The generation engine: every request, single or batch, becomes a resumable job."""

from __future__ import annotations

import logging
import threading
import time
import uuid
from collections.abc import Callable
from datetime import datetime
from typing import Any

from sqlalchemy import func, select, update

from ..config import Config
from ..db import AudioScene, Database, Job, JobScene, now_iso
from ..errors import (
    Conflict,
    JobCancelled,
    MissingCredentials,
    NotFound,
    OutputExists,
    StudioError,
    ValidationFailed,
)
from ..paths import validate_filename
from ..providers.base import TTSProvider
from ..schemas import BatchManifest, GenerateRequest, ProjectCreate, Scene
from .library import LibraryService
from .projects import ACTIVE, ProjectService, active_scene_ids
from .rendering import Renderer, effective_style, fingerprint
from .settings import SettingsService
from .voices import VoiceService

log = logging.getLogger(__name__)
HEARTBEAT = 5.0
STALE_AFTER = 45.0
DONE = ("succeeded", "skipped")


class _Interrupted(Exception):
    """The process is stopping, or the job was taken over; leave the scene pending."""


class Engine:
    def __init__(
        self, *, db: Database, projects: ProjectService, voices: VoiceService, library: LibraryService,
        settings: SettingsService, renderer: Renderer, config: Callable[[], Config], provider: Callable[[], TTSProvider],
        on_success: Callable[[str, str], None],
    ) -> None:  # fmt: skip
        self.db, self.projects, self.voices, self.library = db, projects, voices, library
        self.settings, self.renderer, self.config, self.provider = settings, renderer, config, provider
        self.on_success = on_success
        self._stop = threading.Event()
        self._threads: dict[str, threading.Thread] = {}
        self._lock = threading.Lock()
        self._heart: threading.Thread | None = None

    # -- lifecycle ---------------------------------------------------------------

    def start(self) -> None:
        self._recover()
        self._heart = threading.Thread(target=self._beat, name="job-heartbeat", daemon=True)
        self._heart.start()

    def stop(self, grace: float = 15.0) -> None:
        """Let provider calls in flight finish briefly, then leave the rest resumable."""
        self._stop.set()
        deadline = time.monotonic() + grace
        with self._lock:
            threads = dict(self._threads)
        for thread in threads.values():
            thread.join(max(0.0, deadline - time.monotonic()))
        if threads:
            self._interrupt(Job.id.in_(threads))

    def _beat(self) -> None:
        while not self._stop.wait(HEARTBEAT):
            with self._lock:
                mine = list(self._threads)
            try:
                if mine:
                    with self.db.session() as s:
                        s.execute(update(Job).where(Job.id.in_(mine)).values(heartbeat=time.time()))
                self._recover()
            except Exception:
                log.exception("Heartbeat failed")

    def _recover(self) -> None:
        """Release jobs whose process died, whichever process that was."""
        self._interrupt(Job.heartbeat < time.time() - STALE_AFTER)

    def _interrupt(self, condition: Any) -> None:
        with self.db.session() as s:
            for job in s.scalars(select(Job).where(Job.status.in_(ACTIVE), condition)):
                job.status, job.finished_at = "interrupted", now_iso()
                for scene in job.scenes:
                    if scene.status == "running":
                        scene.status = "pending"

    # -- validation ----------------------------------------------------------------

    def _resolve_scene(
        self, scene: Scene, defaults: dict[str, Any], settings: dict[str, Any]
    ) -> dict[str, Any]:
        config = self.config()
        language = scene.language or defaults["language"]
        model = scene.model or defaults.get("model") or settings["default_model"]
        if model not in config.models:
            raise ValidationFailed(
                f"Unknown model {model!r}.",
                code="invalid_model",
                hint="Configured models: " + ", ".join(config.models),
            )
        filename = validate_filename(scene.output_filename or f"{scene.id}.wav", (".wav",))
        turns = []
        raw = scene.dialogue or [None]
        for turn in raw:
            ref = (
                turn.voice_id
                if turn
                else scene.voice_id or defaults.get("voice_id") or settings["default_voice_id"]
            )
            if not ref:
                raise ValidationFailed(
                    "No voice was given and no default voice is set.",
                    code="invalid_voice",
                    hint="Pass voice_id (see `voice voice list`).",
                )
            voice = self.voices.resolve(ref, language)
            style = next(
                (
                    v
                    for v in (turn.style if turn else None, scene.style, defaults.get("style"))
                    if v is not None
                ),
                voice.default_style,
            )
            turns.append(
                {
                    "text": turn.text if turn else scene.text,
                    "speaker": turn.speaker if turn else None,
                    "voice_id": ref,
                    "provider": voice.provider,
                    "provider_voice_id": voice.provider_voice_id,
                    "voice_profile": voice.profile,
                    "effective_style": effective_style(style, scene.pace or voice.default_pace),
                    "style": style,
                    "pace": scene.pace or voice.default_pace,
                }
            )
        gap = settings["dialogue_gap_ms"] if len(turns) > 1 else 0
        acoustic = {
            "turns": [
                [t[k] for k in ("text", "speaker", "provider", "provider_voice_id", "effective_style")]
                for t in turns
            ],
            "model": model,
            "language": language,
            "gap_ms": gap,
            "rate": settings["output_sample_rate"],
            "channels": settings["output_channels"],
        }
        return {
            "scene_id": scene.id,
            "language": language,
            "model": model,
            "style": turns[0]["style"] if not scene.dialogue else scene.style,
            "pace": turns[0]["pace"] if not scene.dialogue else scene.pace,
            "speaker": scene.speaker,
            "dialogue": bool(scene.dialogue),
            "turns": turns,
            "gap_ms": gap,
            "output_filename": filename,
            "output_sample_rate": settings["output_sample_rate"],
            "output_channels": settings["output_channels"],
            "fingerprint": fingerprint(acoustic),
        }

    def _resolve_all(self, scenes: list[Scene], defaults: dict[str, Any]) -> list[dict[str, Any]]:
        settings = self.settings.values(self.config())
        resolved, problems = [], []
        for scene in scenes:
            try:
                resolved.append(self._resolve_scene(scene, defaults, settings))
            except StudioError as exc:
                problems.append({"scene_id": scene.id, **exc.to_dict()})
        if len(problems) == 1 and len(scenes) == 1:
            p = problems[0]
            raise ValidationFailed(p["message"], code=p["code"], hint=p.get("hint"), details=p.get("details"))
        if problems:
            raise ValidationFailed(
                f"{len(problems)} of {len(scenes)} scenes are not valid. Nothing was generated.",
                code="invalid_scenes",
                details={"scenes": problems},
            )
        return resolved

    @staticmethod
    def _batch_defaults(manifest: BatchManifest) -> dict[str, Any]:
        return {
            "language": manifest.default_language,
            "voice_id": manifest.default_voice_id,
            "model": manifest.default_model,
            "style": manifest.default_style,
        }

    def validate_batch(self, manifest: BatchManifest) -> dict[str, Any]:
        """Dry run: check everything that can be checked without spending quota."""
        resolved = self._resolve_all(manifest.scenes, self._batch_defaults(manifest))
        plan = []
        for request in resolved:
            existing = self.library.find(manifest.project_id, request["scene_id"])
            action = "generate"
            if existing is not None and self.library.is_intact(existing):
                action = "reuse" if existing.fingerprint == request["fingerprint"] else "needs_overwrite"
            plan.append(
                {
                    "scene_id": request["scene_id"],
                    "action": action,
                    "output_filename": request["output_filename"],
                }
            )
        return {"valid": True, "scene_count": len(plan), "scenes": plan}

    # -- submission ----------------------------------------------------------------

    def _require_credentials(self) -> None:
        provider = self.provider()
        if not provider.configured:
            raise MissingCredentials(
                "No Google credentials are configured.",
                hint="Run `voice setup` or open Settings. See docs/GOOGLE_AUTH_SETUP.md.",
            )

    def generate(self, data: GenerateRequest) -> dict[str, Any]:
        if data.project_id == "default":
            self.projects.create(ProjectCreate(name="Default", id="default"), exist_ok=True)
        project = self.projects.get(data.project_id)
        scene_id = data.scene_id or f"scene_{datetime.now():%Y%m%d_%H%M%S}_{uuid.uuid4().hex[:4]}"
        try:
            scene = Scene(id=scene_id, **data.model_dump(exclude={"project_id", "scene_id", "overwrite"}))
        except ValueError as exc:
            from pydantic import ValidationError

            from .projects import describe_errors

            errors = describe_errors(exc.errors()) if isinstance(exc, ValidationError) else []
            raise ValidationFailed(
                errors[0]["problem"] if errors else str(exc), details={"errors": errors}
            ) from exc
        requests = self._resolve_all([scene], {"language": project["default_language"]})
        return self._submit("single", data.project_id, requests, data.overwrite)

    def batch(
        self, manifest: BatchManifest, *, overwrite: bool, scene_ids: list[str] | None, create_project: bool
    ) -> dict[str, Any]:
        if create_project:
            self.projects.create(
                ProjectCreate(
                    name=manifest.project_id,
                    id=manifest.project_id,
                    default_language=manifest.default_language,
                ),
                exist_ok=True,
            )
        self.projects.get(manifest.project_id)
        requests = self._resolve_all(manifest.scenes, self._batch_defaults(manifest))
        for index, request in enumerate(requests):
            request["manifest_index"] = index
        if scene_ids is not None:
            unknown = sorted(set(scene_ids) - {r["scene_id"] for r in requests})
            if unknown or not scene_ids:
                raise ValidationFailed(
                    f"These scene ids are not in the manifest: {', '.join(unknown) or '(none given)'}."
                )
            requests = [r for r in requests if r["scene_id"] in scene_ids]
        return self._submit("batch", manifest.project_id, requests, overwrite)

    def _submit(
        self, kind: str, project_id: str, requests: list[dict[str, Any]], overwrite: bool
    ) -> dict[str, Any]:
        self._require_credentials()
        self.projects.layout.require_projects_root()  # before any quota is used
        key = fingerprint(
            [
                project_id,
                overwrite,
                [[r["scene_id"], r["fingerprint"], r["output_filename"]] for r in requests],
            ]
        )
        with self.db.session() as s:
            project = self.projects.row(s, project_id)
            if project.archived:
                raise Conflict("The project is archived.", hint="Unarchive it before generating.")
            twin = s.scalar(select(Job.id).where(Job.fingerprint == key, Job.status.in_(ACTIVE)))
            if twin:
                return {**self._dict(s, s.get(Job, twin)), "deduplicated": True}
            busy = active_scene_ids(s, project_id)
            clash = {
                r["scene_id"]: busy[r["scene_id"].lower()] for r in requests if r["scene_id"].lower() in busy
            }
            if clash:
                raise Conflict(
                    "Some of these scenes are already being generated.",
                    code="already_running",
                    details={"scenes": clash},
                )
            self._check_names(s, project_id, requests)
            self._assign_positions(s, project_id, requests)
            job = Job(id=f"job_{uuid.uuid4().hex[:12]}", kind=kind, project_id=project_id, status="queued",
                      fingerprint=key, overwrite=overwrite, heartbeat=time.time())  # fmt: skip
            job.scenes = [
                JobScene(position=n, scene_id=r["scene_id"], request={**r, "project_id": project_id})
                for n, r in enumerate(requests)
            ]
            s.add(job)
            s.flush()
            job_id, result = job.id, self._dict(s, job)
        self._launch(job_id)
        return {**result, "deduplicated": False}

    @staticmethod
    def _check_names(s, project_id: str, requests: list[dict[str, Any]]) -> None:
        """Scene ids and file names must stay distinct on case-insensitive file systems."""
        rows = s.execute(
            select(AudioScene.scene_id, AudioScene.filename).where(AudioScene.project_id == project_id)
        ).all()
        ids = {scene.lower(): scene for scene, _ in rows}
        names = {name.lower(): scene for scene, name in rows}
        for r in requests:
            if ids.get(r["scene_id"].lower(), r["scene_id"]) != r["scene_id"]:
                raise OutputExists(f"Scene id {r['scene_id']!r} differs only by case from an existing scene.")
            if names.get(r["output_filename"].lower(), r["scene_id"]) != r["scene_id"]:
                raise OutputExists(
                    f"The file name {r['output_filename']!r} is already used by scene {names[r['output_filename'].lower()]!r}."
                )

    @staticmethod
    def _assign_positions(s, project_id: str, requests: list[dict[str, Any]]) -> None:
        """Keep manifest order within a batch; place new batches after existing scenes."""
        existing = dict(
            s.execute(
                select(AudioScene.scene_id, AudioScene.position).where(AudioScene.project_id == project_id)
            ).all()
        )
        pending = s.scalars(
            select(JobScene.request).join(Job).where(Job.project_id == project_id, Job.status.in_(ACTIVE))
        ).all()
        end = max([-1, *existing.values(), *(p["position"] for p in pending)]) + 1
        # Anchor on a scene of this manifest that already exists, so partial reruns keep their place.
        anchor = next(
            (
                existing[r["scene_id"]] - r.get("manifest_index", 0)
                for r in requests
                if r["scene_id"] in existing
            ),
            end,
        )
        for r in requests:
            r["position"] = existing.get(r["scene_id"], anchor + r.pop("manifest_index", 0))
            r.pop("manifest_index", None)

    def resume(self, job_id: str) -> dict[str, Any]:
        """Run the unfinished scenes of a job again. Successful scenes are never repeated."""
        self._recover()
        self._require_credentials()
        with self.db.session() as s:
            job = self._job(s, job_id)
            if job.status in ACTIVE:
                return self._dict(s, job)
            todo = [scene for scene in job.scenes if scene.status not in DONE]
            if not todo:
                raise Conflict("Every scene of this job has already succeeded.", code="nothing_to_resume")
            busy = active_scene_ids(s, job.project_id)
            if any(scene.scene_id.lower() in busy for scene in todo):
                raise Conflict("Another job is generating some of these scenes.", code="already_running")
            for scene in todo:
                scene.status, scene.error, scene.attempts = "pending", None, 0
            job.status, job.cancel_requested, job.finished_at, job.heartbeat = (
                "queued",
                False,
                None,
                time.time(),
            )
            s.flush()
            result = self._dict(s, job)
        self._launch(job_id)
        return result

    def cancel(self, job_id: str) -> dict[str, Any]:
        with self.db.session() as s:
            job = self._job(s, job_id)
            if job.status not in ACTIVE:
                raise Conflict(f"The job is not running (status: {job.status}).", code="not_running")
            job.cancel_requested = True
            s.flush()
            return self._dict(s, job)

    # -- queries -----------------------------------------------------------------

    @staticmethod
    def _job(s, job_id: str) -> Job:
        job = s.get(Job, job_id)
        if job is None:
            raise NotFound(f"Job {job_id!r} does not exist.")
        return job

    def _dict(self, s, job: Job, detail: bool = True) -> dict[str, Any]:
        counts = {k: 0 for k in ("pending", "running", "succeeded", "skipped", "failed", "cancelled")}
        for scene in job.scenes:
            counts[scene.status] += 1
        out = {
            "id": job.id,
            "kind": job.kind,
            "project_id": job.project_id,
            "status": job.status,
            "cancel_requested": job.cancel_requested,
            "overwrite": job.overwrite,
            "total": len(job.scenes),
            "counts": counts,
            "resumable": job.status not in ACTIVE
            and counts["succeeded"] + counts["skipped"] < len(job.scenes),
            "created_at": job.created_at,
            "started_at": job.started_at,
            "finished_at": job.finished_at,
        }
        if detail:
            ids = [x.audio_id for x in job.scenes if x.audio_id]
            audio = {a.id: a for a in s.scalars(select(AudioScene).where(AudioScene.id.in_(ids)))}
            out["scenes"] = [
                {
                    "scene_id": x.scene_id,
                    "status": x.status,
                    "attempts": x.attempts,
                    "text": x.request["turns"][0]["text"][:160],
                    "error": x.error,
                    "audio_id": x.audio_id if x.audio_id in audio else None,
                    "output_path": self.library.to_dict(audio[x.audio_id])["output_path"]
                    if x.audio_id in audio
                    else None,
                    "duration_seconds": audio[x.audio_id].duration_seconds if x.audio_id in audio else None,
                }
                for x in job.scenes
            ]
        return out

    def get(self, job_id: str) -> dict[str, Any]:
        with self.db.session() as s:
            return self._dict(s, self._job(s, job_id))

    def list(self, project_id: str | None, status: str | None, limit: int, offset: int) -> dict[str, Any]:
        query = select(Job)
        if project_id:
            query = query.where(Job.project_id == project_id)
        if status:
            query = query.where(Job.status == status)
        with self.db.session() as s:
            total = s.scalar(select(func.count()).select_from(query.subquery()))
            rows = s.scalars(query.order_by(Job.created_at.desc()).limit(limit).offset(offset))
            return {"total": total, "items": [self._dict(s, j, detail=False) for j in rows]}

    # -- execution -----------------------------------------------------------------

    def _launch(self, job_id: str) -> None:
        thread = threading.Thread(target=self._run, args=(job_id,), name=job_id, daemon=True)
        with self._lock:
            self._threads[job_id] = thread
        thread.start()

    def _run(self, job_id: str) -> None:
        try:
            with self.db.session() as s:
                claimed = s.execute(
                    update(Job)
                    .where(Job.id == job_id, Job.status == "queued")
                    .values(status="running", started_at=now_iso(), heartbeat=time.time(), runs=Job.runs + 1)
                )
                if claimed.rowcount != 1:
                    return
                job = s.get(Job, job_id)
                run, overwrite = job.runs, job.overwrite
                queue = [scene.id for scene in job.scenes if scene.status == "pending"]
            settings = self.settings.values(self.config())
            lock = threading.Lock()
            fatal: list[StudioError] = []

            def worker() -> None:
                while True:
                    with lock:
                        if not queue:
                            return
                        scene_row = queue.pop(0)
                    try:
                        self._scene(job_id, run, scene_row, overwrite, settings, fatal)
                    except _Interrupted:
                        return

            workers = [
                threading.Thread(target=worker, name=f"{job_id}-{n}", daemon=True)
                for n in range(min(settings["concurrency"], len(queue)))
            ]
            for w in workers:
                w.start()
            for w in workers:
                w.join()
            self._finish(job_id, run)
        except Exception:
            log.exception("Job %s crashed", job_id)
            self._interrupt(Job.id == job_id)
        finally:
            with self._lock:
                self._threads.pop(job_id, None)

    def _finish(self, job_id: str, run: int) -> None:
        with self.db.session() as s:
            job = s.get(Job, job_id)
            if job is None or job.runs != run or job.status != "running":
                return
            states = [scene.status for scene in job.scenes]
            good = sum(x in DONE for x in states)
            if "pending" in states or "running" in states:
                job.status = "interrupted"
            elif good == len(states):
                job.status = "completed"
            elif "cancelled" in states:
                job.status = "cancelled"
            else:
                job.status = "partial" if good else "failed"
            job.finished_at = now_iso()
            log.info("Job %s %s (%d/%d scenes)", job_id, job.status, good, len(states))

    def _scene(
        self,
        job_id: str,
        run: int,
        scene_row: int,
        overwrite: bool,
        settings: dict[str, Any],
        fatal: list[StudioError],
    ) -> None:
        def wait(seconds: float) -> None:
            deadline = time.monotonic() + seconds
            while True:
                if self._stop.is_set():
                    raise _Interrupted
                with self.db.session() as s:
                    job = s.get(Job, job_id)
                    if job is None or job.runs != run or job.status != "running":
                        raise _Interrupted
                    if job.cancel_requested:
                        raise JobCancelled("The job was cancelled before this scene was generated.")
                left = deadline - time.monotonic()
                if left <= 0:
                    return
                self._stop.wait(min(left, 0.5))

        def change(**values: Any) -> None:
            with self.db.session() as s:
                s.execute(update(JobScene).where(JobScene.id == scene_row).values(**values))

        with self.db.session() as s:
            request = s.get(JobScene, scene_row).request
        try:
            wait(0)
            if fatal:  # e.g. rejected credentials: every remaining scene would fail the same way
                raise fatal[0]
            existing = self.library.find(request["project_id"], request["scene_id"])
            if existing is not None and not overwrite and self.library.is_intact(existing):
                if existing.fingerprint == request["fingerprint"]:
                    change(status="skipped", audio_id=existing.id)
                    return
                raise OutputExists(
                    "This scene already has audio, and its text, voice or settings have changed.",
                    hint="Generate it with overwrite to replace the old audio, or use a new scene id.",
                )
            change(status="running")
            rendered = self.renderer.render(
                request["turns"],
                request["model"],
                request["gap_ms"],
                timeout=float(settings["request_timeout_seconds"]),
                max_attempts=settings["max_attempts"],
                wait=wait,
                on_attempt=lambda: change(attempts=JobScene.attempts + 1),
            )
            audio = self.library.store(request, rendered, overwrite=overwrite, job_id=job_id)
            change(status="succeeded", audio_id=audio["id"], error=None)
            self.on_success(request["model"], rendered.strategy)
            if settings["auto_export_mp3"]:
                try:
                    self.library.export(audio["id"], 192)
                except StudioError as exc:
                    log.warning("Scene %s: MP3 export failed: %s", request["scene_id"], exc.message)
        except _Interrupted:
            change(status="pending")
            raise
        except JobCancelled as exc:
            change(status="cancelled", error=exc.to_dict())
        except StudioError as exc:
            if exc.code in ("authentication_failed", "missing_credentials"):
                fatal.append(exc)
            log.warning("Scene %s failed: %s: %s", request["scene_id"], exc.code, exc.message)
            change(status="failed", error=exc.to_dict())
        except Exception as exc:
            log.exception("Scene %s failed unexpectedly", request["scene_id"])
            error = StudioError(f"Unexpected error ({type(exc).__name__}). See the server log.")
            change(status="failed", error=error.to_dict())
