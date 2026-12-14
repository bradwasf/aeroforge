"""SU2 8.6.0 SA on the NASA TMR NACA 0012 validation case, against published data.

Case (NASA Turbulence Modeling Resource 2DN00): NACA 0012 (TMR sharp-trailing-edge definition),
M 0.15, Re 6e6, fully turbulent, alpha 0, 10, 15 deg, on TMR's nested C-grids 225x65, 449x129,
897x257 (far field ~500 c), plus two Construct2D C-grids of the 449x129 size. SU2 runs SA
without the ft2 term (its default), nu_tilde_inf/nu = 3, no point-vortex far field.

The SU2 results are produced by ``validation/scripts/airfoil_cfd_tmr_validation.py`` (heavy:
about 5.5 hours of wall time on 4 MPI ranks) and committed in ``validation/results/airfoil-cfd-tmr.json``; the
fast tests below compare them with the references. The comparisons (grid-convergence
estimate, interpolation, Cp extraction) are computed here, independently of the code that ran
SU2. ``test_committed_225x65_case_reproduces`` (slow, needs the SU2 MPI build) re-runs one case.

References (files and hashes in validation/reference/tmr/PROVENANCE.json):
- TMR SA summary table, 7 codes on 897x257 (naca0012_val_sa.html): "max 1% difference in
  lift, 4% difference in drag".
- TMR numerical-analysis case (CFL3D, FUN3D, TAU, 7-level grid families, alpha 10 deg).
- Ladson, NASA TM-4074 (1988), Table IX, R = 5.95e6, No. 80 grit (benchmark case
  ``ladson1988.naca0012.m015.grit80``; TMR's transcription CLCD_Ladson_expdata.dat as a check).
- Gregory & O'Reilly, ARC R&M 3726 (1970), upper-surface Cp, Re 2.88e6, tripped, digitised by
  TMR ("only approximate"); CFL3D SA Cp on 897x257 as the comparator.

Tolerances (fixed before the runs; reasons in each test):
- code-to-code (7-code mean): cl 1 %, cd 4 %; alpha 0: |cl| <= 1e-4.
- grid convergence: Celik et al. (2008) GCI, r = 2, Fs = 1.25; reliable only if monotone and
  0.5 <= p <= 4, else Fs = 3 with p = 2.
- Ladson tripped: |dcl|/cl <= 3 % (alpha <= 10), |dcd|/cd <= 15 %
  (docs/design/airfoil-workspace.md section 7.2).
- Gregory Cp: RMS(SU2 - exp) <= max(1.25 RMS(CFL3D - exp), RMS(CFL3D - exp) + 0.02), x/c >= 0.01.
- Construct2D grid vs TMR grid of the same size: cl 1 %, cd 4 % (default and TMR-like
  leading/trailing-edge surface spacing).
"""

from __future__ import annotations

import gzip
import hashlib
import json
import math
import os
import re
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
REF = ROOT / "validation" / "reference" / "tmr"
RESULTS = ROOT / "validation" / "results" / "airfoil-cfd-tmr.json"
LADSON_CASE = ROOT / "validation" / "benchmarks" / "cases" / "ladson1988.naca0012.m015.grit80.json"
SCRIPT = ROOT / "validation" / "scripts" / "airfoil_cfd_tmr_validation.py"

ALPHAS = (0.0, 10.0, 15.0)
LEVELS = ("225x65", "449x129", "897x257")


def _res() -> dict:
    return json.loads(RESULTS.read_text())["cases"]


def _case(level: str, alpha: float) -> dict:
    return _res()[f"{level}:{alpha:g}"]


def _zones(text: str) -> dict[str, np.ndarray]:
    """Tecplot-style ASCII zones (``zone, t="..."`` headers; '#' and 'variables' skipped)."""
    out: dict[str, list[list[float]]] = {}
    name = None
    for line in text.splitlines():
        s = line.strip()
        if not s or s.startswith("#") or s.lower().startswith("variables"):
            continue
        if s.lower().startswith("zone"):
            name = re.search(r'[tT]\s*=\s*"([^"]*)"', s).group(1)
            out[name] = []
            continue
        out.setdefault(name or "", []).append([float(v) for v in s.split()])
    return {k: np.array(v) for k, v in out.items()}


