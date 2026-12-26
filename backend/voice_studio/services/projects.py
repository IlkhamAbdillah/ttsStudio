"""Projects, their scripts, and the on-disk project manifest."""

from __future__ import annotations

import json
import re
import shutil
from typing import Any

from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..db import AudioScene, Database, Job, JobScene, Project, now_iso
from ..errors import Conflict, NotFound, ValidationFailed
from ..paths import (
    Layout,
    safe_join,
    slugify,
    validate_filename,
    validate_id,
    write_atomic,
    write_json_atomic,
)
from ..schemas import MAX_SCENES, MAX_TEXT, BatchManifest, ProjectCreate, ProjectUpdate, ScriptImport

ACTIVE = ("queued", "running")
SCRIPT_TYPES = (".txt", ".md", ".json")


def active_scene_ids(session: Session, project_id: str) -> dict[str, str]:
    """Map scene id -> job id for everything currently being generated in a project."""
    rows = session.execute(
        select(JobScene.scene_id, Job.id)
        .join(Job)
        .where(Job.project_id == project_id, Job.status.in_(ACTIVE))
    )
    return {scene.lower(): job for scene, job in rows}


def write_project_manifest(session: Session, layout: Layout, project_id: str) -> None:
    """Rebuild project.json. Call inside the transaction that changed the project."""
    project = session.get(Project, project_id)
    session.flush()
    rows = session.scalars(
        select(AudioScene)
        .where(AudioScene.project_id == project_id)
        .order_by(AudioScene.position, AudioScene.created_at)
    ).all()
    scenes = [
        {
            "order": n,
            "scene_id": r.scene_id,
            "audio": f"audio/{r.filename}",
            "metadata": f"metadata/{r.scene_id}.json",
            "duration_seconds": r.duration_seconds,
            "language": r.language or None,
            "voice_id": r.voice_id,
            "transcript": r.transcript,
            **({"edited_from": r.meta["edit"]["source"]} if r.meta.get("edit") else {}),
        }
        for n, r in enumerate(rows, 1)
    ]
    write_json_atomic(
        layout.ensure_project(project_id) / "project.json",
        {
            "project_id": project.id,
            "name": project.name,
            "description": project.description,
            "default_language": project.default_language,
            "archived": project.archived,
            "updated_at": now_iso(),
            "total_duration_seconds": round(sum(r.duration_seconds for r in rows), 3),
            "scenes": scenes,
        },
    )


