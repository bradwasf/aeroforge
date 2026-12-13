"""Independent verification of the T22-05 CFD builds: supply chain, licences, portability, grids.

Verifier-owned tests (validation/reports/airfoil-cfd-verification.md). Defects found by the
verification are strict xfails that name their defect id (D<n> in that report): they fail loudly
(XPASS -> error) once the defect is fixed, so the marker must then be removed.

Tests that need a built artefact skip, with a reason that names the build script, when the
artefact is absent. They never pass vacuously.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

import numpy as np
import pytest
from cfd_support import (
    CONSTRUCT2D,
    ROOT,
    SU2_MPI,
    SU2_OMP,
    SU2_SERIAL,
    TOOLS,
    naca4_coordinates,
    read_plot3d_2d_unformatted_ascii,
)

SU2_SH = ROOT / "scripts/build_su2.sh"
C2D_SH = ROOT / "scripts/build_construct2d.sh"
OMPI_PREFIX = TOOLS / "opt" / "openmpi-5.0.11"
IS_MAC = sys.platform == "darwin"


def _pins(script: Path) -> dict[str, str]:
    return dict(re.findall(r'^([A-Z0-9_]+)="([^"$]*)"', script.read_text(), re.M))


def _need(path: Path, script: str) -> None:
    if not path.exists():
        pytest.skip(f"{path.relative_to(TOOLS) if TOOLS in path.parents else path} absent: "
                    f"run {script}")


def _tool(name: str) -> str:
    exe = shutil.which(name)
    if exe is None:
        pytest.skip(f"{name} not available on this host")
    return exe


# ----------------------------------------------------------------------------- supply chain

@pytest.mark.parametrize("archive,commit_var", [
    ("SU2-v8.6.0.tar.gz", "SU2_COMMIT"),
    ("eigen-d71c30c47858effcbd39967097a2d99ee48db464.tar.gz", "EIGEN_COMMIT"),
    ("MEL-46205ab019e5224559091375a6d71aabae6bc5b9.tar.gz", "MEL_COMMIT"),
])
def test_forge_archives_embed_the_pinned_commit(archive, commit_var):
    # GitHub/GitLab `git archive` tarballs carry the source commit in the pax global header
    # ("comment" record, what `git get-tar-commit-id` reads). The SHA-256 pin proves the bytes
    # are unchanged; this proves the pinned bytes are the tree of the pinned commit, and the
    # commits were checked upstream by the verifier (tag v8.6.0 -> 7048fd3 via git ls-remote;
    # gitlinks externals/eigen d71c30c, externals/mel 46205ab via the GitHub contents API).
    f = TOOLS / "dl" / "su2" / archive
    _need(f, "scripts/build_su2.sh")
    with tarfile.open(f, "r:gz") as t:
        first = t.next()
        comment = (first.pax_headers if first is not None else {}).get("comment") \
            or t.pax_headers.get("comment")
    assert comment == _pins(SU2_SH)[commit_var]


def test_no_unpinned_network_fetch_in_build_recipes():
    # Every network access in the recipes goes through af_fetch (HTTPS + SHA-256); build tools
    # install with --require-hashes; meson never downloads wraps.
    for s in (SU2_SH, C2D_SH, ROOT / "scripts/lib/build_common.sh"):
        code = "\n".join(ln for ln in s.read_text().splitlines()
                         if not ln.lstrip().startswith("#"))
        code = re.sub(r"\\\n\s*", " ", code)  # join shell line continuations
        assert not re.search(r"\b(git\s+clone|git\s+submodule|wget)\b", code), s
        for m in re.finditer(r"\bcurl\b", code):
            assert s.name == "build_common.sh", (s, m)
        for m in re.finditer(r"pip\s+install[^\n]*", code):
            assert "--require-hashes" in m.group(0), m.group(0)
    assert "--wrap-mode=nodownload" in SU2_SH.read_text()


# ----------------------------------------------------------------------------- licences

_EXCLUDED_SYMBOLS = re.compile(
    r"\b_?(METIS_[A-Za-z]+|ParMETIS_[A-Za-z0-9_]+|libmetis__\w+|libparmetis__\w+|"
    r"TECINI\w*|TECZNE\w*|TECDAT\w*|tecini\w*|tm_build_tree\w*|tm_topology\w*|"
    r"ADIOI_\w+|MPIOI_\w+)\b")


def _defined_symbols(binary: Path) -> str:
    nm = _tool("nm")
    r = subprocess.run([nm, str(binary)], capture_output=True, text=True, timeout=120)
    if r.returncode != 0 and not IS_MAC:  # stripped shared objects: dynamic table
        r = subprocess.run([nm, "-D", str(binary)], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr
    return r.stdout


@pytest.mark.parametrize("binary,script", [
    (SU2_SERIAL, "scripts/build_su2.sh"),
    (SU2_OMP, "scripts/build_su2.sh --variant omp"),
    (SU2_MPI, "scripts/build_su2.sh --variant mpi"),
])
def test_excluded_components_have_no_symbols_in_su2(binary, script):
    # ParMETIS/METIS (non-commercial terms, excluded by open-source policy) and TecIO (Tecplot agreement) must not be
    # linked. SU2's own `*WorkEstimateMetis*` members (FEM work estimates, SU2 code) are not
    # METIS symbols and do not match the pattern.
    _need(binary, script)
    hits = sorted(set(m.group(1) for m in _EXCLUDED_SYMBOLS.finditer(_defined_symbols(binary))))
    assert hits == [], hits[:20]


def test_open_mpi_has_no_treematch_or_romio():
    lib = OMPI_PREFIX / "lib"
    _need(lib, "scripts/build_su2.sh --variant mpi")
    libs = [p for p in lib.iterdir() if p.is_file() and re.search(r"\.(dylib|so)(\.|$)", p.name)]
    assert libs
    for p in libs:
        hits = sorted(set(m.group(1) for m in _EXCLUDED_SYMBOLS.finditer(_defined_symbols(p))))
        assert hits == [], (p.name, hits[:10])
    assert not list(lib.rglob("*romio*")) and not list(lib.rglob("*treematch*"))


def test_mpi_build_compiled_no_metis_or_parmetis():
    cc = TOOLS / "build" / "su2-mpi" / "build" / "compile_commands.json"
    _need(cc, "scripts/build_su2.sh --variant mpi")
    entries = json.loads(cc.read_text())
    assert entries
    cmd = "\n".join(e.get("command", " ".join(e.get("arguments", []))) for e in entries)
    assert "-DHAVE_MPI" in cmd
    assert "-DHAVE_PARMETIS" not in cmd and "-DHAVE_METIS" not in cmd
    assert not [e["file"] for e in entries if "externals/metis" in e["file"]
                or "externals/parmetis" in e["file"]]


_SU2_LICENCES = ["SU2-LICENSE.md", "Eigen-COPYING.MPL2", "Eigen-COPYING.README",
                 "Eigen-COPYING.APACHE", "Eigen-COPYING.BSD", "MEL-LICENSE", "CLI11-LICENSE",
                 "CGNS-LICENSE", "HDF5-COPYING"]


@pytest.mark.parametrize("binary,script", [
    (SU2_SERIAL, "scripts/build_su2.sh"),
    (SU2_OMP, "scripts/build_su2.sh --variant omp"),
    (SU2_MPI, "scripts/build_su2.sh --variant mpi"),
])
def test_compiled_in_licence_texts_are_installed(binary, script):
    # Compiled-in third-party code, measured by the verifier from the ninja dependency database
    # of the serial build: externals/{eigen, mel, CLI11, cgns (+ bundled hdf5)} only. Eigen's
    # BFloat16.h is Apache-2.0 and MKL_support.h three-clause BSD, hence those two texts.
    _need(binary, script)
    lic = binary.parent.parent / "share" / "licenses" / "su2"
    missing = [f for f in _SU2_LICENCES if not (lic / f).is_file()]
    assert missing == []
    assert "Mozilla Public License Version 2.0" in (lic / "Eigen-COPYING.MPL2").read_text()
    assert "Version 3, 29 June 2007" in (lic / "MEL-LICENSE").read_text()


def test_open_mpi_licence_texts_are_installed():
    lic = OMPI_PREFIX / "share" / "licenses" / "openmpi"
    _need(lic, "scripts/build_su2.sh --variant mpi")
    for f in ("LICENSE", "openpmix-LICENSE", "prrte-LICENSE", "hwloc-COPYING", "libevent-LICENSE"):
        assert (lic / f).is_file() and (lic / f).stat().st_size > 500, f


def test_lgpl3_component_is_accompanied_by_the_gpl3_text():
    _need(SU2_SERIAL, "scripts/build_su2.sh")
    lic = SU2_SERIAL.parent.parent / "share" / "licenses" / "su2"
    texts = [p.read_text(errors="replace") for p in lic.iterdir() if p.is_file()]
    assert any("GNU GENERAL PUBLIC LICENSE" in t and "Version 3, 29 June 2007" in t
               and "GNU LESSER" not in t[:200] for t in texts)


def test_su2_patches_carry_dated_modification_notices():
    for p in sorted((ROOT / "patches" / "su2").rglob("*.patch")):
        added = "\n".join(ln[1:] for ln in p.read_text().splitlines()
                          if ln.startswith("+") and not ln.startswith("+++"))
        assert re.search(r"\b20\d\d-\d\d-\d\d\b", added), p.name
        assert re.search(r"(modified|changed)", added, re.I), p.name


# ----------------------------------------------------------------------------- portability

def _macos_minos_all(path: Path) -> list[tuple[int, ...]]:
    """Every macOS minimum (LC_BUILD_VERSION minos or LC_VERSION_MIN_MACOSX) in one file."""
    out = subprocess.run([_tool("otool"), "-l", str(path)], capture_output=True, text=True,
                         timeout=60).stdout
    found = []
    for block in re.split(r"Load command \d+", out):
        if re.search(r"cmd LC_BUILD_VERSION\b", block):
            m = re.search(r"\bminos ([0-9.]+)", block)
        elif re.search(r"cmd LC_VERSION_MIN_MACOSX\b", block):
            m = re.search(r"\bversion ([0-9.]+)", block)
        else:
            continue
        if m:
            found.append(tuple(int(v) for v in m.group(1).split(".")))
    return found


def _macho_files(tree: Path) -> list[Path]:
    magics = (b"\xcf\xfa\xed\xfe", b"\xce\xfa\xed\xfe", b"\xca\xfe\xba\xbe")
    files = []
    for f in sorted(tree.rglob("*")):
        if f.is_file() and not f.is_symlink():
            with f.open("rb") as fh:
                if fh.read(4) in magics:
                    files.append(f)
    return files


# D5, re-pinned in verification round 2. The round-1 threshold (minos <= 14.0, "the oldest macOS
# Apple still patched in 2026") predates the measured-floor platform-minimum policy:
# the supported OS minimum is the highest floor any shipped dependency needs, and
# Homebrew GCC 16.2's runtime objects (static libgfortran/libquadmath in Construct2D, libstdc++/
# libgomp in the omp variant) are all minos 26.0. 26.0 is therefore the policy floor
# (packaging/components/platform-policy.json max_floor.macos on T23); under the old threshold the
# conformant fix could never pass (round-2 defect R2-3). The check covers every Mach-O file of each
# installed payload and, for mpi, of the project-local Open MPI it loads.
STATED_MACOS_FLOOR = (26, 0)


@pytest.mark.skipif(not IS_MAC, reason="macOS-only (Mach-O load commands)")
@pytest.mark.parametrize("binary,script,extra", [
    (SU2_SERIAL, "scripts/build_su2.sh", None),
    (SU2_OMP, "scripts/build_su2.sh --variant omp", None),
    (SU2_MPI, "scripts/build_su2.sh --variant mpi", OMPI_PREFIX),
    (CONSTRUCT2D, "scripts/build_construct2d.sh", None),
])
def test_macos_binaries_target_a_supported_older_macos(binary, script, extra):
    _need(binary, script)
    trees = [binary.parents[1]] + ([extra] if extra else [])
    files = [f for t in trees for f in _macho_files(t)]
    assert binary in files
    too_new, unmarked = [], []
    for f in files:
        mins = _macos_minos_all(f)
        if not mins:
            unmarked.append(f)
        too_new += [(f, m) for m in mins if m > STATED_MACOS_FLOOR]
    assert unmarked == [] and too_new == [], (unmarked, too_new)


@pytest.mark.skipif(not IS_MAC, reason="macOS-only (Mach-O load commands)")
@pytest.mark.xfail(strict=True, reason=(
    "D6 (release-blocking): the omp variant loads Homebrew GCC's libgomp/libstdc++ and the mpi "
    "variant loads libmpi by absolute path, so the payload is not relocatable "
    "(validation/reports/airfoil-cfd-verification.md)."))
@pytest.mark.parametrize("binary,script", [
    (SU2_OMP, "scripts/build_su2.sh --variant omp"),
    (SU2_MPI, "scripts/build_su2.sh --variant mpi"),
])
def test_parallel_variants_have_no_absolute_non_system_load_paths(binary, script):
    _need(binary, script)
    out = subprocess.run([_tool("otool"), "-L", str(binary)], capture_output=True, text=True,
                         timeout=60).stdout.splitlines()[1:]
    paths = [ln.strip().split(" (")[0] for ln in out if ln.strip()]
    bad = [p for p in paths if p.startswith("/") and not p.startswith(("/usr/lib/", "/System/"))]
    assert bad == []


# ----------------------------------------------------------------------------- Construct2D grid

def _naca2412_dense(n: int = 40001) -> np.ndarray:
    """Analytic NACA 2412 (Abbott & von Doenhoff §6.4, open TE), closed by its TE base."""
    m, p, t = 0.02, 0.4, 0.12
    b = np.linspace(0.0, np.pi, n)
    xc = 0.5 * (1.0 - np.cos(b))
    yt = 5 * t * (0.2969 * np.sqrt(xc) - 0.1260 * xc - 0.3516 * xc**2 + 0.2843 * xc**3
                  - 0.1015 * xc**4)
    fwd = xc < p
    yc = np.where(fwd, m / p**2 * (2 * p * xc - xc**2),
                  m / (1 - p) ** 2 * ((1 - 2 * p) + 2 * p * xc - xc**2))
    th = np.arctan(np.where(fwd, 2 * m / p**2 * (p - xc), 2 * m / (1 - p) ** 2 * (p - xc)))
    up = np.column_stack([xc - yt * np.sin(th), yc + yt * np.cos(th)])
    lo = np.column_stack([xc + yt * np.sin(th), yc - yt * np.cos(th)])
    return np.vstack([up[::-1], lo[1:], up[-1:]])


def _dist_to_polyline(pts: np.ndarray, poly: np.ndarray) -> np.ndarray:
    a, b = poly[:-1], poly[1:]
    ab = b - a
    l2 = (ab**2).sum(1)
    out = np.empty(len(pts))
    for k, q in enumerate(pts):
        t = np.clip(((q - a) * ab).sum(1) / l2, 0.0, 1.0)
        out[k] = np.min(np.hypot(*(a + t[:, None] * ab - q).T))
    return out


@pytest.fixture(scope="module")
def c2d_grid(tmp_path_factory):
    _need(CONSTRUCT2D, "scripts/build_construct2d.sh")
    d = tmp_path_factory.mktemp("c2d")
    xy = naca4_coordinates(0.02, 0.4, 0.12, 100)
    (d / "naca2412.dat").write_text("NACA 2412\n" + "\n".join(f"{a:.8f} {b:.8f}" for a, b in xy)
                                    + "\n")
    r = subprocess.run([str(CONSTRUCT2D), "naca2412.dat"], input="GRID\nSMTH\nQUIT\n", cwd=d,
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stdout[-2000:]
    x, y = read_plot3d_2d_unformatted_ascii(d / "naca2412.p3d")
    return x, y, r.stdout


def test_construct2d_wall_orthogonality(c2d_grid):
    # Angle between the first wall-normal grid line and the surface tangent (central difference
    # along the periodic O-grid surface). Tolerance fixed before the run: 90 +/- 10 deg at every
    # surface node (a hyperbolic grid is orthogonal at the wall by construction).
    x, y, _ = c2d_grid
    p = np.stack([x, y], -1)[:, :-1]
    t = np.roll(p[0], -1, 0) - np.roll(p[0], 1, 0)
    e = p[1] - p[0]
    c = (t * e).sum(1) / np.linalg.norm(t, axis=1) / np.linalg.norm(e, axis=1)
    dev = np.abs(90.0 - np.degrees(np.arccos(np.clip(c, -1, 1))))
    assert dev.max() <= 10.0, dev.max()


def test_construct2d_skew_recomputed_independently(c2d_grid):
    # Construct2D's node skew (surface_grid.f90: max over the 4 grid-line angles at a node of
    # 90 - angle), recomputed from the Plot3D file at interior nodes; must equal the printed
    # value (1e-3 deg: 5-digit print) and stay below the generic 45 deg bound.
    x, y, out = c2d_grid
    p = np.stack([x, y], -1)
    c = p[1:-1, 1:-1]

    def ang(a, b):
        cs = (a * b).sum(-1) / np.linalg.norm(a, axis=-1) / np.linalg.norm(b, axis=-1)
        return np.degrees(np.arccos(np.clip(cs, -1, 1)))
    sk = np.max(np.stack([
        90 - ang(p[1:-1, 2:] - c, p[2:, 1:-1] - c), 90 - ang(p[2:, 1:-1] - c, p[1:-1, :-2] - c),
        90 - ang(p[1:-1, :-2] - c, p[:-2, 1:-1] - c), 90 - ang(p[:-2, 1:-1] - c, p[1:-1, 2:] - c),
    ]), axis=0)
    printed = float(re.search(r"Max skew angle \(deg\):\s*([0-9.]+)", out).group(1))
    assert abs(sk.max() - printed) < 1e-3 and sk.max() < 45.0


def test_construct2d_first_layer_yplus_for_its_default_reynolds_number(c2d_grid):
    # Independent estimate: local turbulent flat-plate skin friction (Schlichting,
    # cf = (2 log10 Re_x - 0.65)^-2.3) at x = 0.5 c and Re = 1e6 (Construct2D's default `recd`,
    # menu.f90), y+ = h Re sqrt(cf/2). Expectation fixed before running: y+ <= 1.
    x, y, _ = c2d_grid
    h = np.median(np.hypot(x[1, :-1] - x[0, :-1], y[1, :-1] - y[0, :-1]))
    re_c = 1e6
    cf = (2 * np.log10(re_c * 0.5) - 0.65) ** -2.3
    assert h * re_c * np.sqrt(cf / 2) <= 1.0


def test_construct2d_surface_matches_the_analytic_section_away_from_the_te_corner(c2d_grid):
    # j = 1 line vs the NACA 2412 *equation* (densely evaluated, not the 199-point input
    # polyline): 2e-4 c, fixed before running, for x <= 0.99 c. The blunt-TE corner region is
    # reported separately (the O-grid rounds the base corner; measured 3.5e-4 c at x = 0.9996).
    x, y, _ = c2d_grid
    s = np.column_stack([x[0, :-1], y[0, :-1]])
    s = s[s[:, 0] <= 0.99]
    assert _dist_to_polyline(s, _naca2412_dense()).max() <= 2e-4


def test_construct2d_default_far_field_is_the_documented_15_chords():
    # The verifier read Construct2D's default: `radi = 15.d0` (src/menu.f90), scaled by the
    # hyperbolic marching to get "close to" the requested radius (hyperbolic_surface_grid.f90).
    src = TOOLS / "build" / "construct2d" / "Construct2D_2.1.4" / "src" / "menu.f90"
    _need(src, "scripts/build_construct2d.sh")
    assert re.search(r"^\s*radi\s*=\s*15\.d0", src.read_text(), re.M)


# ----------------------------------------------------------------------------- gate honesty

def test_binary_dependent_tests_skip_not_pass_when_builds_are_absent(tmp_path):
    # Point the suite at an empty tools directory: every binary-dependent test must report
    # SKIPPED (with a reason naming the build script), none PASSED.
    env = {**os.environ, "AEROFORGE_TOOLS_DIR": str(tmp_path / "empty-tools")}
    (tmp_path / "empty-tools").mkdir()
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-rs", "-p", "no:cacheprovider",
                        "-m", "", str(ROOT / "tests" / "test_cfd_builds.py")],
                       cwd=ROOT, env=env, capture_output=True, text=True, timeout=600)
    out = r.stdout
    assert r.returncode == 0, out[-3000:]
    must_skip = ["test_su2_build_record_is_self_describing",
                 "test_construct2d_build_record_is_self_describing",
                 "test_construct2d_generates_default_o_grid",
                 "test_su2_serial_starts_and_iterates",
                 "test_su2_serial_matches_probe_on_tmr_113x33",
                 "test_su2_openmp_two_threads_matches_probe_on_tmr_113x33",
                 "test_su2_mpi_linear_partition_matches_probe_on_tmr_113x33"]
    skipped = re.findall(r"SKIPPED \[\d+\] [^:]+:\d+: (.*)", out)
    assert len(skipped) >= 1
    # Every skip reason names a build script (or the not-downloaded archive).
    assert all("scripts/build_" in s for s in skipped), skipped
    summary = out.strip().splitlines()[-1]
    n_skip = int(re.search(r"(\d+) skipped", summary).group(1))
    # 7 binary tests + 5 archive-hash tests depend on .tools; nothing else may skip.
    assert n_skip == len(must_skip) + 5, summary
