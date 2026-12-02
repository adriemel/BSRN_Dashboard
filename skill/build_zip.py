#!/usr/bin/env python3
"""Build the uploadable claude.ai skill zip from skill/bsrn-event-analysis.

    python skill/build_zip.py            # writes skill/dist/bsrn-event-analysis.zip
    python skill/build_zip.py --force    # overwrite an existing zip

Adds BUILD_INFO.txt (git commit, build time UTC) so the installed version can be traced back.
Refuses to build from a working tree with uncommitted changes in skill/bsrn-event-analysis
unless --dirty is given.
"""

from __future__ import annotations

import argparse
import datetime as dt
import subprocess
import sys
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILL = HERE / "bsrn-event-analysis"
DIST = HERE / "dist"
EXCLUDE_DIRS = {"__pycache__", ".pytest_cache"}
EXCLUDE_SUFFIXES = {".pyc", ".pyo"}


def git(*args: str) -> str:
    try:
        return subprocess.run(["git", *args], cwd=HERE, capture_output=True, text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return ""


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--force", action="store_true", help="overwrite existing zip")
    ap.add_argument("--dirty", action="store_true", help="allow uncommitted changes")
    a = ap.parse_args()

    if not (SKILL / "SKILL.md").is_file():
        print(f"error: {SKILL / 'SKILL.md'} not found", file=sys.stderr)
        return 1
    status = git("status", "--porcelain", "--", str(SKILL))
    if status and not a.dirty:
        print("error: uncommitted changes in the skill folder (commit first or pass --dirty):\n" + status,
              file=sys.stderr)
        return 1
    DIST.mkdir(exist_ok=True)
    out = DIST / "bsrn-event-analysis.zip"
    if out.exists() and not a.force:
        print(f"error: {out} exists (use --force)", file=sys.stderr)
        return 1

    commit = git("rev-parse", "--short", "HEAD") or "unknown"
    branch = git("rev-parse", "--abbrev-ref", "HEAD") or "unknown"
    info = (f"commit: {commit}{' (dirty)' if status else ''}\nbranch: {branch}\n"
            f"built_utc: {dt.datetime.now(dt.timezone.utc):%Y-%m-%dT%H:%M:%SZ}\n"
            "source: https://github.com/adriemel/BSRN_Dashboard/tree/main/skill\n")
    n = 0
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for p in sorted(SKILL.rglob("*")):
            rel = p.relative_to(HERE)
            if p.is_dir() or EXCLUDE_DIRS & set(rel.parts) or p.suffix in EXCLUDE_SUFFIXES:
                continue
            z.write(p, rel.as_posix())
            n += 1
        z.writestr("bsrn-event-analysis/BUILD_INFO.txt", info)
    print(f"{out} ({n} files, commit {commit})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
