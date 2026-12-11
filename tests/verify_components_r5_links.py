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


@pytest.mark.xfail(
    strict=True,
    reason="R5-L1 (Low, follow-up F2): the ccwrap log joins arguments with spaces, so a quoted "
    "argument holding a standalone -c/-E/-S/-M/--help/--version word makes linkcheck.is_link read "
    "a mapped link as a compile; with another link in the build, that link's map is never read "
    "and an undeclared archive passes. Fix: check every logged call whose linker map was written (and log "
    "arguments unambiguously).",
)
def test_mapped_link_with_a_quoted_stop_word_is_still_checked(tmp_path: Path) -> None:
    (tmp_path / "und.c").write_text("int und(void){return 1;}\n")
    (tmp_path / "m.c").write_text("int und(void); int main(void){return und();}\n")
    (tmp_path / "ok.c").write_text("int main(void){return 0;}\n")
    subprocess.run(["cc", "-c", "und.c"], cwd=tmp_path, check=True)
    subprocess.run(["ar", "rcs", "libundecl.a", "und.o"], cwd=tmp_path, check=True)
    log = tmp_path / "arglog.txt"
    env = {"PATH": "/usr/bin:/bin", "AEROFORGE_ARGLOG": str(log)}
    wrap = str(SC / "ccwrap")
    subprocess.run([wrap, "cc", "-o", "helper", "ok.c"], cwd=tmp_path, env=env, check=True)
    subprocess.run(
        [wrap, "cc", '-DUSAGE="try --help for usage"', "-o", "p", "m.c", "libundecl.a"],
        cwd=tmp_path,
        env=env,
        check=True,
    )
    assert log.read_text().count("\tmap=") == 2  # ccwrap mapped both links
    sys.path.insert(0, str(SC))
    import linkcheck

    with pytest.raises(SystemExit, match="libundecl"):
        linkcheck.check_static_links(log, [], linker="ld64", require_maps=True, delete_maps=True)
