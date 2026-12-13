"""Generates a minimal CycloneDX-shaped SBOM (software bill of materials)
for this project's own runtime dependencies, from requirements.txt's pinned
hashes -- not from whatever happens to be installed in the environment that
runs this script, so the SBOM always describes exactly what a hash-locked
install would produce.

Usage: python scripts/sbom.py > sbom.json
"""
from __future__ import annotations

import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

REQ_LINE = re.compile(r"^([A-Za-z0-9_.-]+)==([A-Za-z0-9_.!+-]+)\s+--hash=sha256:([0-9a-f]{64})")


def parse_requirements(path: Path) -> list[dict]:
    components = []
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        m = REQ_LINE.match(line)
        if not m:
            continue
        name, version, sha256 = m.groups()
        components.append({
            "type": "library",
            "name": name,
            "version": version,
            "purl": f"pkg:pypi/{name}@{version}",
            "hashes": [{"alg": "SHA-256", "content": sha256}],
        })
    return components


def main() -> None:
    root = Path(__file__).resolve().parent.parent
    components = []
    for req_file, scope in [("requirements.txt", "required"), ("requirements-dev.txt", "optional")]:
        for c in parse_requirements(root / req_file):
            c["scope"] = scope
            components.append(c)

    sbom = {
        "bomFormat": "CycloneDX",
        "specVersion": "1.5",
        "serialNumber": "urn:uuid:00000000-0000-0000-0000-000000000000",
        "version": 1,
        "metadata": {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "component": {"type": "application", "name": "sixcoin", "version": "0.1.0-proto"},
        },
        "components": components,
    }
    json.dump(sbom, sys.stdout, indent=2)
    sys.stdout.write("\n")


if __name__ == "__main__":
    main()
