"""Path safety and on-disk layout.

<data_root>/voice_studio.db
<data_root>/previews/   <data_root>/voice_samples/   <data_root>/.runtime/

<base>/projects/<project>/project.json
<base>/projects/<project>/{audio,originals,metadata,scripts}/
<base>/sfx/   <base>/background/

base is data_root unless the user chose an output folder. The database always
stays in data_root: SQLite is not safe on Windows drives mounted in WSL, or in
folders that a cloud service synchronises.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import threading
import time
import unicodedata
from pathlib import Path
from typing import Any

from .errors import StudioError, UnsafePath

ID_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$"
_RESERVED = {
    "con",
    "prn",
    "aux",
    "nul",
    *(f"com{i}" for i in range(1, 10)),
    *(f"lpt{i}" for i in range(1, 10)),
}


def validate_id(value: str, what: str = "id") -> str:
    if not re.fullmatch(ID_PATTERN[1:-1], value) or value.lower() in _RESERVED:
        raise UnsafePath(
            f"Invalid {what} {value!r}.",
            hint="Use 1-64 letters, digits, '-' or '_', starting with a letter or digit.",
        )
    return value


def slugify(value: str, fallback: str) -> str:
    text = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode()
    text = re.sub(r"[^A-Za-z0-9]+", "-", text).strip("-").lower()[:64].strip("-")
    return text if text and text not in _RESERVED else fallback


def validate_filename(value: str, extensions: tuple[str, ...]) -> str:
    """Accept a bare filename only: no directories, control characters or odd names."""
    stem, dot, ext = value.rpartition(".")
    if (
        not dot
        or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 ._-]{0,99}", stem)
        or ".." in value
        or stem != stem.strip(" .")
        or f".{ext.lower()}" not in extensions
        or stem.split(".")[0].lower() in _RESERVED
    ):
        raise UnsafePath(
            f"Invalid file name {value!r}.",
            hint="Use a plain file name (letters, digits, space, '.', '-', '_') ending in "
            + ", ".join(extensions)
            + ".",
        )
    return value


def safe_join(root: Path, *parts: str) -> Path:
    """Join and resolve, refusing any result (including via symlinks) outside root."""
    base = root.resolve()
    target = base.joinpath(*parts).resolve()
    if target != base and not target.is_relative_to(base):
        raise UnsafePath("The path is outside the data directory.")
    return target


def temp_path(directory: Path, suffix: str) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=directory, prefix=".tmp-", suffix=suffix)
    os.close(fd)
    return Path(name)


def replace_file(source: Path, target: Path) -> None:
    """os.replace that waits out short locks by OneDrive, virus scanners or players on Windows drives."""
    for delay in (0.1, 0.3, 0.6, 1.0, 2.0):
        try:
            os.replace(source, target)
            return
        except PermissionError:
            time.sleep(delay)
    os.replace(source, target)


def write_atomic(path: Path, data: bytes) -> None:
    tmp = temp_path(path.parent, path.suffix)
    try:
        with tmp.open("wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        replace_file(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def write_json_atomic(path: Path, payload: Any) -> None:
    write_atomic(path, (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode())


SOUND_FOLDERS = {"sfx": "sfx", "music": "background"}


class Layout:
    def __init__(self, data_root: Path) -> None:
        self.root = data_root
        self.base = data_root
        # Held while files are published outside a job, and while the output folder moves.
        self.changing = threading.RLock()

    @property
    def projects_root(self) -> Path:
        return self.base / "projects"

    def sounds(self, kind: str) -> Path:
        return self.base / SOUND_FOLDERS[kind]

    def ensure(self) -> None:
        for name in ("previews", "voice_samples", ".runtime"):
            (self.root / name).mkdir(parents=True, exist_ok=True)

    def ensure_base(self) -> None:
        for name in ("projects", *SOUND_FOLDERS.values()):
            (self.base / name).mkdir(parents=True, exist_ok=True)

    def require_available(self) -> None:
        """Never recreate a chosen folder: a missing one usually means a drive that is not connected."""
        if self.base != self.root and not self.base.is_dir():
            raise StudioError(
                f"The output folder {self.base} is not available.",
                code="output_folder_missing",
                hint="Reconnect the drive or restore the folder, then try again.",
            )

    def project(self, project_id: str) -> Path:
        return safe_join(self.projects_root, validate_id(project_id, "project id"))

    def ensure_project(self, project_id: str) -> Path:
        self.require_available()
        path = self.project(project_id)
        for name in ("audio", "originals", "metadata", "scripts"):
            (path / name).mkdir(parents=True, exist_ok=True)
        return path

    # Paths of app files (such as voice samples) are stored relative to data_root.
    def relative(self, path: Path) -> str:
        return path.resolve().relative_to(self.root.resolve()).as_posix()

    def absolute(self, relative: str) -> Path:
        return safe_join(self.root, relative)
