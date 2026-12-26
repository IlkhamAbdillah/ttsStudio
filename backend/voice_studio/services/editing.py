"""Cut, fade and change the volume of existing audio, and save the result in a project.

The source is never modified. The result is a normal entry of the project's
audio, with an `edit` block in its metadata that says how it was made.
"""

from __future__ import annotations

import hashlib
import re
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import soundfile
from sqlalchemy import func, select

from ..audio import inspect_wav
from ..db import AudioScene, Database, now_iso
from ..errors import Conflict, InvalidAudio, NotFound, OutputExists, StudioError, ValidationFailed
from ..paths import Layout, safe_join, temp_path, validate_filename, write_atomic, write_json_atomic
from ..schemas import EditRequest
from .library import LibraryService
from .projects import ProjectService, active_scene_ids, write_project_manifest
from .rendering import fingerprint
from .sounds import SoundService

BLOCK = 65536
MAX_SECONDS = 3 * 3600


@dataclass(frozen=True)
class Source:
    ref: str
    path: Path
    meta: dict[str, Any]


def render_edit(
    source: Path, target: Path, *, start: float, end: float | None, fade_in: float, fade_out: float, gain: float
) -> dict[str, Any]:  # fmt: skip
    """Write the selected part as 16-bit WAV at the source's own sample rate and channel count."""
    try:
        with soundfile.SoundFile(str(source)) as audio:
            rate, total = audio.samplerate, audio.frames
            first = round(start * rate)
            # Durations are shown rounded, so an end just past the last frame means "to the end".
            last = total if end is None else round(end * rate)
            if last > total + rate * 0.05 or first >= min(last, total):
                raise ValidationFailed(
                    f"The selection {start:g}-{(last / rate):g} s is not inside the audio, which is {total / rate:.3f} s long."
                )
            last = min(last, total)
            length = last - first
            if length > MAX_SECONDS * rate:
                raise ValidationFailed("An edit can be at most 3 hours long.")
            rise, fall = round(fade_in * rate), round(fade_out * rate)
            if rise + fall > length + 1:
                raise ValidationFailed(
                    f"The fades ({fade_in + fade_out:g} s) are longer than the selection ({length / rate:.3f} s)."
                )
            audio.seek(first)
            clipped = done = 0
            with soundfile.SoundFile(
                str(target), "w", rate, audio.channels, subtype="PCM_16", format="WAV"
            ) as out:
                while done < length:
                    block = audio.read(min(BLOCK, length - done), dtype="float64", always_2d=True)
                    if not len(block):
                        break
                    at = np.arange(done, done + len(block))
                    envelope = np.full(len(block), gain)
                    if rise:
                        envelope *= np.minimum(1.0, at / rise)
                    if fall:
                        envelope *= np.clip((length - 1 - at) / fall, 0.0, 1.0)
                    block *= envelope[:, None]
                    # Rounding here rather than in libsndfile keeps an unedited 16-bit cut bit-exact.
                    samples = np.rint(block * 32768.0)
                    # Exactly full scale (32768) is one step from fitting, which is not audible.
                    clipped += int(np.count_nonzero(np.abs(samples) > 32768))
                    out.write(np.clip(samples, -32768, 32767).astype(np.int16))
                    done += len(block)
    except soundfile.LibsndfileError as exc:
        raise InvalidAudio(f"The audio could not be read: {exc}") from exc
    return {
        "start_seconds": round(first / rate, 6),
        "end_seconds": round((first + done) / rate, 6),
        "source_duration_seconds": round(total / rate, 6),
        "fade_in_seconds": fade_in,
        "fade_out_seconds": fade_out,
        "clipped_samples": clipped,
    }


