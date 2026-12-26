"""Sound effects and background music: plain files in two folders.

The folders are the source of truth, so files copied in with a file manager
appear by themselves. The database only adds descriptions.
"""

from __future__ import annotations

import os
import re
import shutil
import unicodedata
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

import soundfile

from ..db import Database, SoundNote
from ..errors import InvalidAudio, NotFound, OutputExists, UnsafePath
from ..paths import Layout, replace_file, safe_join, temp_path
from .relocate import display_folder

Kind = Literal["sfx", "music"]
TYPES = {".wav": "audio/wav", ".mp3": "audio/mpeg", ".flac": "audio/flac", ".ogg": "audio/ogg"}
_FORBIDDEN = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def sound_filename(value: str) -> str:
    """A name that is valid on Windows too. Unlike generated audio, any language is allowed."""
    name = unicodedata.normalize("NFC", value).strip()
    stem, suffix = os.path.splitext(name)
    if suffix.lower() not in TYPES:
        raise UnsafePath(
            f"{name!r} is not a supported audio file.", hint=f"Supported types: {', '.join(TYPES)}."
        )
    if (
        _FORBIDDEN.search(name)
        or not stem.strip(" .")
        or stem != stem.strip()
        or stem.startswith(".")
        or len(name.encode()) > 200
        or re.fullmatch(r"(con|prn|aux|nul|com\d|lpt\d)(\..*)?", stem, re.IGNORECASE)
    ):
        raise UnsafePath(f"Invalid file name {name!r}.", hint='Avoid < > : " / \\ | ? * and leading dots.')
    return name


class SoundService:
    def __init__(self, db: Database, layout: Layout) -> None:
        self.db = db
        self.layout = layout
        self._probed: dict[tuple[str, int, int], dict[str, Any]] = {}

    def _folder(self, kind: Kind) -> Path:
        self.layout.require_available()
        folder = self.layout.sounds(kind)
        folder.mkdir(exist_ok=True)
        return folder

    def path(self, kind: Kind, name: str) -> Path:
        """An existing sound. `name` is relative to the folder and may include subfolders."""
        folder = self._folder(kind)
        path = safe_join(folder, *name.split("/"))
        hidden = any(part.startswith(".") for part in name.split("/"))
        if hidden or path.suffix.lower() not in TYPES or not path.is_file():
            raise NotFound(f"There is no file {name!r} in the {folder.name!r} folder.")
        return path

    def _probe(self, path: Path) -> dict[str, Any]:
        stat = path.stat()
        key = (str(path), stat.st_size, stat.st_mtime_ns)
        if key not in self._probed:
            try:
                info = soundfile.info(str(path))
                self._probed[key] = {
                    "duration_seconds": round(info.duration, 3),
                    "sample_rate": info.samplerate,
                    "channels": info.channels,
                    "readable": info.frames > 0,
                }
            except (soundfile.LibsndfileError, OSError):
                self._probed[key] = {
                    "duration_seconds": None,
                    "sample_rate": None,
                    "channels": None,
                    "readable": False,
                }
        return {
            **self._probed[key],
            "file_size_bytes": stat.st_size,
            "modified_at": datetime.fromtimestamp(stat.st_mtime, UTC).isoformat().replace("+00:00", "Z"),
        }

    def _dict(self, kind: Kind, path: Path, notes: dict[str, str]) -> dict[str, Any]:
        name = path.relative_to(self.layout.sounds(kind).resolve()).as_posix()
        return {
            "ref": f"{kind}:{name}",
            "kind": kind,
            "name": name,
            "description": notes.get(name, ""),
            "path": str(path),
            **self._probe(path),
        }

    def _notes(self, kind: Kind) -> dict[str, str]:
        with self.db.session() as s:
            rows = s.query(SoundNote).filter(SoundNote.kind == kind)
            return {row.name: row.description for row in rows}

    def list(self, kind: Kind, search: str | None = None) -> dict[str, Any]:
        folder = self._folder(kind).resolve()
        notes = self._notes(kind)
        words = (search or "").lower().split()
        items = []
        for parent, dirs, files in os.walk(folder):
            dirs[:] = [d for d in dirs if not d.startswith(".")]
            for file in files:
                path = Path(parent, file)
                if file.startswith(".") or path.suffix.lower() not in TYPES or path.is_symlink():
                    continue
                name = path.relative_to(folder).as_posix()
                if not all(w in f"{name} {notes.get(name, '')}".lower() for w in words):
                    continue
                try:
                    items.append(self._dict(kind, path, notes))
                except FileNotFoundError:
                    continue  # deleted while listing
        items.sort(key=lambda i: i["name"].lower())
        return {
            "kind": kind,
            "folder": str(folder),
            "display_folder": display_folder(folder),
            "total": len(items),
            "items": items,
        }

    def get(self, kind: Kind, name: str) -> dict[str, Any]:
        return self._dict(kind, self.path(kind, name), self._notes(kind))

    def _describe(self, kind: Kind, name: str, description: str | None) -> None:
        with self.db.session() as s:
            row = s.get(SoundNote, (kind, name))
            if description:
                s.merge(SoundNote(kind=kind, name=name, description=description))
            elif row is not None:
                s.delete(row)

    def add(
        self, kind: Kind, name: str, upload: Path, description: str, *, overwrite: bool
    ) -> dict[str, Any]:
        """Check an uploaded temporary file, then publish it. The upload is not modified."""
        name = sound_filename(name)
        try:
            with soundfile.SoundFile(str(upload)) as audio:
                playable = audio.frames > 0 and len(audio.read(1024)) > 0
        except soundfile.LibsndfileError:
            playable = False
        if not playable:
            raise InvalidAudio(
                f"{name!r} is not a readable audio file.",
                code="unsupported_audio",
                hint=f"Supported types: {', '.join(TYPES)}. Convert other formats first.",
            )
        with self.layout.changing:
            folder = self._folder(kind)
            target = safe_join(folder, name)
            taken = {p.name.lower() for p in folder.iterdir()}
            if target.is_dir() or (name.lower() in taken and not overwrite):
                raise OutputExists(f"{name!r} already exists.", hint="Use another name or allow overwriting.")
            tmp = temp_path(folder, target.suffix)
            try:
                shutil.copyfile(upload, tmp)
                os.chmod(tmp, 0o644)
                replace_file(tmp, target)
            finally:
                tmp.unlink(missing_ok=True)
        if description or not overwrite:
            self._describe(kind, name, description)
        return self.get(kind, name)

    def update(self, kind: Kind, name: str, new_name: str | None, description: str | None) -> dict[str, Any]:
        with self.layout.changing:
            path = self.path(kind, name)
            folder = self._folder(kind).resolve()
            name = path.relative_to(folder).as_posix()
            if description is None:
                description = self._notes(kind).get(name, "")
            if new_name is not None and new_name != path.name:
                target = path.with_name(sound_filename(new_name))
                if target.suffix.lower() != path.suffix.lower():
                    raise UnsafePath(f"Keep the file type {path.suffix}.")
                if target.exists() and not target.samefile(path):
                    raise OutputExists(f"{target.name!r} already exists.")
                replace_file(path, target)
                self._describe(kind, name, None)
                name = target.relative_to(folder).as_posix()
            self._describe(kind, name, description.strip())
        return self.get(kind, name)

    def delete(self, kind: Kind, name: str) -> dict[str, Any]:
        with self.layout.changing:
            path = self.path(kind, name)
            name = path.relative_to(self._folder(kind).resolve()).as_posix()
            path.unlink()
            self._describe(kind, name, None)
        return {"kind": kind, "name": name, "deleted": True}
