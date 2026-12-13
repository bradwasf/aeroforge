"""Licence guard (GPL-3.0-or-later compliance): AeroForge's aero paths must not load GPL-incompatible
CasADi plugins.

The casadi wheel (LGPL) bundles Ipopt/MUMPS (EPL-2.0), METIS (EPL-1.0) and the COIN-OR
Cbc/Clp/Bonmin stack, which are not combinable with AeroForge's GPL-3.0-or-later licence. They are
dlopen()ed only when an NLP/QP solve runs (CasADi ``nlpsol``/``qpsol``/``conic``; AeroSandbox
``Opti``). Each aero adapter path is run in a fresh interpreter, which then lists the shared
objects mapped into its own process (macOS: ``lsof -p <pid>``; Linux: ``/proc/self/maps``).

Allow-list policy: every mapped file whose name mentions casadi, or that lives inside the casadi
package directory (where the wheel bundles its third-party libraries), must match an allowed
pattern;
anything else casadi-related fails the test so a new plugin gets a licence review first. Allowed
plugins are implemented inside CasADi's own source tree (LGPL-3.0-or-later):
``libcasadi`` (core), ``libcasadi_interpolant_{linear,bspline}`` (casadi/solvers/
linear_interpolant.cpp, bspline_interpolant.cpp) and ``libcasadi_linsol_{lsqr,qr,ldl,
symbolicqr,tridiag}`` (casadi/solvers/lsqr.cpp, linsol_qr.cpp, linsol_ldl.cpp, symbolic_qr.cpp,
linsol_tridiag.cpp). Baseline measured 2026-12-10: libcasadi, libcasadi_interpolant_bspline,
libcasadi_linsol_lsqr.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

pytest.importorskip("aerosandbox")
pytest.importorskip("casadi")

ROOT = Path(__file__).resolve().parents[1]

FORBIDDEN = re.compile(
    r"^lib(ipopt|coinmumps|coinmetis|Cbc|Clp|bonmin|casadi_nlpsol_|casadi_conic_)", re.I)
ALLOWED_CASADI = re.compile(
    r"^libcasadi(\.[0-9.]*)?\.(dylib|so)([0-9.]*)?$"
    r"|^libcasadi_interpolant_(linear|bspline)\b"
    r"|^libcasadi_linsol_(lsqr|qr|ldl|symbolicqr|tridiag)\b"
    r"|^_casadi\b"  # the SWIG Python extension module itself
    r"|^libc\+\+\.")  # LLVM libc++ shipped in the wheel (Apache-2.0 WITH LLVM-exception)

LISTER = textwrap.dedent("""
    import os, subprocess, sys
    def mapped():
        if sys.platform == "darwin":
            out = subprocess.run(["lsof", "-p", str(os.getpid())], capture_output=True,
                                 text=True).stdout.splitlines()
            return sorted({ln.split()[-1] for ln in out[1:] if ln.split()})
        with open("/proc/self/maps") as f:
            return sorted({ln.split()[-1] for ln in f if len(ln.split()) >= 6})
