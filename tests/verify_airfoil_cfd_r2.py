"""Round-2 independent verification of the T22-05 CFD fix round (PR #37, feat/airfoil-cfd d29f69a).

Verifier-owned tests for `validation/reports/airfoil-cfd-verification.md`, Round 2 (Parts C/D).
Defects found in round 2 are strict xfails named R2-<n>. They fail loudly (XPASS -> error) once
the defect is fixed, so the marker must then be removed. Tests that need a built artefact skip,
with a reason that names the build script, when it is absent; they never pass vacuously.
"""

from __future__ import annotations

import re
import subprocess

import numpy as np
import pytest
from cfd_support import (
    CONSTRUCT2D,
    ROOT,
    SU2_SERIAL,
    naca4_coordinates,
    read_history,
    read_plot3d_2d_unformatted_ascii,
)
from test_cfd_builds import CD_STAT_REL, CL_STAT_REL, STAT_WINDOW, SU2_CFG, _su2_case

MODULE_DOC = ROOT / "docs/modules/airfoil-cfd-builds.md"
R1_TESTS = ROOT / "tests/verify_airfoil_cfd_builds.py"


def _window_met(cl: np.ndarray, cd: np.ndarray, n: int) -> bool:
    """The branch's stationarity rule (test_cfd_builds._assert_probe_reference_and_converged)
    evaluated at row ``n``: (max - min) over the last STAT_WINDOW rows."""
    w = slice(n - STAT_WINDOW + 1, n + 1)
    return bool(np.ptp(cl[w]) <= CL_STAT_REL * abs(cl[n]) and np.ptp(cd[w]) <= CD_STAT_REL * cd[n])


# ----------------------------------------------------------------------------- D2 stopping rule

@pytest.mark.xfail(strict=True, reason=(
    "R2-1 (minor, for T22-09): the D2 rule bounds the force *rate* over 500 iterations, not the "
    "remaining iteration error. A geometric approach with time constant tau is accepted with a "
    "remaining error of ~ window_bound * tau / 500 (report Round 2, D2)."))
def test_stationarity_rule_bounds_the_remaining_iteration_error():
    # Synthetic, analytic history: cl(n) = c_inf + A exp(-n / tau), cd likewise. tau = 10 000
    # iterations is a slow but realistic decay (the clipped-SA 113x33 tail decays with
    # tau ~ 6 000; measured, report D2). At the first row where the rule is met, the remaining
    # error must be within the rule's own bound for the rule to be an error bound.
    tau, n = 10_000.0, np.arange(60_000)
    cl_inf, cd_inf = 1.0967, 0.012569
    cl = cl_inf + 0.02 * np.exp(-n / tau)
    cd = cd_inf + 2e-3 * np.exp(-n / tau)
    first = next(k for k in range(STAT_WINDOW, len(n)) if _window_met(cl, cd, k))
    assert abs(cl[first] - cl_inf) <= CL_STAT_REL * cl_inf, (first, cl[first] - cl_inf)
    assert abs(cd[first] - cd_inf) <= CD_STAT_REL * cd_inf, (first, cd[first] - cd_inf)


@pytest.mark.slow
@pytest.mark.skipif(not SU2_SERIAL.is_file(), reason="SU2 serial absent: run scripts/build_su2.sh")
@pytest.mark.xfail(strict=True, reason=(
    "R2-2 (minor, claims): report §3.4 says the SA stall leaves the forces 'unaffected at the "
    "1e-6 level'. They are *stationary* at that level, but the clipped state is not a solution of "
    "the discrete SA equations at 133 points: SA-neg (no clip) converges to machine zero in ~600 "
    "iterations at cl 2.3e-4 lower (report Round 2, D2)."))
def test_clipped_sa_forces_agree_with_unclipped_sa_neg_at_the_stationarity_level(tmp_path):
    # Same case as the smoke test, with SA-neg (SA_OPTIONS NEGATIVE; SU2 requires EXPERIMENTAL
    # to combine it with its default noft2 variant). SA-neg differs from SA only where nu_tilde
    # < 0, i.e. exactly where SA clips. Reference: the clipped-SA probe history at 5 000
    # iterations (cl 1.005132282, cd 0.03608808199; test_cfd_builds / report §3.2). Tolerance:
    # the D2 stationarity bounds, which the report says the clip does not exceed.
    case = _su2_case(tmp_path, 3000)
    cfg = (case / "run.cfg").read_text() + "SA_OPTIONS= NEGATIVE, EXPERIMENTAL\n"
    (case / "run.cfg").write_text(cfg)
    r = subprocess.run([str(SU2_SERIAL), "run.cfg"], cwd=case, capture_output=True, text=True,
                       timeout=600)
    assert r.returncode == 0, r.stdout[-2000:]
    last = read_history(case / "history.csv")[-1]
    assert last["rms[nu]"] <= -12.0  # no stall without the clip (measured -17.4)
    assert abs(last["CL"] - 1.005132282) <= CL_STAT_REL * 1.005132282, last["CL"]
    assert abs(last["CD"] - 0.03608808199) <= CD_STAT_REL * 0.03608808199, last["CD"]


