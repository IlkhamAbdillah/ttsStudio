#!/usr/bin/env python3
"""Install what is missing, build the dashboard if needed, and start AI Voice Studio.

    python start.py              install if needed, then run until Ctrl+C
    python start.py --setup-only install and build, but do not start

Needs Python 3.11+, and Node.js 20.9+ to build the dashboard. Standard library only.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import venv
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VENV = ROOT / ".venv"
BIN = VENV / ("Scripts" if os.name == "nt" else "bin")
PYTHON = BIN / ("python.exe" if os.name == "nt" else "python")
FRONTEND = ROOT / "frontend"


def digest(paths: list[Path]) -> str:
    total = hashlib.sha256()
    for path in sorted(paths):
        total.update(str(path.relative_to(ROOT)).encode() + b"\0" + path.read_bytes())
    return total.hexdigest()


def outdated(stamp: Path, value: str) -> bool:
    return not stamp.is_file() or stamp.read_text("ascii") != value


def install_python() -> None:
    if not PYTHON.exists():
        print("Creating the Python environment…", flush=True)
        venv.create(VENV, with_pip=True)
    stamp, value = VENV / ".voice-studio-stamp", digest([ROOT / "pyproject.toml"])
    if outdated(stamp, value):
        print("Installing Python packages…", flush=True)
        subprocess.run(
            [PYTHON, "-m", "pip", "install", "--quiet", "--disable-pip-version-check", "-e", str(ROOT)],
            check=True,
        )
        stamp.write_text(value, "ascii")


def build_dashboard() -> None:
    sources = [FRONTEND / f for f in ("package-lock.json", "next.config.ts", "tsconfig.json")]
    for folder in ("app", "components", "lib"):
        sources += [p for p in (FRONTEND / folder).rglob("*") if p.is_file()]
    stamp, value = FRONTEND / "out" / ".voice-studio-stamp", digest(sources)
    if not outdated(stamp, value):
        return
    npm = shutil.which("npm")
    if npm is None:
        print(
            "Node.js was not found, so the dashboard is not built. The CLI and API work without it.",
            file=sys.stderr,
        )
        return
    print("Building the dashboard (first run or after an update)…", flush=True)
    subprocess.run([npm, "ci", "--no-audit", "--no-fund", "--loglevel=error"], cwd=FRONTEND, check=True)
    environment = {**os.environ, "NEXT_TELEMETRY_DISABLED": "1"}
    subprocess.run([npm, "run", "build", "--silent"], cwd=FRONTEND, check=True, env=environment)
    stamp.write_text(value, "ascii")


def main() -> int:
    if sys.version_info < (3, 11):
        print("AI Voice Studio needs Python 3.11 or newer.", file=sys.stderr)
        return 1
    try:
        install_python()
        build_dashboard()
    except subprocess.CalledProcessError as error:
        print(f"\nSetup failed (exit code {error.returncode}). See docs/TROUBLESHOOTING.md.", file=sys.stderr)
        return 1
    voice = BIN / ("voice.exe" if os.name == "nt" else "voice")
    if "--setup-only" in sys.argv[1:]:
        print(f"Ready. Command line tool: {voice}")
        return 0
    if os.name != "nt":
        os.execv(voice, [str(voice), "server"])  # the server receives signals directly
    try:
        return subprocess.run([voice, "server"], check=False).returncode
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