def _ref_text(name: str) -> str:
    p = REF / name
    b = p.read_bytes()
    return (gzip.decompress(b) if p.suffix == ".gz" else b).decode()


def _seven_codes() -> dict:
    return json.loads((REF / "naca0012_val_sa_summary.json").read_text())


def _ladson_rows() -> np.ndarray:
    """Table IX, R = 5.95e6 rows as (alpha, cd, cl, cm, l/d)."""
    case = json.loads(LADSON_CASE.read_text())
    m = next(m for m in case["measurements"] if m["id"] == "table-IX.re-5.95e6")
    assert [c["quantity"] for c in m["columns"]][:3] == ["alpha", "cd", "cl"]
    return np.array(m["rows"], dtype=float)


def _interp_alpha(rows: np.ndarray, col: int, alpha: float) -> float:
    a = rows[:, 0]
    k = int(np.searchsorted(a, alpha))
    a0, a1 = a[k - 1], a[k]
    w = (alpha - a0) / (a1 - a0)
    return float((1 - w) * rows[k - 1, col] + w * rows[k, col])


# ----------------------------------------------------------------------------- provenance


def test_reference_files_match_their_recorded_hashes():
    prov = json.loads((REF / "PROVENANCE.json").read_text())
    for f in prov["files"]:
        p = REF / f["path"]
        b = p.read_bytes()
        if "sha256_uncompressed" in f:
            raw = gzip.decompress(b) if p.suffix == ".gz" else b
            assert hashlib.sha256(raw).hexdigest() == f["sha256_uncompressed"], f["path"]
        assert f["licence"] == "CC0-1.0", f["path"]


def test_ladson_table_ix_transcriptions_agree_except_one_digit_resolved_by_the_pdf():
    """Repository transcription of TM-4074 Table IX (R 5.95e6) vs TMR's independent one.

    All 17 rows must agree to the printed digit, except alpha 8.30 where TMR's file has
    cl .8873 and the repository has .8872; the primary PDF (NTRS 19880019495, Table IX,
    printed p. 19) prints .8872, so the repository value is the correct one.
    """
    tmr = _zones(_ref_text("CLCD_Ladson_expdata.dat"))["80 grit"]  # alpha, cl, cd
    db = _ladson_rows()
    assert tmr.shape == (17, 3) and db.shape[0] == 17
    diff = [
        (float(t[0]), q)
        for t, d in zip(tmr, db, strict=True)
        for q, a, b in (("alpha", t[0], d[0]), ("cl", t[1], d[2]), ("cd", t[2], d[1]))
        if a != b
    ]
    assert diff == [(8.30, "cl")]
    k = int(np.argmin(abs(db[:, 0] - 8.30)))
    assert db[k, 2] == 0.8872 and tmr[k, 1] == 0.8873


def test_results_use_the_build_smoke_test_configuration():
    """The validation runs use tests/test_cfd_builds.py SU2_CFG, changing only the angle, the
    mesh name and the output frequency/fields (numerics unchanged)."""
    sys.path.insert(0, str(ROOT / "tests"))
    sys.path.insert(0, str(SCRIPT.parent))
    import airfoil_cfd_tmr_validation as run
    import test_cfd_builds as smoke

    def keyed(cfg: str) -> dict[str, str]:
        return {
            ln.split("=", 1)[0].strip(): ln.split("=", 1)[1].strip()
            for ln in cfg.splitlines()
            if "=" in ln and not ln.startswith("%")
        }

    a, b = keyed(smoke.SU2_CFG), keyed(run.SU2_CFG)
    changed = {k for k in a.keys() | b.keys() if a.get(k) != b.get(k)}
    assert changed == {
        "AOA",
        "MESH_FILENAME",
        "OUTPUT_WRT_FREQ",
        "VOLUME_OUTPUT",
        "WRT_RESTART_COMPACT",
    }