# ----------------------------------------------------------------------------- D10 far field

@pytest.mark.skipif(not CONSTRUCT2D.is_file(),
                    reason="construct2d absent: run scripts/build_construct2d.sh")
@pytest.mark.parametrize("radi", [8.0, 25.0, 50.0])
def test_construct2d_far_field_ratio_holds_away_from_the_default_radius(tmp_path, radi):
    # D10 judgement check: the 0.75..1.2 RADI band of test_construct2d_generates_default_o_grid
    # was set at RADI 15 only, with 0.81-0.90 known. If it reflects the hyperbolic march (cell
    # budget sized for 1.2 RADI along the normals, src/hyperbolic_surface_grid.f90) rather than
    # one tuned point, it holds at other radii. Measured here: 0.78-0.96 for RADI 8-50 on NACA
    # 2412 and 0012 (report Round 2, C8). Settings through grid_options.in (src/menu.f90 reads
    # the SOPT, VOPT and OOPT namelists).
    xy = naca4_coordinates(0.02, 0.4, 0.12, 100)
    (tmp_path / "a.dat").write_text("NACA 2412\n" + "\n".join(f"{a:.8f} {b:.8f}" for a, b in xy)
                                    + "\n")
    (tmp_path / "grid_options.in").write_text(f"&SOPT\n radi = {radi}d0\n/\n&VOPT\n/\n&OOPT\n/\n")
    r = subprocess.run([str(CONSTRUCT2D), "a.dat"], input="GRID\nSMTH\nQUIT\n", cwd=tmp_path,
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stdout[-2000:]
    assert "Reading settings from user-supplied file grid_options.in" in r.stdout
    x, y = read_plot3d_2d_unformatted_ascii(tmp_path / "a.p3d")
    rf = np.hypot(x[-1] - 0.5, y[-1])
    assert 0.75 * radi <= rf.min() and rf.max() <= 1.2 * radi, (rf.min() / radi, rf.max() / radi)


# ----------------------------------------------------------------------------- D5/D7 vs D-045

# D-045 (owner decision, 2026-12-10, local DECISIONS.md): the supported OS minimum is the
# maximum *measured* floor of the shipped payloads; at the decision the solver builds measured
# macOS 26.0 and glibc 2.38, and older systems are accepted as unsupported. A macOS deployment
# target of 26.0 is therefore the conformant D5 fix (measured here: construct2d built with
# MACOSX_DEPLOYMENT_TARGET=26.0 gives minos 26.0 with no linker warnings).
D045_MACOS_FLOOR = (26, 0)


@pytest.mark.xfail(strict=True, reason=(
    "R2-3 (minor): the round-1 D5 strict xfail asserts minos <= 14.0, so a D-045-conformant fix "
    "(deployment target 26.0) still fails it and stays 'xfailed': the test cannot detect the "
    "fix. Its threshold must follow the D-045 platform policy (report Round 2, C10)."))
def test_d5_check_accepts_the_d045_floor():
    src = R1_TESTS.read_text()
    m = re.search(r"assert _macos_minos\(binary\) <= \((\d+), (\d+)\)", src)
    assert m, "D5 threshold not found"
    assert (int(m.group(1)), int(m.group(2))) >= D045_MACOS_FLOOR


@pytest.mark.xfail(strict=True, reason=(
    "R2-4 (minor): module doc §4 still lists D7 (glibc 2.38, excluding Ubuntu 22.04, Debian 12, "
    "RHEL 9) as a release blocker without reference to D-045, which accepts exactly that floor "
    "as the measured minimum (report Round 2, C10)."))
def test_module_doc_platform_blockers_follow_d045():
    sec4 = MODULE_DOC.read_text().split("## 4. Platforms", 1)[1].split("\n## 5", 1)[0]
    assert "D-045" in sec4


def test_su2_cfg_is_the_case_these_checks_assume():
    # Guard for the tests above: they reuse the smoke-test configuration unchanged.
    assert "KIND_TURB_MODEL= SA" in SU2_CFG and "SA_OPTIONS" not in SU2_CFG
    assert (STAT_WINDOW, CL_STAT_REL, CD_STAT_REL) == (500, 1e-5, 1e-4)
