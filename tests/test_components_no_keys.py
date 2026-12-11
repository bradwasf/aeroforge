"""No signing secrets or test keys are committed (design §4.5)."""

from __future__ import annotations

import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def test_no_minisign_secret_keys_or_test_trust_roots_committed() -> None:
    files = subprocess.run(["git", "ls-files", "-z"], cwd=REPO, capture_output=True,
                           check=True).stdout.decode().split("\0")
    offenders = []
    for rel in filter(None, files):
        p = REPO / rel
        if not p.is_file() or p.stat().st_size > 2_000_000:
            continue
        data = p.read_bytes()
        if rel.startswith("tests/") and rel.endswith(".py"):
            continue  # tests mention the markers as strings; they generate keys at run time
        if b"minisign encrypted secret key" in data or b"rsign encrypted secret key" in data:
            offenders.append(rel)
        if b"untrusted comment: " in data and b"AEROFORGE THROWAWAY TEST KEY" in data \
                and not rel.endswith((".py", ".md", ".rs")):
            offenders.append(rel)
    assert offenders == []
    assert not (REPO / "python/aeroforge/components/trust/keyset.json").exists()