_CAPPED = pytest.mark.xfail(
    strict=True,
    reason=(
        "897x257 at alpha 0 reached its 20 000-iteration cap without meeting the stopping rule: cd "
        "still varies by 2.7e-5 cd within the last 500 iterations (bound 1e-5 cd); its a-posteriori "
        "estimate (2.1e-6, 2.6e-4 cd) meets the usability conditions of every comparison, which "
        "test_iteration_error_is_small_against_the_grid_differences checks"
    ),
)


@pytest.mark.parametrize("level", LEVELS)
@pytest.mark.parametrize("alpha", [pytest.param(a, id=f"{a:g}") for a in ALPHAS])
def test_every_case_met_the_stopping_rule(level, alpha, request):
    if level == "897x257" and alpha == 0.0:
        request.applymarker(_CAPPED)
    """500-iteration window: range of cl <= 1e-6 max(|cl|, 0.1), of cd <= 1e-5 cd, each paired
    with an Aitken tail estimate within the same bound (10x tighter than the design section 7.1
    window, which accepted iteration errors of 2-6x its bound on these grids)."""
    c = _case(level, alpha)
    assert c["converged"] and c["stop_reason"] == "rule", (c["stop_reason"], c["final_window"])
    w = c["first_met"]
    assert w["bound_cl"] == pytest.approx(1e-6 * max(abs(c["cl"]), 0.1), rel=1e-3)
    assert w["bound_cd"] == pytest.approx(1e-5 * c["cd"], rel=1e-3)
    assert w["range_cl"] <= w["bound_cl"] and w["tail_cl"] <= w["bound_cl"]
    assert w["range_cd"] <= w["bound_cd"] and w["tail_cd"] <= w["bound_cd"]
    assert (
        c["grid_info"]["sha256"]
        == {
            "225x65": "20dfc96875b1d1a8377c2e64248b6ee42a1ecf525c50d822fb5f539d06d68d15",
            "449x129": "2e7d2feeb9832d3d16ed6867a3dc16d9e1ec045cf3d4a89ebfb506bcac9571d2",
            "897x257": "2588fe118978cfa52750d09cfd5d09822bb3bc281f840a580eb6b7faa151337e",
        }[level]
    )


def _iter_err(c: dict, q: str) -> float:
    """max(a-posteriori Aitken estimate over the last 3 x 1000 iterations, stopping bound);
    null (no contracting tail, estimate not formed) counts as infinite."""
    e = c[f"iter_error_{q}"]
    return max(math.inf if e is None else e, c["final_window"][f"bound_{q}"])


# ----------------------------------------------------------------------------- V1 code-to-code


@pytest.mark.parametrize("alpha", ALPHAS)
def test_su2_on_897x257_is_inside_the_tmr_seven_code_spread(alpha):
    """TMR: the seven SA codes agree to 'max 1% difference in lift, 4% difference in drag' on
    this grid; SU2 must be within 1 % (cl) / 4 % (cd) of the seven-code mean. alpha 0:
    |cl| <= 1e-4 (symmetric section)."""
    ref = _seven_codes()
    k = ref["alpha_deg"].index(int(alpha))
    c = _case("897x257", alpha)
    cd7 = np.mean([v["cd"][k] for v in ref["codes"].values()])
    assert abs(c["cd"] - cd7) / cd7 <= 0.04, (c["cd"], cd7)
    if alpha == 0.0:
        assert abs(c["cl"]) <= 1e-4
    else:
        cl7 = np.mean([v["cl"][k] for v in ref["codes"].values()])
        assert abs(c["cl"] - cl7) / cl7 <= 0.01, (c["cl"], cl7)


# ----------------------------------------------------------------------------- V2 grid study


def gci(f3: float, f2: float, f1: float, r: float = 2.0) -> dict:
    """Celik et al. (2008) three-grid procedure; f1 finest. Reliable iff monotone and
    0.5 <= p <= 4; otherwise Fs = 3 with the formal order p = 2 (conservative estimate)."""
    e32, e21 = f3 - f2, f2 - f1
    mono = e21 != 0 and e32 / e21 > 0
    p = math.log(abs(e32 / e21)) / math.log(r) if mono else float("nan")
    reliable = bool(mono and 0.5 <= p <= 4.0)
    pe, fs = (p, 1.25) if reliable else (2.0, 3.0)
    f_re = f1 + (f1 - f2) / (r**pe - 1)
    g = fs * abs(f1 - f2) / (r**pe - 1) / abs(f1)
    return {"p": p, "reliable": reliable, "f_re": f_re, "gci": g, "eps21": e21, "eps32": e32}


