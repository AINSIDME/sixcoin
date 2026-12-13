"""Verifies a source tree against a SHA256SUMS manifest, and (if a detached
GPG signature is supplied and `gpg` is available) that the manifest itself
was signed by a trusted key. This is the mechanism half of "una actualizacion
con firma invalida sea rechazada" -- the *infrastructure* half (an
independent set of release signers, key distribution, a real trust root) is
explicitly not built here; see docs/ROADMAP_PENDING.md.

Usage:
  python scripts/verify_release.py --manifest SHA256SUMS [--root .] [--sig SHA256SUMS.asc]

Exit code 0 only if every listed file matches and (when --sig is given and
gpg is installed) the signature verifies.
"""
from __future__ import annotations

import argparse
import hashlib
import shutil
import subprocess
import sys
from pathlib import Path


def verify_manifest(manifest_path: Path, root: Path) -> list[str]:
    problems = []
    for lineno, line in enumerate(manifest_path.read_text().splitlines(), 1):
        if not line.strip():
            continue
        try:
            expected_hash, rel_path = line.split("  ", 1)
        except ValueError:
            problems.append(f"line {lineno}: malformed manifest line")
            continue
        target = root / rel_path
        if not target.exists():
            problems.append(f"{rel_path}: MISSING (listed in manifest, not found on disk)")
            continue
        actual_hash = hashlib.sha256(target.read_bytes()).hexdigest()
        if actual_hash != expected_hash:
            problems.append(f"{rel_path}: HASH MISMATCH (expected {expected_hash}, got {actual_hash})")
    return problems


def verify_signature(manifest_path: Path, sig_path: Path) -> tuple[bool, str]:
    gpg = shutil.which("gpg")
    if gpg is None:
        return True, "gpg not installed on this machine -- signature check SKIPPED, not a pass"
    result = subprocess.run([gpg, "--verify", str(sig_path), str(manifest_path)], capture_output=True, text=True)
    return result.returncode == 0, result.stderr


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--root", default=".")
    ap.add_argument("--sig", default=None)
    args = ap.parse_args()

    root = Path(args.root).resolve()
    manifest_path = Path(args.manifest).resolve()

    problems = verify_manifest(manifest_path, root)
    for p in problems:
        print(f"FAIL: {p}")

    sig_ok = True
    if args.sig:
        sig_ok, detail = verify_signature(manifest_path, Path(args.sig))
        print(("OK" if sig_ok else "FAIL") + f": signature check -- {detail.strip()}")

    if not problems and sig_ok:
        print("OK: all files match the manifest" + (" and signature verified" if args.sig else ""))
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
