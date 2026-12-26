"""Path safety and on-disk layout.

<data_root>/voice_studio.db
<data_root>/projects/<project>/project.json
<data_root>/projects/<project>/{audio,originals,metadata,scripts}/
<data_root>/previews/   <data_root>/voice_samples/   <data_root>/.runtime/
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import unicodedata
from pathlib import Path
from typing import Any

from .errors import UnsafePath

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


def write_atomic(path: Path, data: bytes) -> None:
    tmp = temp_path(path.parent, path.suffix)
    try:
        with tmp.open("wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def write_json_atomic(path: Path, payload: Any) -> None:
    write_atomic(path, (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode())


class Layout:
    def __init__(self, data_root: Path) -> None:
        self.root = data_root

    def ensure(self) -> None:
        for name in ("projects", "previews", "voice_samples", ".runtime"):
            (self.root / name).mkdir(parents=True, exist_ok=True)

    def project(self, project_id: str) -> Path:
        return safe_join(self.root, "projects", validate_id(project_id, "project id"))

    def ensure_project(self, project_id: str) -> Path:
        path = self.project(project_id)
        for name in ("audio", "originals", "metadata", "scripts"):
            (path / name).mkdir(parents=True, exist_ok=True)
        return path

    def relative(self, path: Path) -> str:
        return path.resolve().relative_to(self.root.resolve()).as_posix()

    def absolute(self, relative: str) -> Path:
        return safe_join(self.root, relative)
