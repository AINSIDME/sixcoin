"""Writes SHA256SUMS for every tracked source file, in the standard
`sha256sum` format (so it can also be checked with `sha256sum -c`). This is
what a real release pipeline would sign with an offline key held by an
independent set of release signers (see docs/ROADMAP_PENDING.md for what's
still missing to make that real, vs. this prototype's bare mechanism).

Usage: python scripts/make_release_manifest.py > SHA256SUMS
"""
from __future__ import annotations

import hashlib
import sys
from pathlib import Path

TRACKED_SUFFIXES = {".py", ".txt", ".md", ".ps1", ".sh"}
EXCLUDE_DIR_NAMES = {".venv", "__pycache__", ".git", "node_modules", ".pytest_cache", "demo_run",
                      "testnet_v1_run", "my_wallet"}
EXCLUDE_FILE_NAMES = {"SHA256SUMS"}


def iter_tracked_files(root: Path):
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        if any(part in EXCLUDE_DIR_NAMES for part in path.parts):
            continue
        if path.name in EXCLUDE_FILE_NAMES:
            continue
        if path.suffix in TRACKED_SUFFIXES:
            yield path


def main() -> None:
    root = Path(__file__).resolve().parent.parent
    for path in iter_tracked_files(root):
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        rel = path.relative_to(root).as_posix()
        sys.stdout.write(f"{digest}  {rel}\n")


if __name__ == "__main__":
    main()
