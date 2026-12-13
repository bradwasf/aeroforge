"""T22-05: project-local SU2 and Construct2D builds — hash pinning, build records, smoke runs.

Network-free. Tests that need a built binary are skipped only when that binary is absent (run
``scripts/build_su2.sh [--variant mpi]`` / ``scripts/build_construct2d.sh``); the skip reason
names the script. Long SU2 runs are marked ``slow``.

Reference values:
- SU2 cl/cd on the TMR 113x33 grid: AeroForge's own T22 design probe (docs/design/
  airfoil-workspace.md §4.4.4 / App. A.4: an earlier SU2 8.6.0 run on the same grid). TMR
  publishes no SA result for this grid, so these tests are build-to-build regression and
  self-consistency checks, not agreement with TMR. The external check of the SU2 build is the
  verifier's 897x257 comparison with TMR's CFL3D/FUN3D results
  (validation/reports/airfoil-cfd-verification.md B4a; summarised in
  validation/reports/airfoil-cfd-builds.md).
- Construct2D: its own source code and user manual (defaults, wall-spacing formula).

Tolerances are fixed in each test with their justification, before the first run (CONTRIBUTING.md,
"Every formula and dataset is cited" and "Tolerances are pre-registered"); changes made after a
run are listed in the validation report.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys as _sys
import tarfile
import tomllib
from pathlib import Path

import numpy as np
import pytest

_sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts" / "lib"))
import build_info as _bi
from cfd_support import (
    CONSTRUCT2D,
    MPIRUN,
    ROOT,
    SU2_MPI,
    SU2_OMP,
    SU2_SERIAL,
    TMR_GRID,
    TMR_PROVENANCE,
    TOOLS,
    build_info,
    cgrid_to_su2,
    naca4_coordinates,
    read_history,
    read_plot3d_2d_unformatted_ascii,
    read_tmr_grid,
    write_su2,
)

SCRIPTS = {"su2": ROOT / "scripts/build_su2.sh", "construct2d": ROOT / "scripts/build_construct2d.sh"}
COMMON = ROOT / "scripts/lib/build_common.sh"
BASH = shutil.which("bash")

needs_su2 = pytest.mark.skipif(not SU2_SERIAL.is_file(),
                               reason="SU2 not built: run scripts/build_su2.sh")
needs_su2_mpi = pytest.mark.skipif(not (SU2_MPI.is_file() and MPIRUN.is_file()),
                                   reason="SU2 MPI variant not built: run "
                                          "scripts/build_su2.sh --variant mpi")
needs_su2_omp = pytest.mark.skipif(not SU2_OMP.is_file(),
                                   reason="SU2 OpenMP variant not built: run "
                                          "scripts/build_su2.sh --variant omp")
needs_c2d = pytest.mark.skipif(not CONSTRUCT2D.is_file(),
                               reason="Construct2D not built: run scripts/build_construct2d.sh")
needs_bash = pytest.mark.skipif(BASH is None, reason="bash not available")


def _pins(script: Path) -> dict[str, str]:
    """``NAME="value"`` assignments at the top level of a build script."""
    return dict(re.findall(r'^([A-Z0-9_]+)="([^"$]*)"', script.read_text(), re.M))


def _policy_external(name: str) -> dict:
    pol = tomllib.loads((ROOT / "licenses/policy.toml").read_text())
    return next(o for o in pol["override"] if o.get("ecosystem") == "external"
                and o["name"] == name)


# ----------------------------------------------------------------------------- hash pinning

PINS = {
    # (script, URL var, SHA var) — every upstream input of the two builds.
    "su2": ("su2", "SU2_URL", "SU2_SHA256"),
    "eigen": ("su2", "EIGEN_URL", "EIGEN_SHA256"),
    "mel": ("su2", "MEL_URL", "MEL_SHA256"),
    "openmpi": ("su2", "OMPI_URL", "OMPI_SHA256"),
    "hdf5-lbnl-licence": ("su2", "HDF5_LBNL_URL", "HDF5_LBNL_SHA256"),
    "libquadmath-licence": ("construct2d", "QUADMATH_LIC_URL", "QUADMATH_LIC_SHA256"),
    "gcc-runtime-exception": ("su2", "GCC_RTEXC_URL", "GCC_RTEXC_SHA256"),
    "construct2d": ("construct2d", "URL", "SHA256"),
}


@pytest.mark.parametrize("key", sorted(PINS))
def test_every_input_is_pinned_to_https_and_sha256(key):
    script, url_var, sha_var = PINS[key]
    txt = SCRIPTS[script].read_text()
    pins = _pins(SCRIPTS[script])
    assert re.fullmatch(r"[0-9a-f]{64}", pins[sha_var]), sha_var
    url = re.search(rf'^{url_var}="([^"]+)"', txt, re.M).group(1)
    assert url.startswith("https://"), url
    # The script fetches through af_fetch with exactly this URL/SHA pair.
    assert re.search(rf'af_fetch "\${url_var}" +"\${sha_var}"', txt), key


@pytest.mark.parametrize("name,sha_var", [("su2", "SU2_SHA256"), ("construct2d", "SHA256")])
def test_pinned_upstream_hash_is_recorded_in_the_licence_policy(name, sha_var):
    sha = _pins(SCRIPTS[name])[sha_var]
    ov = _policy_external(name)
    assert sha[:8] in ov["evidence"] and sha[-4:] in ov["evidence"]


def test_su2_submodule_commits_match_the_archives_they_name():
    p = _pins(SCRIPTS["su2"])
    # Commits read from the v8.6.0 tree via the GitHub contents API (gitlinks), 2026-12-10.
    assert p["EIGEN_COMMIT"] == "d71c30c47858effcbd39967097a2d99ee48db464"
    assert p["MEL_COMMIT"] == "46205ab019e5224559091375a6d71aabae6bc5b9"
    assert p["SU2_COMMIT"] == "7048fd35f56d4bf52e586429d6746a36a10255f8"


def test_fetch_verifies_hash_before_moving_and_extract_checks_members():
    txt = COMMON.read_text()
    body = txt[txt.index("af_fetch() {"): txt.index("af_check_members() {")]
    assert body.index('if [[ "$got" != "$want" ]]') < body.index('mv -f "$stage/download"')
    assert "--proto '=https' --proto-redir '=https'" in body
    for s in SCRIPTS.values():
        t = s.read_text()
        assert "af_extract" in t and "tar -x" not in t and "unzip -q" not in t
        assert "sudo" not in t


def _bash(snippet: str, cwd: Path) -> subprocess.CompletedProcess:
    return subprocess.run([BASH, "-c", f'set -euo pipefail; source "{COMMON}"; {snippet}'],
                          cwd=cwd, capture_output=True, text=True, timeout=60)


@needs_bash
def test_fetch_accepts_matching_cached_file_without_network(tmp_path):
    f = tmp_path / "dl" / "a.tar"
    f.parent.mkdir()
    f.write_bytes(b"payload")
    sha = hashlib.sha256(b"payload").hexdigest()
    # Port 9 on loopback (discard) is never contacted: the cached file matches.
    r = _bash(f'af_fetch https://127.0.0.1:9/a.tar {sha} "{f}"', tmp_path)
    assert r.returncode == 0, r.stderr
    assert "verified (cached)" in r.stdout


@needs_bash
def test_fetch_discards_tampered_cache_and_fails_without_a_verified_copy(tmp_path):
    f = tmp_path / "dl" / "a.tar"
    f.parent.mkdir()
    f.write_bytes(b"tampered")
    want = hashlib.sha256(b"payload").hexdigest()
    r = _bash(f'af_fetch https://127.0.0.1:9/a.tar {want} "{f}"', tmp_path)
    assert r.returncode != 0
    assert not f.exists()  # the mismatching file is gone; nothing unverified remains
    assert not list(f.parent.glob(".stage.*"))


@needs_bash
def test_fetch_refuses_plain_http(tmp_path):
    r = _bash(f'af_fetch http://example.invalid/a 00 "{tmp_path / "a"}"', tmp_path)
    assert r.returncode != 0 and "non-HTTPS" in r.stderr


@needs_bash
def test_extract_refuses_parent_directory_members(tmp_path):
    evil = tmp_path / "evil.tar"
    payload = tmp_path / "p.txt"
    payload.write_text("x")
    with tarfile.open(evil, "w") as t:
        t.add(payload, arcname="../escape.txt")
    r = _bash(f'af_extract "{evil}" "{tmp_path / "out"}"', tmp_path)
    assert r.returncode != 0 and "parent-directory" in r.stderr
    assert not (tmp_path / "escape.txt").exists()


@pytest.mark.parametrize("rel,sha_var,script", [
    ("dl/su2/SU2-v8.6.0.tar.gz", "SU2_SHA256", "su2"),
    ("dl/su2/eigen-d71c30c47858effcbd39967097a2d99ee48db464.tar.gz", "EIGEN_SHA256", "su2"),
    ("dl/su2/MEL-46205ab019e5224559091375a6d71aabae6bc5b9.tar.gz", "MEL_SHA256", "su2"),
    ("dl/openmpi/openmpi-5.0.11.tar.bz2", "OMPI_SHA256", "su2"),
    ("dl/construct2d/Construct2D_2.1.4.zip", "SHA256", "construct2d"),
])
def test_downloaded_archives_match_their_pins(rel, sha_var, script):
    f = TOOLS / rel
    if not f.is_file():
        pytest.skip(f"{rel} not downloaded (run scripts/build_{script}.sh)")
    assert hashlib.sha256(f.read_bytes()).hexdigest() == _pins(SCRIPTS[script])[sha_var]


def test_tmr_grid_matches_its_provenance_record():
    prov = json.loads(TMR_PROVENANCE.read_text())["files"][0]
    raw = gzip.decompress(TMR_GRID.read_bytes())
    assert hashlib.sha256(raw).hexdigest() == prov["sha256_uncompressed"]
    assert prov["licence"] == "CC0-1.0"


def _patch_header_and_body(name: str) -> tuple[list[str], list[str]]:
    lines = (ROOT / "patches/su2/mpi" / name).read_text().splitlines()
    i = next(k for k, ln in enumerate(lines) if ln.startswith("--- a/"))
    return lines[:i], lines[i:]


def test_su2_patches_have_a_dated_header_naming_the_file_they_change():
    # LGPL-2.1 §2(b) (verification D3): the patch header says what is changed and when; the
    # dated notice inside the patched file is checked by verify_airfoil_cfd_builds.py.
    for name in ("0001-mpi-without-parmetis.patch", "0002-linear-partition-without-parmetis.patch"):
        head, body = _patch_header_and_body(name)
        text = " ".join(head)
        assert re.search(r"modified 20\d\d-\d\d-\d\d", text), name
        assert body[0][len("--- a/"):] in text, name


def test_mpi_patch_only_removes_metis_and_parmetis():
    p = _patch_header_and_body("0001-mpi-without-parmetis.patch")[1]
    removed = [ln[1:].strip() for ln in p if ln.startswith("-") and not ln.startswith("---")]
    added = [ln[1:].strip() for ln in p if ln.startswith("+") and not ln.startswith("+++")]
    code_removed = [r for r in removed if r and not r.startswith("#")]
    assert code_removed == ["subdir('externals/metis')", "su2_deps     += metis_dep",
                            "su2_cpp_args += '-DHAVE_METIS'", "subdir('externals/parmetis')",
                            "su2_deps     += parmetis_dep", "su2_cpp_args += '-DHAVE_PARMETIS'"]
    assert all(a.startswith("#") for a in added if a)  # comments only


def test_mpi_partition_patch_only_colours_points_by_their_linear_owner():
    # 0002 adds one #elif branch to CPhysicalGeometry::SetColorGrid_Parallel (colouring plus a
    # one-line run-time notice on the master rank, D14) and removes nothing.
    lines = _patch_header_and_body("0002-linear-partition-without-parmetis.patch")[1]
    assert lines[0] == "--- a/Common/src/geometry/CPhysicalGeometry.cpp"
    assert not [ln for ln in lines if ln.startswith("-") and not ln.startswith("---")]
    added = "\n".join(ln[1:] for ln in lines if ln.startswith("+") and not ln.startswith("+++"))
    code = re.sub(r"/\*.*?\*/", "", added, flags=re.S)  # drop the comment block
    code = [c.strip() for c in code.splitlines() if c.strip()]
    assert code == ["#elif defined(HAVE_MPI)", "if (size == SINGLE_NODE) return;",
                    "if (rank == MASTER_NODE)",
                    'cout << "AeroForge MPI build: no ParMETIS; linear block partition of the '
                    'grid points (lower "',
                    '"parallel efficiency than a graph partition on large grids)." << endl;',
                    "for (unsigned long iPoint = 0; iPoint < nPoint; iPoint++) {",
                    "nodes->SetColor(iPoint, rank);", "}"]


def test_source_tar_is_bit_reproducible(tmp_path):
    # Verification D11: the same tree gives the same bytes whatever the file mtimes, owners or
    # creation order (scripts/lib/repro_tar.py).
    tree = tmp_path / "src" / "pkg-1-source"
    (tree / "b").mkdir(parents=True)
    (tree / "b" / "x.txt").write_text("x")
    (tree / "a.txt").write_text("a")
    (tree / "run.sh").write_text("#!/bin/sh\n")
    (tree / "run.sh").chmod(0o700)
    py = [shutil.which("python3") or "python3", "-I", str(ROOT / "scripts/lib/repro_tar.py")]
    env = {**os.environ, "SOURCE_DATE_EPOCH": "1765324800"}
    r1 = subprocess.run([*py, str(tmp_path / "1.tar"), str(tmp_path / "src"), "pkg-1-source"],
                        env=env, capture_output=True, text=True, timeout=60)
    assert r1.returncode == 0, r1.stderr
    for f in tree.rglob("*"):
        os.utime(f, (1_000_000_000, 1_000_000_000))
    (tree / "a.txt").chmod(0o600)
    r2 = subprocess.run([*py, str(tmp_path / "2.tar"), str(tmp_path / "src"), "pkg-1-source"],
                        env=env, capture_output=True, text=True, timeout=60)
    assert r2.returncode == 0, r2.stderr
    assert (tmp_path / "1.tar").read_bytes() == (tmp_path / "2.tar").read_bytes()
    with tarfile.open(tmp_path / "1.tar") as t:
        members = t.getmembers()
    assert [m.name for m in members] == ["pkg-1-source", "pkg-1-source/a.txt", "pkg-1-source/b",
                                         "pkg-1-source/b/x.txt", "pkg-1-source/run.sh"]
    assert {(m.uid, m.gid, m.uname, m.gname, m.mtime) for m in members} == {
        (0, 0, "", "", 1765324800)}
    # File modes are fixed (0644), not copied: the executable bit differs between hosts (a Docker
    # Desktop bind mount reports every file executable; first seen as a macOS/Linux tar mismatch).
    assert {m.name: m.mode for m in members}["pkg-1-source/run.sh"] == 0o644


# ----------------------------------------------------------------------------- build records

# ----------------------------------------------------------------------------- platform floors
# The supported OS minimums are the highest floor any shipped dependency needs;
# packaging/components/platform-policy.json is the single source of truth.

def _floors_of(frag: dict) -> dict[str, list[str]]:
    """Verbatim copy of tests/test_components_build.py::_floors_of (the
    platform-floor equality guard's reader), so the build records here stay readable by it."""
    out: dict[str, list[str]] = {"macos": [], "glibc": [], "windows": []}
    for a in frag["artifacts"]:
        if a["role"] == "payload" and isinstance(a["platform"], dict):
            out["macos"] += [a["platform"]["macos_min"]] if a["platform"].get("macos_min") else []
            out["glibc"] += [a["platform"]["libc_min"]] if a["platform"].get("libc_min") else []
    facts = frag["provenance"]["facts"]
    out["macos"] += [v for v in (facts.get("macos_min"), facts.get("binary_minos")) if v]
    out["macos"] += list((facts.get("runtime_minos") or {}).values())
    out["glibc"] += [facts["glibc_min"]] if facts.get("glibc_min") else []
    scan = facts.get("relocation_scan") or {}
    for key, fact in (("macos", "measured_macos_min"), ("glibc", "measured_glibc_min"),
                      ("windows", "measured_windows_min")):
        out[key] += [scan[fact]] if scan.get(fact) else []
    return out


def _policy_floor() -> dict[str, str]:
    d = dict(re.findall(r'^(AF_DEFAULT_[A-Z_]+)="([^"]*)"', COMMON.read_text(), re.M))
    floor = {"macos": d["AF_DEFAULT_MACOS_MIN"], "glibc": d["AF_DEFAULT_GLIBC_MAX"]}
    pol = ROOT / "packaging/components/platform-policy.json"
    if pol.is_file():
        floor = {k: v for k, v in json.loads(pol.read_text())["max_floor"].items()
                 if k in ("macos", "glibc")}
    return floor


def test_platform_floor_defaults_equal_the_policy():
    """The scripts' fallback floors are the measured platform maxima, and equal the policy file
    whenever it is present."""
    d = dict(re.findall(r'^(AF_DEFAULT_[A-Z_]+)="([^"]*)"', COMMON.read_text(), re.M))
    assert (d["AF_DEFAULT_MACOS_MIN"], d["AF_DEFAULT_GLIBC_MAX"]) == ("26.0", "2.38")
    pol = ROOT / "packaging/components/platform-policy.json"
    if pol.is_file():
        mf = json.loads(pol.read_text())["max_floor"]
        assert (mf["macos"], mf["glibc"]) == ("26.0", "2.38"), \
            "policy moved: update AF_DEFAULT_* in scripts/lib/build_common.sh and rebuild"
    for script in SCRIPTS.values():
        txt = script.read_text()
        assert 'MACOS_MIN="$(af_policy_floor "$ROOT" macos "$AF_DEFAULT_MACOS_MIN")"' in txt
        assert 'export MACOSX_DEPLOYMENT_TARGET="$MACOS_MIN"' in txt
        assert "floor_macos" in txt and "floor_glibc" in txt


# Real tool output (otool 1030 on Homebrew GCC 16.2's libgomp; binutils 2.42 readelf on
# Ubuntu 24.04's libgcc_s.so.1 and libgomp.so.1), trimmed.
_OTOOL_L = """Load command 9
      cmd LC_UUID
  cmdsize 24
    uuid 4125B413-AD14-3A10-B200-2F3A2A7C7540
Load command 10
      cmd LC_BUILD_VERSION
  cmdsize 32
 platform 1
    minos 26.0
      sdk 26.0
   ntools 1
     tool 3
Load command 11
      cmd LC_VERSION_MIN_MACOSX
  cmdsize 16
  version 10.13
      sdk 10.13
"""
_READELF_V = """Version definition section '.gnu.version_d' contains 18 entries:
 Addr: 0x0000000000002818  Offset: 0x00002818  Link: 5 (.dynstr)
  000000: Rev: 1  Flags: BASE  Index: 1  Cnt: 1  Name: libgcc_s.so.1
  0x001c: Rev: 1  Flags: none  Index: 2  Cnt: 1  Name: GCC_13.0.0
  0x0054: Rev: 1  Flags: none  Index: 4  Cnt: 2  Name: GCC_3.0
  0x0070: Parent 1: GLIBC_2.0

Version needs section '.gnu.version_r' contains 2 entries:
 Addr: 0x0000000000008dd0  Offset: 0x00008dd0  Link: 5 (.dynstr)
  000000: Version: 1  File: ld-linux-aarch64.so.1  Cnt: 1
  0x0010:   Name: GLIBC_2.17  Flags: none  Version: 42
  0x0020: Version: 1  File: libc.so.6  Cnt: 4
  0x0030:   Name: GLIBC_2.32  Flags: none  Version: 41
  0x0050:   Name: GLIBC_2.38  Flags: none  Version: 39
  0x0060:   Name: GLIBC_PRIVATE  Flags: none  Version: 38
"""


def test_floor_parsers_read_real_tool_output():
    assert _bi.macho_minos(_OTOOL_L) == ["26.0", "10.13"]
    assert _bi.vmax(_bi.macho_minos(_OTOOL_L)) == "26.0"   # numeric, not string, order
    needs, defined = _bi.elf_versions(_READELF_V)
    assert needs == {"ld-linux-aarch64.so.1": {"GLIBC_2.17"},
                     "libc.so.6": {"GLIBC_2.32", "GLIBC_2.38", "GLIBC_PRIVATE"}}
    assert defined == {"GCC_13.0.0", "GCC_3.0"}
    assert _bi.version_family_max(set().union(*needs.values())) == {"GLIBC": "2.38"}
    assert _bi.version_family_max({"GLIBCXX_3.4.9", "GLIBCXX_3.4.32", "CXXABI_1.3.9"}) == \
        {"CXXABI": "1.3.9", "GLIBCXX": "3.4.32"}


def _assert_floor_record(info: dict) -> None:
    """The build record carries measured floors in the component manager's layout, none above
    the policy, and (Linux) a GCC runtime that resolves inside the payload."""
    pol = _policy_floor()
    facts = info["provenance"]["facts"]
    floors = _floors_of(info)
    scan = facts["relocation_scan"]
    if info["platform"].startswith("macos"):
        assert floors["macos"], "no macOS floor recorded"
        over = [v for v in floors["macos"] if _bi.vkey(v) > _bi.vkey(pol["macos"])]
        assert not over, (over, scan.get("files"))
        assert all(v and _bi.vkey(v) <= _bi.vkey(pol["macos"]) for v in scan["files"].values())
        assert facts["deployment_target"] == pol["macos"]
        assert facts["binary_minos"] == pol["macos"]
        assert scan["unresolved"] == []
        assert f"MACOSX_DEPLOYMENT_TARGET={pol['macos']}" in info["provenance"]["build_flags"]
    elif info["platform"].startswith("linux"):
        assert floors["glibc"], "no glibc floor recorded"
        assert all(_bi.vkey(v) <= _bi.vkey(pol["glibc"]) for v in floors["glibc"])
        assert scan["unresolved"] == [] and scan["gcc_runtime_not_bundled"] == []
        assert scan["gcc_versions_not_defined_by_bundle"] == []
    assert facts["floor_policy"]["macos"] == pol["macos"]
    assert facts["floor_policy"]["glibc"] == pol["glibc"]


@needs_su2
def test_su2_build_record_is_self_describing():
    info = build_info(SU2_SERIAL)
    p = _pins(SCRIPTS["su2"])
    assert info["upstream"]["sha256"] == p["SU2_SHA256"]
    assert info["upstream"]["commit"] == p["SU2_COMMIT"]
    assert info["upstream"]["licence"] == "LGPL-2.1-or-later"
    assert {i["sha256"] for i in info["inputs"]} >= {p["SU2_SHA256"], p["EIGEN_SHA256"],
                                                     p["MEL_SHA256"]}
    flags = info["provenance"]["build_flags"]
    for f in ("--buildtype=release", "--wrap-mode=nodownload", "-Dcpu-arch=",
              "-Denable-tecio=false", "-Dwith-mpi=disabled"):
        assert f in flags
    assert info["platform"] in {"macos-aarch64", "macos-x86_64", "linux-aarch64",
                                "linux-x86_64", "windows-x86_64"}
    tools = {t["name"] for t in info["provenance"]["builder"]["tools"]}
    assert {"c++", "meson", "ninja"} <= tools
    cfd = next(f for f in info["files"] if f["path"].endswith("bin/SU2_CFD")
               or f["path"].endswith("bin/SU2_CFD.exe"))
    assert hashlib.sha256(SU2_SERIAL.read_bytes()).hexdigest() == cfd["sha256"]
    assert "share/licenses/su2/SU2-LICENSE.md" in info["licence_files"]
    # Verification D4 / D12: GPL-3.0 text for the LGPL-3.0 MEL; HDF5's LBNL terms.
    lic = SU2_SERIAL.parent.parent / "share/licenses/su2"
    gpl = (lic / "GPL-3.0.txt").read_text()
    assert "GNU GENERAL PUBLIC LICENSE" in gpl[:200] and "Version 3, 29 June 2007" in gpl[:200]
    assert hashlib.sha256((lic / "HDF5-COPYING_LBNL_HDF5").read_bytes()).hexdigest() == \
        _pins(SCRIPTS["su2"])["HDF5_LBNL_SHA256"]
    srcart = TOOLS / info["source_artifact"].split()[0]
    assert srcart.is_file()
    # Verification D11: the corresponding source says how to rebuild it.
    with tarfile.open(srcart) as t:
        readme = t.extractfile(f"{srcart.name[:-4]}/README").read().decode()
    assert "How to rebuild from this archive" in readme
    assert f"bash recipe/scripts/build_su2.sh --variant {info['variant']}" in readme
    # Measured OS floors (whole load closure) in the component-manager layout.
    for b in (SU2_SERIAL, SU2_OMP, SU2_MPI):
        if b.is_file():
            rec = build_info(b)
            _assert_floor_record(rec)
            if rec["platform"].startswith("linux"):
                libdir = b.parent.parent / "lib"
                assert (libdir / "libstdc++.so.6").is_file()
                assert (b.parent.parent / "share/licenses/su2/"
                        "GCC-RUNTIME-LIBRARY-EXCEPTION-3.1.txt").is_file()
                assert all("$ORIGIN/../lib" in (r or "")
                           for r in rec["provenance"]["facts"]["relocation_scan"]["runpath"].values())
    if SU2_MPI.is_file():  # D3: the patched build lists AeroForge's dated modifications
        mods = (SU2_MPI.parent.parent / "share/licenses/su2/AeroForge-MODIFICATIONS.txt")
        assert re.search(r"0002-linear-partition-without-parmetis.patch\s+\(modified 20\d\d-",
                         mods.read_text())


@needs_c2d
def test_construct2d_build_record_is_self_describing():
    info = build_info(CONSTRUCT2D)
    assert info["upstream"]["sha256"] == _pins(SCRIPTS["construct2d"])["SHA256"]
    assert info["upstream"]["licence"] == "GPL-3.0-or-later"
    # The shipped prebuilt binaries were deleted, not executed.
    assert any("deleted unexecuted" in n for n in info["notes"])
    assert not (TOOLS / "build/construct2d/Construct2D_2.1.4/bin").exists()
    srcart = TOOLS / info["source_artifact"].split()[0]
    assert srcart.is_file()
    with tarfile.open(srcart) as t:
        readme = t.extractfile(f"{srcart.name[:-4]}/README").read().decode()
    assert "How to rebuild from this archive" in readme  # verification D11
    # Verification D8: where libquadmath (LGPL-2.1-or-later) is statically linked, its licence
    # text and the location of its source ship with the binary. The build records whether nm
    # found it; check that claim independently where nm exists.
    note = next(n for n in info["notes"] if n.startswith("libquadmath statically linked:"))
    lic = CONSTRUCT2D.parent.parent / "share/licenses/construct2d"
    nm = shutil.which("nm")
    if nm:
        syms = subprocess.run([nm, str(CONSTRUCT2D)], capture_output=True, text=True,
                              timeout=60).stdout
        assert ("quadmath" in syms.lower()) == note.endswith("yes"), note
    if note.endswith("yes"):
        lgpl = (lic / "libquadmath-LGPL-2.1.txt").read_text()
        assert "GNU LESSER GENERAL PUBLIC LICENSE" in lgpl and "Version 2.1" in lgpl
        assert "source release" in (lic / "libquadmath-SOURCE.txt").read_text()
        assert "share/licenses/construct2d/libquadmath-LGPL-2.1.txt" in info["licence_files"]
    _assert_floor_record(info)  # measured OS floors
    if info["platform"].startswith("macos") and "static" in " ".join(
            info["provenance"]["build_flags"]):
        # The static GCC runtime archives were measured member by member.
        assert {"libgfortran.a", "libquadmath.a"} <= set(info["provenance"]["facts"]["runtime_minos"])


# ----------------------------------------------------------------------------- Construct2D smoke

@needs_c2d
def test_construct2d_generates_default_o_grid(tmp_path):
    # Analytic NACA 2412 (Abbott & von Doenhoff equations, cfd_support.naca4_coordinates),
    # 100 cosine-spaced points per side; default options; GRID -> SMTH (as the T22 probe A.4).
    xy = naca4_coordinates(0.02, 0.4, 0.12, 100)
    lines = ["NACA 2412"] + [f"{a:.8f} {b:.8f}" for a, b in xy]
    (tmp_path / "naca2412.dat").write_text("\n".join(lines) + "\n")
    r = subprocess.run([str(CONSTRUCT2D), "naca2412.dat"], input="GRID\nSMTH\nQUIT\n",
                       cwd=tmp_path, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stdout[-2000:] + r.stderr
    out = r.stdout
    # First-layer distance from Construct2D's own formula (src/surface_util.f90 wall_distance):
    # y0 = y+ * Lref / (Re * sqrt(Cf/2)), Cf = (2 log10 Re - 0.65)^-2.3, with the defaults of
    # src/menu.f90 (ypls 0.9, recd 1e6, cfrc 0.5). It does not depend on the coordinates.
    # Tolerance: 1e-8 relative, the printed precision (9 significant digits) with margin.
    # (Before the fix round this compared with the T22 probe's 1.04e-5; source now: the code.)
    cf = (2.0 * np.log10(1.0e6) - 0.65) ** -2.3
    y0_ref = 0.9 * 0.5 / (1.0e6 * np.sqrt(0.5 * cf))
    y0 = float(re.search(r"First layer wall distance:\s*([0-9.Ee+-]+)", out).group(1))
    assert abs(y0 - y0_ref) <= 1e-8 * y0_ref, (y0, y0_ref)
    # Grid dimensions are set by the defaults (src/menu.f90: nsrf = 250, jmax = 100).
    x, y = read_plot3d_2d_unformatted_ascii(tmp_path / "naca2412.p3d")
    assert x.shape == (100, 250)
    # O-grid: first and last i lines coincide (periodic seam), exactly as written.
    assert np.allclose(x[:, 0], x[:, -1]) and np.allclose(y[:, 0], y[:, -1])
    # The j = 1 line is the airfoil surface: within 1e-3 c of the input polyline (Construct2D
    # re-panels on a spline; the 9-significant-digit output and spline-vs-chord deviation of
    # a 199-point cosine polyline are both < 1e-4 c, so 1e-3 c is a coarse containment check).
    # The input section has an open (blunt) trailing edge; the O-grid wraps round its base, so
    # the reference outline includes the closing base segment (last point -> first point).
    surf = np.column_stack([x[0], y[0]])
    closed = np.vstack([xy, xy[:1]])
    seg_a, seg_b = closed[:-1], closed[1:]
    d = np.min(_point_segment_distance(surf, seg_a, seg_b), axis=1)
    assert d.max() < 1e-3, d.max()
    # Wall-normal spacing at the first layer equals the requested distance (1e-6 c covers the
    # 9-digit Plot3D output; the spacing is measured along the j direction).
    dj = np.hypot(x[1] - x[0], y[1] - y[0])
    assert abs(np.median(dj) - y0) < 1e-6
    # Far field (D10 of the verification): Construct2D's default farfield radius is RADI = 15 c
    # (src/menu.f90 `radi = 15.d0`; user manual: "for the hyperbolic grid generator, the location
    # of the outer boundary can only be approximately specified"). The hyperbolic marcher sizes
    # its cell budget for RADI * lenscale with lenscale = 1.2, "scale factor to get farfield
    # radius close to that requested" (src/hyperbolic_surface_grid.f90), so 1.2 * RADI is the
    # code's own upper scale. The lower bound 0.75 * RADI is a judgement: the manual gives no
    # number. It was fixed in the verification fix round, when the realised 12.1-13.6 c
    # (0.81-0.90 RADI) was already known, so it is a regression guard against a changed default
    # or a broken march, not a validation bound. T22-09 enforces the far-field policy itself.
    radi, lenscale = 15.0, 1.2
    r_far = np.hypot(x[-1] - 0.5, y[-1])  # distance of the outer j line from mid-chord
    assert 0.75 * radi <= r_far.min() and r_far.max() <= lenscale * radi, (r_far.min(),
                                                                          r_far.max())
    skew = float(re.search(r"Max skew angle \(deg\):\s*([0-9.]+)", out).group(1))
    assert skew < 45.0  # generic quality bound; the value is reported, not compared (inputs differ)


def _point_segment_distance(p, a, b):
    """Distances (n_points, n_segments) from points ``p`` to segments ``a[k] -> b[k]``."""
    ab = b - a
    t = ((p[:, None, :] - a[None]) * ab[None]).sum(-1) / (ab**2).sum(-1)[None]
    proj = a[None] + np.clip(t, 0.0, 1.0)[..., None] * ab[None]
    return np.linalg.norm(p[:, None, :] - proj, axis=-1)


# ----------------------------------------------------------------------------- SU2 smoke

# T22 probe A.4 configuration (design §4.4.4): SA (SU2 default variant SA-noft2), M 0.15,
# Re 6e6, alpha 10 deg, T 300 K, Roe + MUSCL, adaptive CFL 10 -> 1000, ILU-FGMRES.
SU2_CFG = """\
SOLVER= RANS
KIND_TURB_MODEL= SA
MATH_PROBLEM= DIRECT
RESTART_SOL= NO
MACH_NUMBER= 0.15
AOA= 10.0
FREESTREAM_TEMPERATURE= 300.0
REYNOLDS_NUMBER= 6.0E6
REYNOLDS_LENGTH= 1.0
REF_ORIGIN_MOMENT_X = 0.25
REF_ORIGIN_MOMENT_Y = 0.00
REF_ORIGIN_MOMENT_Z = 0.00
REF_LENGTH= 1.0
REF_AREA= 1.0
REF_DIMENSIONALIZATION= FREESTREAM_PRESS_EQ_ONE
MARKER_HEATFLUX= ( airfoil, 0.0 )
MARKER_FAR= ( farfield )
MARKER_PLOTTING= ( airfoil )
MARKER_MONITORING= ( airfoil )
NUM_METHOD_GRAD= WEIGHTED_LEAST_SQUARES
NUM_METHOD_GRAD_RECON= LEAST_SQUARES
CFL_NUMBER= 10.0
CFL_ADAPT= YES
CFL_ADAPT_PARAM= ( 0.5, 1.5, 1.0, 1000.0 )
ITER= {iters}
LINEAR_SOLVER= FGMRES
LINEAR_SOLVER_PREC= ILU
LINEAR_SOLVER_ERROR= 1E-10
LINEAR_SOLVER_ITER= 20
CONV_NUM_METHOD_FLOW= ROE
MUSCL_FLOW= YES
MUSCL_KAPPA_FLOW= 0.5
TIME_DISCRE_FLOW= EULER_IMPLICIT
CONV_NUM_METHOD_TURB= SCALAR_UPWIND
MUSCL_TURB= YES
MUSCL_KAPPA_TURB= 0.0
SLOPE_LIMITER_TURB= NONE
TIME_DISCRE_TURB= EULER_IMPLICIT
CFL_REDUCTION_TURB= 1.0
% Iteration-capped run (ITER). SU2's own residual stop is set out of reach (rms[rho] reaches
% about -10.0 at 5 000 and -10.55 at 15 000 iterations; the SA residual stalls near -8.49, see
% the validation report). Convergence is judged by the test instead: force stationarity over
% the last 500 iterations plus the residual levels actually achieved.
CONV_FIELD= RMS_DENSITY
CONV_RESIDUAL_MINVAL= -14
CONV_STARTITER= 10
MESH_FORMAT= SU2
MESH_FILENAME= n0012_113-33.su2
TABULAR_FORMAT= CSV
CONV_FILENAME= history
OUTPUT_FILES= (RESTART, SURFACE_CSV)
SURFACE_FILENAME= surface_flow
RESTART_FILENAME= restart_flow
OUTPUT_WRT_FREQ= 100000
SCREEN_OUTPUT= (INNER_ITER, WALL_TIME, RMS_DENSITY, RMS_NU_TILDE, LIFT, DRAG, MOMENT_Z)
HISTORY_OUTPUT= (ITER, RMS_RES, AERO_COEFF, WALL_TIME)
"""


def _su2_case(tmp_path: Path, iters: int) -> Path:
    x, y, _ = read_tmr_grid()
    # TMR neutral map: wall i = 25..89 (1-based) -> lower trailing-edge index 24 (0-based).
    write_su2(cgrid_to_su2(x, y, i_te_lower=24), tmp_path / "n0012_113-33.su2")
    (tmp_path / "run.cfg").write_text(SU2_CFG.format(iters=iters))
    return tmp_path


def _run_su2(cmd: list[str], cwd: Path, timeout: float,
             threads: int = 1) -> list[dict[str, float]]:
    r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout,
                       env={**os.environ, "OMP_NUM_THREADS": str(threads)})
    (cwd / "log.txt").write_text(r.stdout + r.stderr)
    assert r.returncode == 0, (r.stdout + r.stderr)[-3000:]
    return read_history(cwd / "history.csv")


def test_tmr_grid_converts_to_the_expected_su2_topology():
    x, y, _ = read_tmr_grid()
    assert x.shape == (33, 113)
    m = cgrid_to_su2(x, y, i_te_lower=24)
    # 113 x 33 nodes minus the 25 merged wake-cut nodes; 112 x 32 cells; wall 89 - 25 = 64
    # edges; far field 112 (outer) + 2 x 32 (outflow) edges.
    assert len(m.points) == 113 * 33 - 25
    assert len(m.quads) == 112 * 32
    assert len(m.markers["airfoil"]) == 64 and len(m.markers["farfield"]) == 176
    wall = m.points[np.unique(m.markers["airfoil"])]
    assert abs(wall[:, 0].min()) < 1e-6 and abs(wall[:, 0].max() - 1.0) < 1e-6


@needs_su2
def test_su2_serial_starts_and_iterates(tmp_path):
    # Fast smoke: 20 iterations must run and write the expected history columns.
    hist = _run_su2([str(SU2_SERIAL), "run.cfg"], _su2_case(tmp_path, 20), timeout=120)
    assert len(hist) == 20
    assert {"CL", "CD", "rms[Rho]"} <= set(hist[0])
    assert all(np.isfinite([h["CL"] for h in hist]))


# Reference: AeroForge's own T22 design probe (§4.4.4 / App. A.4), 113x33 grid: cl 1.0051,
# cd 0.03609 (final values, 15 000 iterations); cl was within 1e-5 of its final value from
# iteration 4 361. This is a self-consistency / build-regression reference, NOT TMR data: TMR
# publishes no SA result on this grid (verification report B4). This run stops at 5 000
# iterations. Tolerances (fixed before the first run):
#   cl: 1e-4 = 5e-5 rounding of the recorded 4-decimal value + 1e-5 iterative band at >= 4 361
#       iterations + 4e-5 for the different build flags (the probe used SU2's default
#       -march=native; this build uses no -march) acting on a not fully converged state.
#   cd: 1e-5 = 5e-6 rounding of the recorded 5-decimal value + 5e-6 for iteration and flags.
#   residual: log10 rms[Rho] <= -9.5 at 5 000 iterations (the probe history reached -10.04 at the
#       same iteration; 0.5 decade allowance for the different flags).
CL_REF, CD_REF, CL_TOL, CD_TOL, RES_MAX, N_IT = 1.0051, 0.03609, 1e-4, 1e-5, -9.5, 5000
# Convergence criterion (verification D2; replaces SU2's never-met rms[rho] <= -11 stop):
#   force stationarity over the last 500 iterations, the design's SU2 iterative-convergence
#   policy (docs/design/airfoil-workspace.md §7.1): (max - min) cl <= 1e-5 |cl| and
#   (max - min) cd <= 1e-4 cd;
#   achieved residual levels: rms[rho] <= -9.5 (above) and the SA residual log10 rms[nu_tilde]
#   <= -8.0. The SA residual stalls at -8.49 from about iteration 500 (verification B4; ~99.8 %
#   of it comes from points held at SU2's lower clip nu_tilde = 1e-16, validation report §3.4).
#   The bound is that achieved floor with the same 0.5-decade allowance as rms[rho]; it was set
#   in the verification fix round with the floor known.
STAT_WINDOW, CL_STAT_REL, CD_STAT_REL, RES_NU_MAX = 500, 1e-5, 1e-4, -8.0
# Remaining-error estimate (verification round 2, R2-1, issue #45). The window range bounds the
# force *rate*: a geometric approach c(n) = c_inf + A q^n with time constant tau passes it with a
# remaining error of about bound * tau / 500. The rule is therefore paired with an Aitken
# (geometric-tail) extrapolation of the window: the means m1, m2, m3 of three consecutive blocks
# of TAIL_BLOCK rows ending at n satisfy m_k - c_inf = B r^k for any geometric tail (r = q^h), so
# r = (m3 - m2)/(m2 - m1) and c_inf = m3 + (m3 - m2) r/(1 - r) exactly, and the remaining error
# is |c(n) - c_inf|. Block means, not single rows, so that round-off noise in the history does not
# drive the ratio. Cases: 0 < r < 1 (contracting): the estimate above. r <= 0 (the block
# differences change sign: oscillation or noise): max(|m2 - m1|, |m3 - m2|), the range already
# bounds the amplitude. r >= 1 (drift that does not contract within the window): no finite
# extrapolation exists, so the point is rejected unless the drift per block is below
# TAIL_NOISE * bound; a non-geometric drift that slow needs >= TAIL_BLOCK / TAIL_NOISE (16 600)
# iterations to move by the bound, which no finite window can exclude (stated limitation).
TAIL_BLOCK, TAIL_NOISE = STAT_WINDOW // 3, 1e-2


def tail_remaining_error(c: np.ndarray, n: int, bound: float) -> float:
    """Estimated |c(n) - c_inf| from the last 3 * TAIL_BLOCK rows ending at row n (see above);
    ``inf`` for a non-contracting drift above the noise threshold."""
    h = TAIL_BLOCK
    m1, m2, m3 = (float(np.mean(c[n - (3 - k) * h + 1 : n - (2 - k) * h + 1])) for k in range(3))
    d1, d2 = m2 - m1, m3 - m2
    if d1 == 0.0 and d2 == 0.0:
        return abs(float(c[n]) - m3)
    r = d2 / d1 if d1 != 0.0 else np.inf
    if 0.0 < r < 1.0:
        return abs(float(c[n]) - (m3 + d2 * r / (1.0 - r)))
    if r <= 0.0:
        return max(abs(d1), abs(d2))
    return abs(d2) if abs(d2) <= TAIL_NOISE * bound else np.inf


def stationarity_met(cl: np.ndarray, cd: np.ndarray, n: int) -> bool:
    """The convergence rule at row ``n``: (max - min) of cl and cd over the last STAT_WINDOW rows
    within CL_STAT_REL |cl| and CD_STAT_REL cd (design §7.1), and the tail-extrapolated remaining
    error within the same relative bounds (R2-1)."""
    if n + 1 < STAT_WINDOW:
        return False
    w = slice(n - STAT_WINDOW + 1, n + 1)
    for c, rel in ((cl, CL_STAT_REL), (cd, CD_STAT_REL)):
        bound = rel * abs(float(c[n]))
        if np.ptp(c[w]) > bound or tail_remaining_error(c, n, bound) > bound:
            return False
    return True


def _assert_probe_reference_and_converged(hist: list[dict[str, float]]) -> None:
    last = hist[-1]
    assert len(hist) == N_IT
    assert abs(last["CL"] - CL_REF) <= CL_TOL, last["CL"]
    assert abs(last["CD"] - CD_REF) <= CD_TOL, last["CD"]
    assert last["rms[Rho]"] <= RES_MAX, last["rms[Rho]"]
    assert last["rms[nu]"] <= RES_NU_MAX, last["rms[nu]"]
    cl = np.array([h["CL"] for h in hist])
    cd = np.array([h["CD"] for h in hist])
    w = slice(-STAT_WINDOW, None)
    assert np.ptp(cl[w]) <= CL_STAT_REL * abs(cl[-1]), (cl[w].min(), cl[w].max())
    assert np.ptp(cd[w]) <= CD_STAT_REL * cd[-1], (cd[w].min(), cd[w].max())
    n = len(hist) - 1
    e_cl = tail_remaining_error(cl, n, CL_STAT_REL * abs(cl[-1]))
    e_cd = tail_remaining_error(cd, n, CD_STAT_REL * cd[-1])
    assert e_cl <= CL_STAT_REL * abs(cl[-1]), ("tail-extrapolated cl error", e_cl)
    assert e_cd <= CD_STAT_REL * cd[-1], ("tail-extrapolated cd error", e_cd)


@pytest.mark.slow
@needs_su2
def test_su2_serial_matches_probe_on_tmr_113x33(tmp_path):
    hist = _run_su2([str(SU2_SERIAL), "run.cfg"], _su2_case(tmp_path, N_IT), timeout=900)
    _assert_probe_reference_and_converged(hist)


@pytest.mark.slow
@needs_su2_omp
def test_su2_openmp_two_threads_matches_probe_on_tmr_113x33(tmp_path):
    # Shared-memory parallel variant, 2 threads. Threading changes the colouring of edge loops
    # and so the summation order, not the converged solution: the serial tolerances apply.
    cmd = [str(SU2_OMP), "-t", "2", "run.cfg"]
    hist = _run_su2(cmd, _su2_case(tmp_path, N_IT), timeout=900, threads=2)
    _assert_probe_reference_and_converged(hist)


@pytest.mark.slow
@needs_su2_mpi
def test_su2_mpi_linear_partition_matches_probe_on_tmr_113x33(tmp_path):
    # 2 MPI ranks. METIS/ParMETIS are not compiled in (licence, patches/su2/mpi/0001), and
    # patch 0002 makes SU2 keep its linear (block) distribution of the 3 704 points instead.
    # Before 0002 every point stayed on rank 0 and rank 1 crashed in ILU on an empty matrix
    # (measured, validation report). The partition must be real and the result must meet the
    # serial tolerances: the partition changes the block-ILU preconditioner and the summation
    # order, not the converged solution. SU2 prints the sum over ranks of local points (owned +
    # ghost; CPhysicalGeometry.cpp, MPI_SUM of nPoint): exactly 3 704 when one rank owns the
    # whole grid, more than 3 704 only when a halo exists, i.e. when the grid is split.
    cmd = [str(MPIRUN), "-n", "2", str(SU2_MPI), "run.cfg"]
    hist = _run_su2(cmd, _su2_case(tmp_path, N_IT), timeout=900)
    log = (tmp_path / "log.txt").read_text()
    assert "Executing the partitioning functions" not in log  # ParMETIS path not compiled
    m = re.search(r"(\d+) vertices including ghost points", log)
    assert m and int(m.group(1)) > 3704, m and m.group(0)
    # D14: the build says at run time that it uses the linear partition (patch 0002).
    assert "AeroForge MPI build: no ParMETIS; linear block partition" in log
    _assert_probe_reference_and_converged(hist)