def _triplet(alpha: float, q: str) -> tuple[float, float, float]:
    return tuple(_case(lv, alpha)[q] for lv in LEVELS)  # type: ignore[return-value]


@pytest.mark.parametrize("alpha", ALPHAS)
def test_iteration_error_is_small_against_the_grid_differences(alpha):
    """A triplet is usable only if every level's iteration error is <= |eps21|/10."""
    for q in ("cl", "cd") if alpha else ("cd",):
        f = _triplet(alpha, q)
        err = max(_iter_err(_case(lv, alpha), q) for lv in LEVELS)
        assert 10 * err <= abs(f[1] - f[2]), (q, f, err)


def _tmr_numerics_finest() -> dict[str, tuple[float, float]]:
    """(reference, u_ref) at alpha 10: mean of the finest Family-I values of CFL3D, FUN3D, TAU;
    u_ref = half their range + |FUN3D Family I - Family II| at the finest level."""
    vals: dict[str, dict[str, np.ndarray]] = {}
    for code in ("cfl3d", "fun3d", "tau"):
        z = _zones(_ref_text(f"{code}_results_sa_nopv_withN.dat"))
        vals[code] = {k: v for k, v in z.items()}
    fam1 = []
    for zs in vals.values():
        name = next(k for k in zs if "Family I," in k)
        a = zs[name]
        fam1.append(a[np.argmax(a[:, 0])])  # finest = largest N
    cols = {"cl": 2, "cd": 3}
    fun = vals["fun3d"]
    f1 = next(v for k, v in fun.items() if "Family I," in k)
    f2 = next(v for k, v in fun.items() if "Family II," in k)
    out = {}
    for q, c in cols.items():
        x = np.array([r[c] for r in fam1])
        fam = abs(f1[np.argmax(f1[:, 0]), c] - f2[np.argmax(f2[:, 0]), c])
        out[q] = (float(x.mean()), float(np.ptp(x) / 2 + fam))
    return out


@pytest.mark.parametrize(
    "q",
    [
        pytest.param(
            "cl",
            marks=pytest.mark.xfail(
                strict=True,
                reason=(
                    "pre-registered check failed: the 225/449/897 cl triplet is not in the asymptotic range "
                    "(p = 5.3, Fs = 3 with p = 2 used) and SU2's extrapolated cl 1.09682 lies 0.54 % above "
                    "the TMR finest-grid (14.7M nodes) CFL3D/FUN3D/TAU mean 1.09092, outside GCI + u_ref "
                    "(0.23 %). TMR's own codes lose ~0.7 % cl between 230k and 14.7M nodes, so 897x257 cl is "
                    "pre-asymptotic and three nested levels up to it cannot bound the cl discretisation error"
                ),
            ),
        ),
        "cd",
    ],
)
def test_grid_converged_su2_agrees_with_tmr_grid_converged_codes_at_10_deg(q):
    """|f_RE - ref| <= GCI_fine |f_897| + u_ref, ref from TMR's finest (14.7M-node) grids."""
    g = gci(*_triplet(10.0, q))
    ref, u = _tmr_numerics_finest()[q]
    f1 = _case("897x257", 10.0)[q]
    assert abs(g["f_re"] - ref) <= g["gci"] * abs(f1) + u, (g, ref, u)


# ----------------------------------------------------------------------------- V3 Ladson


@pytest.mark.parametrize("alpha", [0.0, 10.0])
def test_su2_drag_vs_ladson_tripped_within_design_bound(alpha):
    """Design section 7.2: SU2 RANS vs Ladson tripped, |dcd|/cd <= 15 %. Ladson values
    interpolated linearly in alpha between the bracketing Table IX rows."""
    c = _case("897x257", alpha)
    cd_e = _interp_alpha(_ladson_rows(), 1, alpha)
    assert abs(c["cd"] - cd_e) / cd_e <= 0.15, (c["cd"], cd_e)