class EditService:
    def __init__(self, db: Database, layout: Layout, library: LibraryService, sounds: SoundService) -> None:
        self.db, self.layout, self.library, self.sounds = db, layout, library, sounds

    def _source(self, ref: str) -> Source:
        kind, colon, name = ref.partition(":")
        if colon and kind in ("sfx", "music"):
            return Source(ref, self.sounds.path(kind, name), {})
        try:
            audio = self.library.lookup(ref)
        except NotFound:
            raise NotFound(
                f"No audio matches {ref!r}.",
                hint="Use an audio id, PROJECT/SCENE, sfx:FILE or music:FILE.",
            ) from None
        if not audio["file_exists"]:
            raise NotFound(f"The file of {ref!r} is missing.", hint="Generate the scene again.")
        return Source(f"{audio['project_id']}/{audio['scene_id']}", Path(audio["output_path"]), audio)

    def create(self, data: EditRequest) -> dict[str, Any]:
        filename = validate_filename(data.filename, (".wav",))
        with self.db.session() as s:
            self._target_row(s, data.project_id, filename, data.overwrite)  # fail before the work
        source = self._source(data.source)
        tmp = temp_path(self.layout.root / ".runtime", ".wav")
        try:
            details = render_edit(
                source.path,
                tmp,
                start=data.start_seconds,
                end=data.end_seconds,
                fade_in=data.fade_in_seconds,
                fade_out=data.fade_out_seconds,
                gain=data.volume_percent / 100,
            )
            info = inspect_wav(tmp)
            payload = tmp.read_bytes()
        finally:
            tmp.unlink(missing_ok=True)
        with self.layout.changing:
            return self._publish(data, filename, source, details, info, payload)

    @staticmethod
    def _target_row(session, project_id: str, filename: str, overwrite: bool) -> AudioScene | None:
        """The earlier edit this one replaces, if any. Generated audio is never replaced by an edit."""
        if ProjectService.row(session, project_id).archived:
            raise Conflict("The project is archived.", hint="Unarchive it first.")
        row = session.scalar(
            select(AudioScene).where(
                AudioScene.project_id == project_id, func.lower(AudioScene.filename) == filename.lower()
            )
        )
        if row is None:
            return None
        if not row.meta.get("edit"):
            raise Conflict(
                f"{filename!r} is generated audio, which an edit cannot replace.",
                hint="Use another file name.",
            )
        if not overwrite:
            raise OutputExists(f"{filename!r} already exists.", hint="Use another name or allow overwriting.")
        return row

    def _publish(self, data: EditRequest, filename: str, source: Source, details, info, payload) -> dict[str, Any]:  # fmt: skip
        root = self.layout.ensure_project(data.project_id)
        with self.db.session() as s:
            row = self._target_row(s, data.project_id, filename, data.overwrite)
            used = active_scene_ids(s, data.project_id).keys() | {
                scene.lower()
                for scene in s.scalars(
                    select(AudioScene.scene_id).where(AudioScene.project_id == data.project_id)
                )
            }
            replacing = row is not None
            if row is None:
                stem = re.sub(r"[^A-Za-z0-9]+", "_", Path(filename).stem).strip("_").lower()[:48] or "audio"
                scene_id, n = f"edit_{stem}", 2
                while scene_id.lower() in used:
                    scene_id, n = f"edit_{stem}_{n}", n + 1
                last = s.scalar(
                    select(func.max(AudioScene.position)).where(AudioScene.project_id == data.project_id)
                )
                row = AudioScene(id=uuid.uuid4().hex, project_id=data.project_id, scene_id=scene_id)
                row.position = 0 if last is None else last + 1
                s.add(row)
            target = safe_join(root, "audio", filename)
            if target.exists() and not replacing:
                raise OutputExists(f"A file named {filename!r} is already in the project folder.")
            old = safe_join(root, "audio", row.filename) if replacing else target
            inherited = {
                k: source.meta.get(k)
                for k in ("language", "speaker", "voice_profile", "provider_voice_id", "dialogue", "model")
            }
            transcript = source.meta.get("transcript") or ""
            trimmed = details["start_seconds"] > 0 or (
                details["end_seconds"] < details["source_duration_seconds"]
            )
            edit = {
                "source": source.ref,
                "source_path": str(source.path),
                **details,
                "volume_percent": data.volume_percent,
                "transcript_may_be_incomplete": bool(transcript) and trimmed,
            }
            meta = {
                "scene_id": row.scene_id,
                "project_id": data.project_id,
                "status": "succeeded",
                "transcript": transcript,
                **inherited,
                "effective_style": None,
                "output_path": str(target),
                "duration_seconds": info.duration_seconds,
                "sample_rate": info.sample_rate,
                "channels": info.channels,
                "encoding": info.encoding,
                "file_size_bytes": info.file_size_bytes,
                "sha256": hashlib.sha256(payload).hexdigest(),
                "generated_at": now_iso(),
                "job_id": None,
                "provider_usage": None,  # editing is local; the source already carries its usage
                "edit": edit,
            }
            row.fingerprint = fingerprint(["edit", meta["sha256"]])
            row.filename = filename
            row.transcript = transcript
            row.language = inherited["language"] or ""
            row.voice_id = (inherited["voice_profile"] or {}).get("id")
            row.model = inherited["model"] or ""
            row.duration_seconds = info.duration_seconds
            row.file_size_bytes = info.file_size_bytes
            row.meta = meta
            row.created_at = meta["generated_at"]
            ProjectService.row(s, data.project_id).updated_at = now_iso()
            s.flush()
            try:
                if replacing:
                    old.with_suffix(".mp3").unlink(missing_ok=True)
                write_atomic(target, payload)
                target.chmod(0o644)
                if old != target and not old.samefile(target):
                    old.unlink(missing_ok=True)
                write_json_atomic(root / "metadata" / f"{row.scene_id}.json", meta)
                write_project_manifest(s, self.layout, data.project_id)
            except OSError as exc:
                raise StudioError(
                    f"The edit could not be saved: {exc.strerror or exc}.",
                    code="save_failed",
                    hint="Check free space, and close programs that have the file open.",
                ) from exc
            audio_id = row.id
        return self.library.get(audio_id)
