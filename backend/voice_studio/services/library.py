"""Finished audio: storing, searching, renaming, exporting, deleting."""

from __future__ import annotations

import hashlib
import os
import shutil
import uuid
from pathlib import Path
from typing import Any

from sqlalchemy import func, or_, select

from ..audio import AudioInfo, convert_wav, export_mp3, inspect_wav
from ..db import AudioScene, Database, now_iso
from ..errors import Conflict, NotFound, OutputExists, StudioError
from ..paths import (
    Layout,
    replace_file,
    safe_join,
    temp_path,
    validate_filename,
    write_atomic,
    write_json_atomic,
)
from .projects import ProjectService, active_scene_ids, write_project_manifest
from .rendering import Rendered


class LibraryService:
    def __init__(self, db: Database, layout: Layout) -> None:
        self.db = db
        self.layout = layout

    # -- paths -------------------------------------------------------------------

    def _audio(self, row: AudioScene) -> Path:
        return safe_join(self.layout.project(row.project_id), "audio", row.filename)

    def _sidecar(self, row: AudioScene) -> Path:
        return safe_join(self.layout.project(row.project_id), "metadata", f"{row.scene_id}.json")

    def _originals(self, row: AudioScene) -> Path:
        return safe_join(self.layout.project(row.project_id), "originals", row.scene_id)

    def _row(self, session, audio_id: str) -> AudioScene:
        row = session.get(AudioScene, audio_id)
        if row is None:
            raise NotFound(
                f"Audio {audio_id!r} does not exist.", hint="Run `voice status` or open the audio library."
            )
        return row

    # -- queries -----------------------------------------------------------------

    def to_dict(self, row: AudioScene) -> dict[str, Any]:
        path = self._audio(row)
        mp3 = path.with_suffix(".mp3")
        return {
            "id": row.id,
            "position": row.position,
            **row.meta,
            "filename": row.filename,
            "output_path": str(path),
            "metadata_path": str(self._sidecar(row)),
            "file_exists": path.is_file(),
            "mp3_path": str(mp3) if mp3.is_file() else None,
        }

    def search(
        self, *, project_id: str | None = None, search: str | None = None, language: str | None = None,
        voice_id: str | None = None, limit: int = 50, offset: int = 0, order: str = "recent",
    ) -> dict[str, Any]:  # fmt: skip
        query = select(AudioScene)
        if project_id:
            query = query.where(AudioScene.project_id == project_id)
        if language:
            query = query.where(AudioScene.language == language)
        if voice_id:
            query = query.where(AudioScene.voice_id == voice_id)
        if search:
            cols = (AudioScene.transcript, AudioScene.scene_id, AudioScene.filename, AudioScene.project_id)
            query = query.where(or_(*(c.icontains(search, autoescape=True) for c in cols)))
        ordering = (
            (AudioScene.position, AudioScene.created_at)
            if order == "scene"
            else (AudioScene.created_at.desc(),)
        )
        with self.db.session() as s:
            total = s.scalar(select(func.count()).select_from(query.subquery()))
            rows = s.scalars(query.order_by(*ordering).limit(limit).offset(offset)).all()
        return {"total": total, "items": [self.to_dict(r) for r in rows]}

    def get(self, audio_id: str) -> dict[str, Any]:
        with self.db.session() as s:
            return self.to_dict(self._row(s, audio_id))

    def find(self, project_id: str, scene_id: str) -> AudioScene | None:
        with self.db.session() as s:
            return s.scalar(
                select(AudioScene).where(AudioScene.project_id == project_id, AudioScene.scene_id == scene_id)
            )

    def lookup(self, ref: str) -> dict[str, Any]:
        """Find audio by id, by 'project/scene', or by the absolute path of its file."""
        with self.db.session() as s:
            row = s.get(AudioScene, ref)
            if row is None and os.path.isabs(ref):
                path = Path(ref).resolve()
                root = self.layout.projects_root.resolve()
                if path.is_relative_to(root):
                    parts = path.relative_to(root).parts
                    if len(parts) == 3 and parts[1] == "audio":
                        name = Path(parts[2]).with_suffix(".wav").name
                        row = s.scalar(
                            select(AudioScene).where(
                                AudioScene.project_id == parts[0], AudioScene.filename == name
                            )
                        )
            elif row is None and ref.count("/") == 1:
                project, scene = ref.split("/")
                row = s.scalar(
                    select(AudioScene).where(AudioScene.project_id == project, AudioScene.scene_id == scene)
                )
        if row is None:
            raise NotFound(
                f"No generated audio matches {ref!r}.", hint="Use an audio id, PROJECT/SCENE or a file path."
            )
        return self.to_dict(row)

    def is_intact(self, row: AudioScene) -> bool:
        try:
            info = inspect_wav(self._audio(row))
        except StudioError:
            return False
        return info.file_size_bytes == row.file_size_bytes

    def verify(self, audio_id: str) -> dict[str, Any]:
        """Decode the file again and compare it with what was recorded at generation."""
        with self.db.session() as s:
            row = self._row(s, audio_id)
        problems: list[str] = []
        actual: dict[str, Any] | None = None
        try:
            path = self._audio(row)
            actual = inspect_wav(path).to_dict()
            if hashlib.sha256(path.read_bytes()).hexdigest() != row.meta["sha256"]:
                problems.append("The file content has changed since it was generated.")
        except StudioError as exc:
            problems.append(exc.message)
        return {"id": audio_id, "valid": not problems, "problems": problems, "actual": actual}

    def file(self, audio_id: str, fmt: str) -> Path:
        with self.db.session() as s:
            path = self._audio(self._row(s, audio_id))
        path = path.with_suffix(f".{fmt}")
        if not path.is_file():
            hint = "Export it first." if fmt == "mp3" else "Regenerate the scene."
            raise NotFound(f"The {fmt.upper()} file does not exist.", hint=hint)
        return path

    # -- storing -----------------------------------------------------------------

    def store(
        self, request: dict[str, Any], rendered: Rendered, *, overwrite: bool, job_id: str
    ) -> dict[str, Any]:
        """Validate in a temporary file, then publish audio, metadata and database row together."""
        project_id, scene_id, filename = (
            request["project_id"],
            request["scene_id"],
            request["output_filename"],
        )
        root = self.layout.ensure_project(project_id)
        target = safe_join(root, "audio", filename)
        source = rendered.info
        rate = request["output_sample_rate"] or source.sample_rate
        channels = request["output_channels"] or source.channels
        originals = list(rendered.originals)
        operations = ["concatenated_turns"] if rendered.timings else []
        tmp = temp_path(target.parent, ".wav")
        try:
            tmp.write_bytes(rendered.wav)
            info = inspect_wav(tmp)
            if (rate, channels) != (info.sample_rate, info.channels):
                converted = temp_path(target.parent, ".wav")
                try:
                    info = convert_wav(tmp, converted, rate, channels)
                    replace_file(converted, tmp)
                finally:
                    converted.unlink(missing_ok=True)
                operations.append("converted_with_ffmpeg")
                originals = originals or [("provider.wav", rendered.wav)]
            os.chmod(tmp, 0o644)
            digest = hashlib.sha256(tmp.read_bytes()).hexdigest()

            with self.db.session() as s:
                project = ProjectService.row(s, project_id)
                row = s.scalar(
                    select(AudioScene).where(
                        AudioScene.project_id == project_id, AudioScene.scene_id == scene_id
                    )
                )
                if row is not None and not overwrite and self.is_intact(row):
                    raise OutputExists(f"Scene {scene_id!r} already has audio.")
                self._claim_filename(s, project_id, scene_id, filename)
                stale = self._audio(row) if row is not None else None
                meta = self._metadata(
                    request, rendered, info, source, operations, digest, target, originals, job_id
                )
                if row is None:
                    row = AudioScene(id=uuid.uuid4().hex, project_id=project_id, scene_id=scene_id)
                    s.add(row)
                row.position = request["position"]
                row.fingerprint = request["fingerprint"]
                row.filename = filename
                row.transcript = meta["transcript"]
                row.language = request["language"]
                row.voice_id = (meta["voice_profile"] or {}).get("id")
                row.model = request["model"]
                row.duration_seconds = info.duration_seconds
                row.file_size_bytes = info.file_size_bytes
                row.meta = meta
                row.created_at = meta["generated_at"]
                project.updated_at = now_iso()
                s.flush()

                folder = self._originals(row)
                shutil.rmtree(folder, ignore_errors=True)
                for name, data in originals:
                    write_atomic(folder / name, data)
                target.with_suffix(".mp3").unlink(missing_ok=True)
                replace_file(tmp, target)
                if stale is not None and stale != target:
                    stale.unlink(missing_ok=True)
                    stale.with_suffix(".mp3").unlink(missing_ok=True)
                write_json_atomic(self._sidecar(row), meta)
                write_project_manifest(s, self.layout, project_id)
                audio_id = row.id
        finally:
            tmp.unlink(missing_ok=True)
        return self.get(audio_id)

    @staticmethod
    def _claim_filename(session, project_id: str, scene_id: str, filename: str) -> None:
        owner = session.scalar(
            select(AudioScene.scene_id).where(
                AudioScene.project_id == project_id,
                func.lower(AudioScene.filename) == filename.lower(),
                AudioScene.scene_id != scene_id,
            )
        )
        if owner:
            raise OutputExists(f"The file name {filename!r} is already used by scene {owner!r}.")

    @staticmethod
    def _metadata(
        request: dict[str, Any], rendered: Rendered, info: AudioInfo, source: AudioInfo, operations: list[str],
        digest: str, target: Path, originals: list[tuple[str, bytes]], job_id: str,
    ) -> dict[str, Any]:  # fmt: skip
        turns = request["turns"]
        single = turns[0] if not request["dialogue"] else None
        if single:
            transcript = single["text"]
        else:
            transcript = "\n".join(f"{t['speaker']}: {t['text']}" for t in turns)
        return {
            "scene_id": request["scene_id"],
            "project_id": request["project_id"],
            "status": "succeeded",
            "transcript": transcript,
            "language": request["language"],
            "speaker": request["speaker"],
            "provider": turns[0]["provider"],
            "voice_profile": single["voice_profile"] if single else None,
            "provider_voice_id": single["provider_voice_id"] if single else None,
            "dialogue": None
            if single
            else [
                {
                    k: t[k]
                    for k in (
                        "speaker",
                        "text",
                        "voice_id",
                        "provider_voice_id",
                        "effective_style",
                        "voice_profile",
                    )
                }
                for t in turns
            ],
            "turn_timings": rendered.timings,
            "model": request["model"],
            "style": request["style"],
            "pace": request["pace"],
            "effective_style": single["effective_style"] if single else None,
            "output_path": str(target),
            "duration_seconds": info.duration_seconds,
            "sample_rate": info.sample_rate,
            "channels": info.channels,
            "encoding": info.encoding,
            "file_size_bytes": info.file_size_bytes,
            "sha256": digest,
            "generated_at": now_iso(),
            "job_id": job_id,
            "processing": {
                "strategy": rendered.strategy,
                "operations": operations,
                "source": source.format(),
                "destination": info.format(),
                "delivery": rendered.delivery,
                "originals": [f"originals/{request['scene_id']}/{name}" for name, _ in originals],
            },
            # One entry per provider call, exactly as reported. Null when nothing was reported.
            "provider_usage": rendered.usage or None,
        }

    # -- changes -----------------------------------------------------------------

    def _ensure_idle(self, session, row: AudioScene) -> None:
        if job := active_scene_ids(session, row.project_id).get(row.scene_id.lower()):
            raise Conflict(f"Scene {row.scene_id!r} is being generated by job {job}.")

    def rename(self, audio_id: str, filename: str) -> dict[str, Any]:
        validate_filename(filename, (".wav",))
        with self.db.session() as s:
            row = self._row(s, audio_id)
            self._ensure_idle(s, row)
            self._claim_filename(s, row.project_id, row.scene_id, filename)
            old = self._audio(row)
            if not old.is_file():
                raise NotFound("The audio file is missing, so it cannot be renamed.")
            row.filename = filename
            new = self._audio(row)
            row.meta = {**row.meta, "output_path": str(new)}
            s.flush()
            replace_file(old, new)
            if old.with_suffix(".mp3").is_file():
                replace_file(old.with_suffix(".mp3"), new.with_suffix(".mp3"))
            write_json_atomic(self._sidecar(row), row.meta)
            write_project_manifest(s, self.layout, row.project_id)
        return self.get(audio_id)

    def delete(self, audio_id: str) -> dict[str, Any]:
        with self.db.session() as s:
            row = self._row(s, audio_id)
            self._ensure_idle(s, row)
            audio, sidecar, originals, project_id = (
                self._audio(row),
                self._sidecar(row),
                self._originals(row),
                row.project_id,
            )
            s.delete(row)
            write_project_manifest(s, self.layout, project_id)
            for path in (audio, audio.with_suffix(".mp3"), sidecar):
                path.unlink(missing_ok=True)
            shutil.rmtree(originals, ignore_errors=True)
        return {"id": audio_id, "deleted": True}

    def export(self, audio_id: str, bitrate_kbps: int) -> dict[str, Any]:
        with self.db.session() as s:
            row = self._row(s, audio_id)
        source = self._audio(row)
        before = inspect_wav(source)
        target = source.with_suffix(".mp3")
        tmp = temp_path(target.parent, ".mp3")
        try:
            result = export_mp3(source, tmp, bitrate_kbps)
            os.chmod(tmp, 0o644)
            replace_file(tmp, target)
        finally:
            tmp.unlink(missing_ok=True)
        export = {
            "path": str(target),
            "bitrate_kbps": bitrate_kbps,
            "source": before.format(),
            "destination": result,
        }
        with self.db.session() as s:
            row = self._row(s, audio_id)
            row.meta = {**row.meta, "mp3_export": export}
            write_json_atomic(self._sidecar(row), row.meta)
        return {"id": audio_id, "output_path": str(target), **export}

    def usage(self) -> dict[str, Any]:
        """Totals of what the provider itself reported for the audio currently in the library."""
        with self.db.session() as s:
            seconds, count = s.execute(
                select(func.coalesce(func.sum(AudioScene.duration_seconds), 0.0), func.count())
            ).one()
            metas = s.scalars(select(AudioScene.meta)).all()
        totals: dict[str, int] = {}
        reported = 0
        for meta in metas:
            calls = meta.get("provider_usage") or []
            reported += bool(calls)
            for call in calls:
                # The two Google APIs name these counters differently.
                for label, names in (
                    ("input_tokens", ("total_input_tokens", "prompt_token_count")),
                    ("output_tokens", ("total_output_tokens", "candidates_token_count")),
                    ("total_tokens", ("total_tokens", "total_token_count")),
                ):
                    value = next((call[n] for n in names if isinstance(call.get(n), int)), None)
                    if value is not None:
                        totals[label] = totals.get(label, 0) + value
        return {
            "audio_seconds": round(seconds, 3),
            "scenes": count,
            "scenes_with_reported_usage": reported,
            "tokens": totals or None,
        }
