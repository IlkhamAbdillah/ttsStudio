"""Change the output folder, taking projects, sound effects and music along.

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
from pathlib import Path
from typing import Any

from sqlalchemy import select

from ..db import AudioScene, Database, Job, Project, Setting
from ..errors import Conflict, StudioError, ValidationFailed
from ..paths import SOUND_FOLDERS, Layout, replace_file, temp_path, write_json_atomic
from .projects import ACTIVE, write_project_manifest

log = logging.getLogger(__name__)
SETTING = "output_root"
# Until the sfx and background folders existed, projects were stored directly in this folder.
OLD_SETTING = "output_folder"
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


def _occupied(path: Path) -> bool:
    return path.is_symlink() or (path.exists() and (not path.is_dir() or any(path.iterdir())))


def _rewrite_paths(session, layout: Layout, project_ids: list[str]) -> None:
    """Update the absolute paths in the database, sidecars and manifests after a move."""
    for row in session.scalars(select(AudioScene)):
        audio = layout.projects_root / row.project_id / "audio" / row.filename
        meta = {**row.meta, "output_path": str(audio)}
        if meta.get("mp3_export"):
            meta["mp3_export"] = {**meta["mp3_export"], "path": str(audio.with_suffix(".mp3"))}
        row.meta = meta
        sidecar = layout.projects_root / row.project_id / "metadata" / f"{row.scene_id}.json"
        write_json_atomic(sidecar, meta)
    for project_id in project_ids:
        write_project_manifest(session, layout, project_id)


def open_output_folder(db: Database, layout: Layout) -> None:
    """Use the stored folder at startup, upgrading the older arrangement if needed."""
    with db.session() as s:
        current, old = s.get(Setting, SETTING), s.get(Setting, OLD_SETTING)
        current, old = current and current.value, old and old.value
    if current:
        layout.base = Path(current)
    elif old:
        layout.base = Path(old)
        layout.require_available()
        _adopt_old_folder(db, layout)
    if layout.base.is_dir() or layout.base == layout.root:
        layout.ensure_base()


def _adopt_old_folder(db: Database, layout: Layout) -> None:
    """Move <folder>/<project> to <folder>/projects/<project>. Renames only, undone on failure."""
    moved: list[tuple[Path, Path]] = []
    try:
        with db.session() as s:
            ids = _plan(s)
            layout.projects_root.mkdir(exist_ok=True)
            for project_id in ids:
                source, target = layout.base / project_id, layout.projects_root / project_id
                if not source.is_dir():
                    continue
                if _occupied(target):
                    raise Conflict(
                        f"{target} already exists, so project {project_id!r} cannot be moved there.",
                        hint="Rename or remove that folder, then start again. Nothing was changed.",
                    )
                if target.exists():
                    target.rmdir()
                replace_file(source, target)
                moved.append((source, target))
            _rewrite_paths(s, layout, ids)
            s.merge(Setting(key=SETTING, value=str(layout.base)))
            if old := s.get(Setting, OLD_SETTING):
                s.delete(old)
    except BaseException as exc:
        for source, target in reversed(moved):
            replace_file(target, source)
        if isinstance(exc, OSError):
            raise StudioError(
                f"Projects could not be moved into {layout.projects_root}: {exc.strerror or exc}.",
                code="output_folder_failed",
                hint="Close programs that have these files open, then start again.",
            ) from exc
        raise
    log.info("Moved %d projects into %s", len(moved), layout.projects_root)


def _check_target(new: Path, layout: Layout, files: list[str], project_ids: list[str]) -> None:
    ours = [layout.projects_root, *(layout.sounds(kind) for kind in SOUND_FOLDERS)]
    if any(new.is_relative_to(folder.resolve()) for folder in ours):
        raise ValidationFailed(
            "The output folder cannot be inside the current projects, sfx or background folder."
        )
    if any(new.is_relative_to(layout.root / name) for name in (".runtime", "previews", "voice_samples")):
        raise ValidationFailed("That folder is used by the app itself. Choose another one.")
    taken = [new / "projects" / p for p in project_ids if _occupied(new / "projects" / p)]
    taken += [new / f for f in files if not f.startswith("projects/") and (new / f).exists()]
    if taken:
        raise Conflict(
            f"{taken[0]} already exists, so your files cannot be moved there.",
            hint="Nothing was changed. Rename or remove it, or choose another folder.",
        )


def _files(base: Path, project_ids: list[str]) -> dict[str, Stamp]:
    """Everything that belongs to the studio, as paths relative to the output folder."""
    found: dict[str, Stamp] = {}
    for name in [*(f"projects/{p}" for p in project_ids), *SOUND_FOLDERS.values()]:
        for parent, _, files in os.walk(base / name):
            for file in files:
                path = Path(parent, file)
                if path.is_symlink() and not name.startswith("projects/"):
                    continue
                stat = path.stat()
                found[path.relative_to(base).as_posix()] = (stat.st_size, stat.st_mtime_ns)
    return found


def _sync(old: Path, new: Path, wanted: dict[str, Stamp], copied: dict[str, Stamp]) -> None:
    """Copy what is new or changed since the last call, and drop copies of files that are gone."""
    for name, stamp in wanted.items():
        if copied.get(name) != stamp:
            (new / name).parent.mkdir(parents=True, exist_ok=True)
            copied[name] = (-1, -1)  # ours to clean up, even if copying fails halfway
            shutil.copyfile(old / name, new / name)
            if not filecmp.cmp(old / name, new / name, shallow=False):
                raise OSError(f"{old / name} was not copied correctly")
            copied[name] = stamp
    for name in copied.keys() - wanted.keys():
        (new / name).unlink(missing_ok=True)
        del copied[name]


def _remove(base: Path, names: list[str], project_ids: list[str]) -> list[str]:
    """Delete our files below base, then folders that are empty. Returns what could not be deleted."""
    left = []
    for name in names:
        try:
            (base / name).unlink(missing_ok=True)
        except OSError:
            left.append(str(base / name))
    for name in [*(f"projects/{p}" for p in project_ids), *SOUND_FOLDERS.values(), "projects"]:
        for parent, _, _ in os.walk(base / name, topdown=False):
            try:
                os.rmdir(parent)
            except OSError:
                pass  # not empty: it holds files that are not ours
    return left


def _plan(session) -> list[str]:
    if session.scalar(select(Job.id).where(Job.status.in_(ACTIVE)).limit(1)):
        raise Conflict(
            "Audio is being generated.", hint="Wait for the job to finish or cancel it, then try again."
        )
    return list(session.scalars(select(Project.id)))


def move_output_folder(db: Database, layout: Layout, value: str | None) -> dict[str, Any]:
    new = parse_folder(value) if value and value.strip() else layout.root.resolve()
    if not layout.changing.acquire(timeout=10):
        raise Conflict("Files are being saved or moved.", hint="Try again in a moment.")
    old = layout.base
    copied: dict[str, Stamp] = {}
    ids: list[str] = []
    switched = False
    try:
        if new == old.resolve():
            return {"projects": 0, "files": 0, "left_behind": []}
        with db.session() as s:
            ids = _plan(s)
        layout.require_available()
        wanted = _files(old, ids)
        _check_target(new, layout, list(wanted), ids)
        new.mkdir(parents=True, exist_ok=True)
        temp_path(new, ".check").unlink()  # fails here if the folder is not writable
        _sync(old, new, wanted, copied)
        # The write lock is held from here, so no project can change between the
        # final pass and the switch. The final pass only copies late changes.
        try:
            with db.session() as s:
                ids = _plan(s)
                wanted = _files(old, ids)
                late = [name for name in wanted if name not in copied]
                _check_target(new, layout, late, [])
                _sync(old, new, wanted, copied)
                layout.base = layout.root if new == layout.root.resolve() else new
                layout.ensure_base()
                _rewrite_paths(s, layout, ids)
                s.merge(Setting(key=SETTING, value=None if layout.base == layout.root else str(new)))
        except BaseException:
            layout.base = old
            raise
        switched = True
        left = _remove(old, list(copied), ids)
        if left:
            log.warning("Moved, but these old copies could not be deleted: %s", ", ".join(left))
        return {"projects": len(ids), "files": len(copied), "left_behind": left}
    except OSError as exc:
        raise StudioError(
            f"The output folder could not be changed: {exc.strerror or exc}.",
            code="output_folder_failed",
            hint="Your files are still in the old folder. Check free space and permissions of the new one.",
        ) from exc
    finally:
        if not switched and new != old.resolve():
            _remove(new, [*copied, *(f"projects/{p}/project.json" for p in ids if copied)], ids)
        layout.changing.release()
