"""Round-5 verification of R4-L1..R4-L4 on realistic build recipes (real ld64 links).

``validation/scripts/verify_components_r5_links.sh`` runs CMake-, meson-, autotools/libtool- and
solver-recipe-style compile and link lines through ``ccwrap`` (plus one-call compile-and-link,
``-x c … -x none``, ``-L/-l``, response files and ``LIBRARY_PATH``), once with an undeclared
archive (must be refused) and once with only declared ones (must be accepted).
``verify_components_r5_map_paths.sh`` links archives in directories whose paths hold
parentheses and spaces. The same scripts were run on GNU ld in ``gcc:14 --network none``
(report §15, B5.1/B5.2); here the host's ld64 runs them on every gate.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SC = ROOT / "scripts" / "components"
VS = ROOT / "validation" / "scripts"

pytestmark = pytest.mark.skipif(
    sys.platform != "darwin" or not shutil.which("cc") or not shutil.which("gfortran"),
    reason="real ld64 links need macOS with cc and gfortran",
)


def test_realistic_recipes_ld64(tmp_path: Path) -> None:
    out = tmp_path / "ld64"
    subprocess.run(
        ["bash", str(VS / "verify_components_r5_links.sh"), str(out), str(SC / "ccwrap"), "ld64"],
        check=True,
        capture_output=True,
        timeout=600,
    )
    p = subprocess.run(
        [sys.executable, str(VS / "components_r5_link_judge.py"), str(SC), str(out), "ld64"],
        capture_output=True,
        text=True,
        timeout=600,
    )
    assert p.returncode == 0, p.stderr
    res = json.loads((out / "results.json").read_text())
    assert len(res) == 19, sorted(res)
    bad = {k: v for k, v in res.items() if not v["ok"]}
    assert not bad, p.stdout
    assert sum(v["expect"] == "refuse" for v in res.values()) == 10


def test_map_paths_with_parentheses_and_spaces_ld64(tmp_path: Path) -> None:
    p = subprocess.run(
        [
            "bash",
            str(VS / "verify_components_r5_map_paths.sh"),
            str(tmp_path / "m"),
            str(SC / "ccwrap"),
            "cc",
            sys.executable,
            str(SC),
            "ld64",
        ],
        capture_output=True,
        text=True,
        timeout=600,
    )
    lines = [ln for ln in p.stdout.splitlines() if ln.strip()]
    assert len(lines) == 20, p.stdout + p.stderr
    assert not [ln for ln in lines if ln.startswith("LEAK")], p.stdout
    # -L"dir with space" fails closed (the log joins arguments with spaces): a follow-up, not a leak
    assert len([ln for ln in lines if ln.startswith("FAILCLOSED")]) == 3, p.stdout