""")

WORKLOADS = {
    "neuralfoil_polar": """
        from aeroforge.solvers.registry import default_registry, execute
        execute(default_registry().get("neuralfoil"), {"naca": "2412"},
                {"alpha": [0.0, 0.05, 0.1], "reynolds": 1e6, "mach": 0.1})
    """,
    "vlm_derivatives": """
        from aeroforge.solvers.registry import default_registry, execute
        from aeroforge.solvers.aero._asb import FlightCondition
        from aeroforge.testing import example_aircraft
        execute(default_registry().get("asb.vlm"), example_aircraft(),
                {"conditions": [FlightCondition(velocity=50.0, alpha=0.05)], "derivatives": True})
    """,
    "aerobuildup_derivatives": """
        from aeroforge.solvers.registry import default_registry, execute
        from aeroforge.solvers.aero._asb import FlightCondition
        from aeroforge.testing import example_aircraft
        execute(default_registry().get("asb.aerobuildup"), example_aircraft(),
                {"conditions": [FlightCondition(velocity=50.0, alpha=0.05)], "derivatives": True,
                 "controls": {"elevator": 0.05}})
    """,
    "liftingline": """
        from aeroforge.solvers.registry import default_registry, execute
        from aeroforge.solvers.aero._asb import FlightCondition
        from aeroforge.testing import example_aircraft
        execute(default_registry().get("asb.liftingline"), example_aircraft(),
                {"conditions": [FlightCondition(velocity=50.0, alpha=0.05)], "derivatives": True,
                 "derivative_vars": ["alpha", "beta"], "controls": {"aileron": 0.05}})
    """,
    "aero_table": """
        from aeroforge.solvers.aero.database import build_aero_table
        from aeroforge.testing import example_aircraft
        build_aero_table("asb.aerobuildup", example_aircraft(), alpha=[0.0, 0.1], beta=[0.0],
                         mach=[0.1], controls={"elevator": {"delta": [-0.1, 0.0, 0.1]}})
        build_aero_table("asb.vlm", example_aircraft(), alpha=[0.0, 0.1], beta=[0.0],
                         mach=[0.1])
    """,
}


def _run_and_list(body: str) -> list[str]:
    code = LISTER + textwrap.dedent(body) + "\nprint('\\n'.join(mapped()))\n"
    env = {**os.environ, "PYTHONPATH": str(ROOT / "python")}
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=ROOT,
                       env=env, timeout=300)
    assert r.returncode == 0, r.stderr[-2000:]
    return [ln for ln in r.stdout.splitlines() if ln.startswith("/")]


@pytest.mark.skipif(sys.platform not in ("darwin", "linux"), reason="lsof or /proc needed")
@pytest.mark.parametrize("path", sorted(WORKLOADS))
def test_no_gpl_incompatible_casadi_plugin_loaded(path):
    files = _run_and_list(WORKLOADS[path])
    names = [os.path.basename(f) for f in files]
    # the listing must be real: the interpreter's own library/extension modules are mapped
    assert any("python" in f.lower() for f in files), files[:20]
    bad = [n for n in names if FORBIDDEN.search(n)]
    assert not bad, f"{path}: GPL-incompatible CasADi plugins mapped: {bad}"
    casadi_like = [os.path.basename(f) for f in files
                   if "casadi" in os.path.basename(f).lower() or "/casadi/" in f]
    unreviewed = [n for n in casadi_like if not ALLOWED_CASADI.search(n)]
    assert not unreviewed, f"{path}: casadi libraries not on the reviewed allow-list: {unreviewed}"


@pytest.mark.skipif(sys.platform not in ("darwin", "linux"),
                    reason="lsof or /proc needed (the controls of the guard above)")
def test_listing_detects_casadi_core():
    """Non-vacuity: an aero path does map libcasadi, so the lister sees casadi libraries."""
    names = [os.path.basename(f) for f in _run_and_list(WORKLOADS["vlm_derivatives"])]
    assert any(re.match(r"libcasadi\.", n) for n in names), names


@pytest.mark.skipif(sys.platform not in ("darwin", "linux"),
                    reason="lsof or /proc needed (the controls of the guard above)")
def test_lister_would_catch_a_forbidden_plugin():
    """Positive control: force-load the Ipopt NLP plugin and check the guard pattern fires."""
    files = _run_and_list("""
        import casadi as ca
        x = ca.MX.sym("x")
        ca.nlpsol("s", "ipopt", {"x": x, "f": (x - 1) ** 2}, {"print_time": False,
                  "ipopt.print_level": 0})
    """)
    assert any(FORBIDDEN.search(os.path.basename(f)) for f in files)


def test_no_nlp_or_qp_usage_in_package():
    """Static guard: the AeroForge package never builds an Opti/nlpsol/qpsol problem."""
    pat = re.compile(r"\bOpti\s*\(|\bnlpsol\b|\bqpsol\b")
    hits = []
    for p in (ROOT / "python" / "aeroforge").rglob("*.py"):
        for i, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
            if pat.search(line):
                hits.append(f"{p.relative_to(ROOT)}:{i}: {line.strip()}")
    assert not hits, "\n".join(hits)
