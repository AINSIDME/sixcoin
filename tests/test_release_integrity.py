"""Proves the release-integrity *mechanism* works: an unmodified tree
verifies clean, and a single tampered byte anywhere in a tracked file is
detected. Does not test real release-signing infrastructure (there isn't
any -- see docs/ROADMAP_PENDING.md); this only proves the SHA-256 manifest
check itself is sound.
"""
import subprocess
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"


def _make_release_tree(tmp_path: Path) -> Path:
    release = tmp_path / "release"
    release.mkdir()
    (release / "a.py").write_text("print('hello')\n")
    sub = release / "pkg"
    sub.mkdir()
    (sub / "b.py").write_text("x = 1\n")
    return release


def _run(args: list[str], cwd: Path):
    return subprocess.run([sys.executable, *args], cwd=cwd, capture_output=True, text=True)


def test_clean_tree_verifies_ok(tmp_path):
    release = _make_release_tree(tmp_path)
    manifest = release / "SHA256SUMS"
    # make_release_manifest.py walks from its own repo root by default; for
    # this isolated test tree we build the manifest by hand using the same
    # hashing the script uses, to avoid depending on this repo's own layout.
    import hashlib
    lines = []
    for p in sorted(release.rglob("*.py")):
        digest = hashlib.sha256(p.read_bytes()).hexdigest()
        lines.append(f"{digest}  {p.relative_to(release).as_posix()}")
    manifest.write_text("\n".join(lines) + "\n")

    result = _run([str(SCRIPTS / "verify_release.py"), "--manifest", "SHA256SUMS", "--root", "."], cwd=release)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "OK: all files match" in result.stdout


def test_tampered_file_detected(tmp_path):
    release = _make_release_tree(tmp_path)
    manifest = release / "SHA256SUMS"
    import hashlib
    lines = []
    for p in sorted(release.rglob("*.py")):
        digest = hashlib.sha256(p.read_bytes()).hexdigest()
        lines.append(f"{digest}  {p.relative_to(release).as_posix()}")
    manifest.write_text("\n".join(lines) + "\n")

    # tamper a single byte in a.py after the manifest was made -- simulating
    # a modified update package
    (release / "a.py").write_text("print('hello')  # extra\n")

    result = _run([str(SCRIPTS / "verify_release.py"), "--manifest", "SHA256SUMS", "--root", "."], cwd=release)
    assert result.returncode == 1
    assert "HASH MISMATCH" in result.stdout