@pytest.mark.xfail(
    strict=True,
    reason=(
        "pre-registered check failed: SU2 SA cl at alpha 10 (1.0967) is 3.60 % above Ladson's "
        "tripped Table IX value interpolated to 10 deg (1.0586); bound 3 %. CFL3D SA on the same "
        "grid is 3.05 % above, so this is SA model-form / experiment (wall corrections ~2 %), "
        "not an SU2-specific error; SU2 is within 0.29 % of the TMR seven-code mean"
    ),
)
def test_su2_lift_vs_ladson_tripped_within_design_bound_at_10_deg():
    """Design section 7.2: |dcl|/cl <= 3 % for alpha <= 10 (alpha 0 not assessed: cl_exp ~ 0)."""
    c = _case("897x257", 10.0)
    cl_e = _interp_alpha(_ladson_rows(), 2, 10.0)
    assert abs(c["cl"] - cl_e) / cl_e <= 0.03, (c["cl"], cl_e)


# ----------------------------------------------------------------------------- V4 Cp


def _upper(xs: np.ndarray, ys: np.ndarray, cp: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    m = ys >= 0.0
    o = np.argsort(xs[m])
    return xs[m][o], cp[m][o]


def _cfl3d_cp(alpha: float) -> tuple[tuple[np.ndarray, np.ndarray], tuple[np.ndarray, np.ndarray]]:
    """CFL3D Cp split at the leading edge; the upper surface is the half with the lower Cp
    minimum (alpha > 0) — at alpha 0 both halves are equivalent."""
    a = _zones(_ref_text("n0012cp_cfl3d_sa.dat.gz"))[f"alpha={alpha:g}"]
    k = int(np.argmin(a[:, 0]))
    h1, h2 = a[: k + 1], a[k:]
    up, lo = (h1, h2) if h1[:, 1].min() <= h2[:, 1].min() else (h2, h1)
    srt = lambda h: (h[np.argsort(h[:, 0]), 0], h[np.argsort(h[:, 0]), 1])  # noqa: E731
    return srt(up), srt(lo)


def _su2_surface(alpha: float):
    s = _case("897x257", alpha)["surface"]
    x, y, cp = (np.array(s[k]) for k in ("x", "y", "cp"))
    up = _upper(x, y, cp)
    lo_m = y <= 0.0
    o = np.argsort(x[lo_m])
    return up, (x[lo_m][o], cp[lo_m][o])


@pytest.mark.parametrize("alpha", ALPHAS)
def test_su2_cp_matches_gregory_as_well_as_cfl3d_does(alpha):
    """Gregory & O'Reilly (digitised, approximate, Re 2.88e6): the experiment carries no stated
    uncertainty, so the bound is relative to an established code on the same grid:
    RMS_SU2 <= max(1.25 RMS_CFL3D, RMS_CFL3D + 0.02) over x/c >= 0.01."""
    g = _zones(_ref_text("CP_Gregory_expdata.dat"))[f"alpha={alpha:g}"]
    g = g[(g[:, 0] >= 0.01) & (g[:, 0] <= 1.0)]
    (xs, cs), _ = _su2_surface(alpha)
    (xc, cc), _ = _cfl3d_cp(alpha)
    rms_s = float(np.sqrt(np.mean((np.interp(g[:, 0], xs, cs) - g[:, 1]) ** 2)))
    rms_c = float(np.sqrt(np.mean((np.interp(g[:, 0], xc, cc) - g[:, 1]) ** 2)))
    assert rms_s <= max(1.25 * rms_c, rms_c + 0.02), (rms_s, rms_c)


@pytest.mark.parametrize("alpha", ALPHAS)
def test_su2_cp_matches_cfl3d_on_the_same_grid(alpha):
    """Both surfaces, 0.01 <= x/c <= 0.99 (TMR: results very near the TE have high numerical
    error): max |dCp| <= 0.05 + 0.02 |Cp_min|."""
    su_up, su_lo = _su2_surface(alpha)
    cf_up, cf_lo = _cfl3d_cp(alpha)
    cpmin = min(cf_up[1].min(), cf_lo[1].min())
    worst = 0.0
    for (xs, cs), (xc, cc) in ((su_up, cf_up), (su_lo, cf_lo)):
        m = (xc >= 0.01) & (xc <= 0.99)
        worst = max(worst, float(np.max(abs(np.interp(xc[m], xs, cs) - cc[m]))))
    assert worst <= 0.05 + 0.02 * abs(cpmin), (worst, cpmin)


# ----------------------------------------------------------------------------- C1 Construct2D


def _usable(c: dict, q: str, compared: float) -> bool:
    """A case is usable for a comparison if it met the stopping rule, or if it hit its cap and
    the a-posteriori iteration error is <= 1/10 of the compared quantity."""
    if c["converged"] and c["stop_reason"] == "rule":
        return True
    return c["stop_reason"] == "cap" and _iter_err(c, q) <= compared / 10


def _construct2d_vs_tmr_grid(level: str) -> None:
    c = _case(level, 10.0)
    t = _case("449x129", 10.0)
    gi = c["grid_info"]
    assert gi["ni"] == 449 and gi["nj"] == 129 and gi["min_cell_area"] > 0
    assert gi["wake_cut_max_gap"] <= 1e-9 and gi["farfield_radius_min_max"][0] >= 400
    for q, tol in (("cl", 0.01), ("cd", 0.04)):
        assert _usable(c, q, tol * t[q]), (q, c["stop_reason"], c[f"iter_error_{q}"])
        assert abs(c[q] - t[q]) / t[q] <= tol, (q, c[q], t[q])


@pytest.mark.xfail(
    strict=True,
    reason=(
        "pre-registered check failed: with Construct2D's default surface spacing (LE 4.0e-3 c, "
        "TE 5.3e-3 c; TMR 449x129 has 2.06e-4 / 2.05e-3 c) SU2 at alpha 10 gives cl -1.8 % and "
        "cd +29 % against the TMR grid of the same size (bands 1 % / 4 %); iteration error "
        "1.4e-5 in cl, so this is grid error. LE/TE spacing must be set explicitly."
    ),
)
def test_construct2d_default_spacing_grid_matches_the_tmr_grid_result():
    """Construct2D C-grid, 449x129 nodes, far field 500 c, y+ 0.5 at Re 6e6, default LE/TE
    spacing, vs the TMR 449x129 grid at alpha 10: cl within 1 %, cd within 4 % (TMR
    seven-code spread)."""
    _construct2d_vs_tmr_grid("c2d449x129")


def test_construct2d_grid_with_tmr_surface_spacing_matches_the_tmr_grid_result():
    """As above with lesp = 2.06e-4, tesp = 2.05e-3 (the TMR 449x129 wall spacing)."""
    _construct2d_vs_tmr_grid("c2dsp449x129")


# ----------------------------------------------------------------------------- reproduction


@pytest.mark.slow
def test_committed_225x65_case_reproduces(tmp_path):
    """Re-run 225x65 at alpha 10 with 2 MPI ranks (a few minutes). The committed case used 4
    ranks; block-ILU per rank changes the linear-solver path only, so the converged forces must
    agree within 5x the stopping bounds (5e-5 cl, 5e-4 cd, relative)."""
    sys.path.insert(0, str(ROOT / "tests"))
    from cfd_support import MPIRUN, SU2_MPI

    if not (SU2_MPI.is_file() and MPIRUN.is_file()):
        pytest.skip("SU2 MPI variant not built: run scripts/build_su2.sh --variant mpi")
    grids = Path(os.environ.get("AEROFORGE_TMR_GRIDS", ""))
    if not (grids / "n0012_225-65.su2").is_file():
        pytest.skip(
            "set AEROFORGE_TMR_GRIDS to a directory holding the SU2 TestCases "
            "n0012_225-65.su2 (fetch: the script's --fetch option)"
        )
    sys.path.insert(0, str(SCRIPT.parent))
    import airfoil_cfd_tmr_validation as run

    r = run.run_case("225x65", 10.0, grids, tmp_path, ranks=2, fetch=False)
    ref = _case("225x65", 10.0)
    assert r["converged"]
    assert abs(r["cl"] - ref["cl"]) <= 5e-5 * ref["cl"]
    assert abs(r["cd"] - ref["cd"]) <= 5e-4 * ref["cd"]
