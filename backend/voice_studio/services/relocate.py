"""Change the output folder, taking the existing project folders along.

Files are copied and checked first, the switch is one database transaction, and
the old copies are deleted last. A failure at any point before the switch leaves
everything as it was.
"""

from __future__ import annotations

import filecmp
import logging
import os
import re
import shutil
import subprocess
import threading
from pathlib import Path
from typing import Any

from sqlalchemy import select

from ..db import AudioScene, Database, Job, Project, Setting
from ..errors import Conflict, StudioError, ValidationFailed
from ..paths import Layout, temp_path, write_json_atomic
from .projects import ACTIVE, write_project_manifest

log = logging.getLogger(__name__)
SETTING = "output_folder"
_moving = threading.Lock()
Stamp = tuple[int, int]


def _wslpath(flag: str, path: str) -> str | None:
    tool = shutil.which("wslpath") if os.name != "nt" else None
    if tool is None:
        return None
    done = subprocess.run([tool, flag, path], capture_output=True, text=True, timeout=10, check=False)
    return done.stdout.strip() or None if done.returncode == 0 else None


def parse_folder(value: str) -> Path:
    """Accept a native absolute path, '~', or, under WSL, a Windows path such as C:\\Audio."""
    text = value.strip().strip('"')
    if any(ord(c) < 32 for c in text):
        raise ValidationFailed("The output folder contains invalid characters.")
    if os.name != "nt" and (drive := re.match(r"([A-Za-z]:)[\\/]", text)):
        root = _wslpath("-u", f"{drive[1]}\\")
        if root is None or not Path(root).is_dir():
            raise ValidationFailed(
                f"Drive {drive[1]} is not available here.",
                hint="Windows paths work under WSL, for drives that are mounted.",
            )
        return Path(root, *(p for p in re.split(r"[\\/]+", text[3:]) if p)).resolve()
    path = Path(text).expanduser()
    if not path.is_absolute():
        raise ValidationFailed(
            "The output folder must be a full path, for example C:\\Audio or /home/me/audio."
        )
    return path.resolve()


def display_folder(path: Path) -> str:
    """The path as Windows shows it, for folders on a Windows drive under WSL."""
    if os.name != "nt" and re.match(r"/mnt/[a-z](/|$)", str(path)):
        probe = path
        while not probe.exists():
            probe = probe.parent
        if shown := _wslpath("-w", str(probe)):
            return "\\".join([shown.rstrip("\\"), *path.relative_to(probe).parts])
    return str(path)


def _check_target(new: Path, old: Path, layout: Layout, project_ids: list[str]) -> None:
    for project_id in project_ids:
        if new.is_relative_to(old / project_id):
            raise ValidationFailed("The output folder cannot be inside one of your projects.")
        target = new / project_id
        if target.is_symlink() or (target.exists() and (not target.is_dir() or any(target.iterdir()))):
            raise Conflict(
                f"{target} already exists, so project {project_id!r} cannot be moved there.",
                hint="Nothing was changed. Rename or remove that folder, or choose another one.",
            )
    if any(new.is_relative_to(layout.root / name) for name in (".runtime", "previews", "voice_samples")):
        raise ValidationFailed("That folder is used by the app itself. Choose another one.")


def _sync(source: Path, target: Path, seen: dict[str, Stamp]) -> None:
    """Make target equal to source, copying only files that changed since the last call."""
    current: dict[str, Stamp] = {}
    target.mkdir(parents=True, exist_ok=True)
    for path in sorted(source.rglob("*")) if source.is_dir() else []:
        relative = path.relative_to(source).as_posix()
        if path.is_dir():
            (target / relative).mkdir(parents=True, exist_ok=True)
            continue
        stat = path.stat()
        current[relative] = (stat.st_size, stat.st_mtime_ns)
        if seen.get(relative) != current[relative]:
            (target / relative).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, target / relative)
            if not filecmp.cmp(path, target / relative, shallow=False):
                raise OSError(f"{path} was not copied correctly")
    for gone in seen.keys() - current.keys():
        (target / gone).unlink(missing_ok=True)
    seen.clear()
    seen.update(current)


def _plan(session) -> list[str]:
    if session.scalar(select(Job.id).where(Job.status.in_(ACTIVE)).limit(1)):
        raise Conflict(
            "Audio is being generated.", hint="Wait for the job to finish or cancel it, then try again."
        )
    return list(session.scalars(select(Project.id)))


def move_output_folder(db: Database, layout: Layout, value: str | None) -> dict[str, Any]:
    default = layout.default_projects_root.resolve()
    new = parse_folder(value) if value and value.strip() else default
    if not _moving.acquire(blocking=False):
        raise Conflict("The output folder is already being changed.")
    created: list[Path] = []
    try:
        old = layout.projects_root.resolve()
        if new == old:
            return {"projects": 0, "files": 0, "left_behind": []}
        with db.session() as s:
            ids = _plan(s)
        if ids:
            layout.require_projects_root()
        _check_target(new, old, layout, ids)
        new.mkdir(parents=True, exist_ok=True)
        temp_path(new, ".check").unlink()  # fails here if the folder is not writable

        copied: dict[str, dict[str, Stamp]] = {}

        def copy(project_id: str) -> None:
            if project_id not in copied:
                created.append(new / project_id)
            _sync(old / project_id, new / project_id, copied.setdefault(project_id, {}))

        for project_id in ids:
            copy(project_id)
        # The write lock is held from here, so nothing can change between the
        # final pass and the switch. The final pass only copies late changes.
        try:
            with db.session() as s:
                ids = _plan(s)
                _check_target(new, old, layout, [i for i in ids if i not in copied])
                for project_id in ids:
                    copy(project_id)
                layout.projects_root = new
                for row in s.scalars(select(AudioScene)):
                    folder = new / row.project_id / "audio"
                    meta = {**row.meta, "output_path": str(folder / row.filename)}
                    if meta.get("mp3_export"):
                        mp3 = (folder / row.filename).with_suffix(".mp3")
                        meta["mp3_export"] = {**meta["mp3_export"], "path": str(mp3)}
                    row.meta = meta
                    write_json_atomic(new / row.project_id / "metadata" / f"{row.scene_id}.json", meta)
                for project_id in ids:
                    write_project_manifest(s, layout, project_id)
                s.merge(Setting(key=SETTING, value=None if new == default else str(new)))
        except BaseException:
            layout.projects_root = old
            raise
        created.clear()  # the copies are now the real files
        left = []
        for project_id in copied:
            shutil.rmtree(old / project_id, ignore_errors=True)
            if (old / project_id).exists():
                left.append(str(old / project_id))
        if left:
            log.warning("Moved, but these old copies could not be deleted: %s", ", ".join(left))
        return {"projects": len(ids), "files": sum(map(len, copied.values())), "left_behind": left}
    except OSError as exc:
        raise StudioError(
            f"The output folder could not be changed: {exc.strerror or exc}.",
            code="output_folder_failed",
            hint="Your files are still in the old folder. Check free space and permissions of the new one.",
        ) from exc
    finally:
        for folder in created:
            shutil.rmtree(folder, ignore_errors=True)
        _moving.release()