class ProjectService:
    def __init__(self, db: Database, layout: Layout) -> None:
        self.db = db
        self.layout = layout

    @staticmethod
    def row(session: Session, project_id: str) -> Project:
        project = session.get(Project, validate_id(project_id, "project id"))
        if project is None:
            raise NotFound(
                f"Project {project_id!r} does not exist.",
                hint=f"Create it: voice project create --id {project_id}",
            )
        return project

    def _stats(self, session: Session) -> dict[str, tuple[int, float]]:
        rows = session.execute(
            select(AudioScene.project_id, func.count(), func.sum(AudioScene.duration_seconds)).group_by(
                AudioScene.project_id
            )
        )
        return {pid: (count, seconds) for pid, count, seconds in rows}

    def _dict(self, project: Project, stats: dict[str, tuple[int, float]]) -> dict[str, Any]:
        count, seconds = stats.get(project.id, (0, 0.0))
        return {
            **{c.name: getattr(project, c.name) for c in Project.__table__.columns},
            "scene_count": count,
            "total_duration_seconds": round(seconds, 3),
            "path": str(self.layout.project(project.id)),
        }

    def list(self, include_archived: bool = False) -> list[dict[str, Any]]:
        with self.db.session() as s:
            query = select(Project).order_by(Project.updated_at.desc())
            if not include_archived:
                query = query.where(Project.archived.is_(False))
            stats = self._stats(s)
            return [self._dict(p, stats) for p in s.scalars(query)]

    def get(self, project_id: str) -> dict[str, Any]:
        with self.db.session() as s:
            return self._dict(self.row(s, project_id), self._stats(s))

    def _occupied(self, project_id: str) -> bool:
        """A folder that is not ours must never become a project: deleting the project would delete it."""
        path = self.layout.projects_root / project_id
        return path.is_symlink() or (path.exists() and (not path.is_dir() or any(path.iterdir())))

    def create(self, data: ProjectCreate, *, exist_ok: bool = False) -> dict[str, Any]:
        with self.db.session() as s:
            project_id = data.id
            if project_id:
                validate_id(project_id, "project id")
                existing = s.scalar(select(Project).where(func.lower(Project.id) == project_id.lower()))
                if existing and exist_ok and existing.id == project_id:
                    return self._dict(existing, self._stats(s))
                if existing:
                    raise Conflict(f"Project {existing.id!r} already exists.")
                if self._occupied(project_id):
                    raise Conflict(
                        f"The output folder already has something named {project_id!r}.",
                        hint="Choose another project id, or rename that folder.",
                    )
            else:
                base = slugify(data.name, "project")[:58]
                project_id, n = base, 2
                while s.scalar(
                    select(Project.id).where(func.lower(Project.id) == project_id)
                ) or self._occupied(project_id):
                    project_id, n = f"{base}-{n}", n + 1
            project = Project(
                id=project_id,
                name=data.name,
                description=data.description,
                default_language=data.default_language,
            )
            s.add(project)
            s.flush()
            write_project_manifest(s, self.layout, project_id)
            return self._dict(project, {})

    def update(self, project_id: str, data: ProjectUpdate) -> dict[str, Any]:
        with self.db.session() as s:
            project = self.row(s, project_id)
            for key, value in data.model_dump(exclude_unset=True).items():
                if value is not None:
                    setattr(project, key, value)
            project.updated_at = now_iso()
            write_project_manifest(s, self.layout, project_id)
            return self._dict(project, self._stats(s))

    def delete(self, project_id: str, confirm: str | None) -> dict[str, Any]:
        with self.db.session() as s:
            project = self.row(s, project_id)
            if confirm != project_id:
                raise ValidationFailed(
                    "Deleting a project removes all of its audio and scripts permanently.",
                    code="confirmation_required",
                    hint=f"Repeat the request with confirm={project_id}.",
                )
            if active_scene_ids(s, project_id):
                raise Conflict("The project has a running job.", hint="Cancel the job first.")
            s.delete(project)
            s.flush()
            path = self.layout.project(project_id)
            if path.exists():
                # Rename first, so a half-finished delete never looks like a live project.
                doomed = path.with_name(f".deleted-{project_id}-{now_iso().replace(':', '')}")
                path.rename(doomed)
                shutil.rmtree(doomed, ignore_errors=True)
        return {"id": project_id, "deleted": True}

    def manifest(self, project_id: str) -> dict[str, Any]:
        with self.db.session() as s:
            self.row(s, project_id)
        return json.loads((self.layout.project(project_id) / "project.json").read_text("utf-8"))

    # -- scripts -----------------------------------------------------------------

    def _script(self, project_id: str, filename: str):
        return safe_join(
            self.layout.project(project_id), "scripts", validate_filename(filename, SCRIPT_TYPES)
        )

    def import_script(self, project_id: str, data: ScriptImport) -> dict[str, Any]:
        with self.db.session() as s:
            self.row(s, project_id)
        path = self._script(project_id, data.filename)
        if path.exists() and not data.overwrite:
            raise Conflict(
                f"Script {data.filename!r} already exists.", hint="Rename it or allow overwriting."
            )
        if path.suffix.lower() == ".json":
            parse_manifest_json(data.content)  # reject broken manifests at import time
        write_atomic(path, data.content.encode())
        return {"filename": path.name, "size_bytes": path.stat().st_size, "path": str(path)}

    def scripts(self, project_id: str) -> list[dict[str, Any]]:
        with self.db.session() as s:
            self.row(s, project_id)
        folder = self.layout.ensure_project(project_id) / "scripts"
        return [
            {"filename": p.name, "size_bytes": p.stat().st_size, "path": str(p)}
            for p in sorted(folder.iterdir())
            if p.is_file() and not p.is_symlink() and p.suffix.lower() in SCRIPT_TYPES
        ]

    def script_manifest(
        self, project_id: str, filename: str, language: str | None, voice_id: str | None
    ) -> dict[str, Any]:
        """A batch manifest from a stored script. Text files become one scene per paragraph."""
        project = self.get(project_id)
        path = self._script(project_id, filename)
        if not path.is_file():
            raise NotFound(f"Script {filename!r} does not exist in this project.")
        text = path.read_text("utf-8")
        if path.suffix.lower() == ".json":
            manifest = parse_manifest_json(text)
            manifest.project_id = project_id
            return manifest.model_dump(exclude_none=True)
        paragraphs = [
            re.sub(r"\s*\n\s*", " ", p).strip() for p in re.split(r"\n\s*\n", text.replace("\r\n", "\n"))
        ]
        if path.suffix.lower() == ".md":
            # Headings structure the document; they are not narration.
            paragraphs = [p for p in paragraphs if not re.match(r"#{1,6}\s|---+$|```", p)]
        paragraphs = [p for p in paragraphs if p]
        if not paragraphs:
            raise ValidationFailed("The script has no text.")
        if len(paragraphs) > MAX_SCENES or any(len(p) > MAX_TEXT for p in paragraphs):
            raise ValidationFailed(
                f"A script may have {MAX_SCENES} paragraphs of up to {MAX_TEXT} characters each."
            )
        stem = re.sub(r"[^A-Za-z0-9]+", "_", path.stem).strip("_").lower()[:40] or "scene"
        return {
            "project_id": project_id,
            "default_language": language or project["default_language"],
            **({"default_voice_id": voice_id} if voice_id else {}),
            "scenes": [{"id": f"{stem}_{n:03d}", "text": p} for n, p in enumerate(paragraphs, 1)],
        }

    def delete_script(self, project_id: str, filename: str) -> dict[str, Any]:
        with self.db.session() as s:
            self.row(s, project_id)
        path = self._script(project_id, filename)
        if not path.is_file():
            raise NotFound(f"Script {filename!r} does not exist in this project.")
        path.unlink()
        return {"filename": filename, "deleted": True}


def parse_manifest_json(text: str) -> BatchManifest:
    try:
        return BatchManifest.model_validate_json(text)
    except ValidationError as exc:
        raise ValidationFailed(
            "The batch manifest is not valid.", details={"errors": describe_errors(exc.errors())}
        ) from exc


def describe_errors(errors: Any) -> list[dict[str, str]]:
    """Validation problems without echoing input values, which may hold secrets."""
    return [
        {
            "field": ".".join(str(p) for p in e["loc"] if p != "body"),
            "problem": e["msg"].removeprefix("Value error, "),
        }
        for e in errors
    ]
