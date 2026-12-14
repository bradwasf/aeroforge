"""SU2 8.6.0 SA on the NASA TMR NACA 0012 validation case, against published data.

Case (NASA Turbulence Modeling Resource 2DN00): NACA 0012 (TMR sharp-trailing-edge definition),
M 0.15, Re 6e6, fully turbulent, alpha 0, 10, 15 deg, on TMR's nested C-grids 225x65, 449x129,
897x257 (far field ~500 c), plus two Construct2D C-grids of the 449x129 size. SU2 runs SA
without the ft2 term (its default), nu_tilde_inf/nu = 3, no point-vortex far field.

The SU2 results are produced by ``validation/scripts/airfoil_cfd_tmr_validation.py`` (heavy:
about 5.5 hours of wall time on 4 MPI ranks) and committed in
``validation/results/airfoil-cfd-tmr.json``, with each case's CL/CD convergence history in
``validation/results/airfoil-cfd-tmr-histories/``. The fast tests below recompute every
convergence record and quoted force from those histories, then compare the forces with the
references. The comparisons (grid-convergence estimate, interpolation, Cp extraction) are
computed here, independently of the code that ran SU2. ``test_committed_225x65_case_reproduces``
(slow, needs the SU2 MPI build) re-runs one case.

References (files and hashes in validation/reference/tmr/PROVENANCE.json):
- TMR SA summary table, 7 codes on 897x257 (naca0012_val_sa.html): "max 1% difference in
  lift, 4% difference in drag".
- TMR numerical-analysis case (CFL3D, FUN3D, TAU, 7-level grid families, alpha 10 deg).
- Ladson, NASA TM-4074 (1988), Table IX, R = 5.95e6, No. 80 grit (benchmark case
  ``ladson1988.naca0012.m015.grit80``; TMR's transcription CLCD_Ladson_expdata.dat as a check).
- Gregory & O'Reilly, ARC R&M 3726 (1970), upper-surface Cp, Re 2.88e6, tripped, digitised by
  TMR ("only approximate"); CFL3D SA Cp on 897x257 as the comparator.

Tolerances (reasons in each test). All were fixed before the runs except the Construct2D grid
with TMR-like leading/trailing-edge spacing, which was added (same tolerance) after the
default-spacing grid failed:
- code-to-code (7-code mean): cl 1 %, cd 4 %; alpha 0: |cl| <= 1e-4.
- grid convergence: Celik et al. (2008) GCI, r = 2, Fs = 1.25; reliable only if monotone and
  0.5 <= p <= 4, else Fs = 3 with p = 2.
- Ladson tripped: |dcl|/cl <= 3 % (alpha <= 10), |dcd|/cd <= 15 %
  (docs/design/airfoil-workspace.md section 7.2).
- Gregory Cp: RMS(SU2 - exp) <= max(1.25 RMS(CFL3D - exp), RMS(CFL3D - exp) + 0.02), x/c >= 0.01.
- Construct2D grid vs TMR grid of the same size: cl 1 %, cd 4 %.
- Iteration error: a run that hit its cap, or whose quoted state no longer satisfies the
  stopping rule, is used in a comparison only if max(a-posteriori estimate, stopping bound) is
  at most 1/10 of the compared quantity.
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
HISTORIES = ROOT / "validation" / "results" / "airfoil-cfd-tmr-histories"
LADSON_CASE = ROOT / "validation" / "benchmarks" / "cases" / "ladson1988.naca0012.m015.grit80.json"
SCRIPT = ROOT / "validation" / "scripts" / "airfoil_cfd_tmr_validation.py"

ALPHAS = (0.0, 10.0, 15.0)
LEVELS = ("225x65", "449x129", "897x257")
CASES = (
    *(f"{lv}:{a:g}" for lv in LEVELS for a in ALPHAS),
    "c2d449x129:10",
    "c2dsp449x129:10",
)

# stopping rule: last 500 rows, checked every 100 rows; bounds relative to the current value
WINDOW, CHECK_EVERY, STOP_AFTER, MIN_CONTINUE, TAIL_BLOCK = 500, 100, 200, 3000, 1000
CL_BOUND, CD_BOUND = 1e-6, 1e-5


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


def _check_hashes(directory: Path, prov: dict) -> None:
    """Every entry must carry the sha256 of the file bytes (and of the decompressed bytes if
    recorded); every file in the directory must have an entry."""
    listed = {f["path"] for f in prov["files"]}
    present = {p.name for p in directory.iterdir() if p.name != "PROVENANCE.json"}
    assert listed == present
    for f in prov["files"]:
        b = (directory / f["path"]).read_bytes()
        assert hashlib.sha256(b).hexdigest() == f["sha256"], f["path"]
        if "sha256_uncompressed" in f:
            raw = gzip.decompress(b) if f["path"].endswith(".gz") else b
            assert hashlib.sha256(raw).hexdigest() == f["sha256_uncompressed"], f["path"]


def test_reference_files_match_their_recorded_hashes():
    prov = json.loads((REF / "PROVENANCE.json").read_text())
    _check_hashes(REF, prov)
    for f in prov["files"]:
        assert f["licence"] == "CC0-1.0", f["path"]


def test_histories_match_their_recorded_hashes():
    prov = json.loads((HISTORIES / "PROVENANCE.json").read_text())
    _check_hashes(HISTORIES, prov)
    assert {f["case"] for f in prov["files"]} == set(_res()) == set(CASES)
    for f in prov["files"]:
        assert f["path"] == f["case"].replace(":", "_a") + ".csv.gz"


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


# ----------------------------------------------------------------------------- convergence


def _history(key: str) -> dict[str, np.ndarray]:
    """Merged history of a case: Inner_Iter, part, CL, CD (as SU2 printed them)."""
    text = gzip.decompress((HISTORIES / (key.replace(":", "_a") + ".csv.gz")).read_bytes())
    lines = text.decode().splitlines()
    assert lines[0] == "Inner_Iter,part,CL,CD"
    a = np.array([[float(v) for v in ln.split(",")] for ln in lines[1:]])
    return {"it": a[:, 0], "part": a[:, 1], "cl": a[:, 2], "cd": a[:, 3]}


def _window_trend(v: np.ndarray, bound: float) -> float:
    """|v[-1] - limit| from three consecutive block means of the window (len // 3 rows each):
    differences below 1 % of the bound are no trend (|v[-1] - m2|); ratio r = d2/d1 >= 0.95
    is non-contracting (inf); r <= 0 alternates (|v[-1] - m2|); else geometric limit."""
    n = len(v) // 3
    m0, m1, m2 = (float(np.mean(v[k * n : (k + 1) * n])) for k in range(3))
    d1, d2 = m1 - m0, m2 - m1
    if max(abs(d1), abs(d2)) <= 0.01 * bound:
        return abs(float(v[-1]) - m2)
    if d1 == 0.0:
        return math.inf
    r = d2 / d1
    if r >= 0.95:
        return math.inf
    if r <= 0.0:
        return abs(float(v[-1]) - m2)
    return abs(float(v[-1]) - (m2 + d2 * r / (1.0 - r)))


def _rule_at(h: dict[str, np.ndarray], end: int) -> dict:
    """Stopping rule on rows [end - 500, end)."""
    cl, cd = h["cl"][end - WINDOW : end], h["cd"][end - WINDOW : end]
    bl = CL_BOUND * max(abs(float(cl[-1])), 0.1)
    bd = CD_BOUND * abs(float(cd[-1]))
    r = {
        "iter": int(h["it"][end - 1]),
        "range_cl": float(np.ptp(cl)),
        "range_cd": float(np.ptp(cd)),
        "bound_cl": bl,
        "bound_cd": bd,
        "tail_cl": _window_trend(cl, bl),
        "tail_cd": _window_trend(cd, bd),
    }
    r["met"] = all(
        r[f"{m}_{q}"] <= r[f"bound_{q}"] for m in ("range", "tail") for q in ("cl", "cd")
    )
    return r


def _posterior(v: np.ndarray, k: int, bound: float) -> float:
    """|v[k] - limit|, limit from three 1000-row block means ending at the last row; inf if the
    differences do not contract (0 < r < 0.95); below 1e-3 bound: |v[k] - m2| + |d2|."""
    if len(v) < 3 * TAIL_BLOCK:
        return math.inf
    t = v[-3 * TAIL_BLOCK :]
    m0, m1, m2 = (float(np.mean(t[i * TAIL_BLOCK : (i + 1) * TAIL_BLOCK])) for i in range(3))
    d1, d2 = m1 - m0, m2 - m1
    if max(abs(d1), abs(d2)) <= 1e-3 * bound:
        return abs(float(v[k]) - m2) + abs(d2)
    if d1 == 0.0 or not (0.0 < d2 / d1 < 0.95):
        return math.inf
    r = d2 / d1
    return abs(float(v[k]) - (m2 + d2 * r / (1.0 - r)))


def _same(stored, mine) -> bool:
    """Stored JSON value equals a recomputed one (null = inf; floats to 1e-12 relative)."""
    if isinstance(mine, float) and math.isinf(mine):
        return stored is None
    if isinstance(mine, bool) or isinstance(mine, int):
        return stored == mine
    return stored is not None and (stored == mine or math.isclose(stored, mine, rel_tol=1e-12))


def _same_window(stored: dict | None, mine: dict | None) -> None:
    assert (stored is None) == (mine is None)
    if mine is not None:
        assert set(stored) == set(mine)
        bad = {k: (stored[k], mine[k]) for k in mine if not _same(stored[k], mine[k])}
        assert not bad, bad


@pytest.mark.parametrize("key", CASES)
def test_stored_convergence_record_is_recomputed_from_the_history(key):
    """Every number of a case record that the comparisons use comes out of its committed
    history: iteration count, quoted iteration and forces, the stopping-rule windows
    (first_met, final_window, quoted_window) and the a-posteriori iteration-error estimates.

    first_met: first check (every 100 rows) at iteration >= min_iter where the rule holds;
    min_iter = 0, or for a continued run the first iteration of its last part + 3000.
    """
    c, h = _res()[key], _history(key)
    n = len(h["it"])
    assert np.array_equal(h["it"], np.arange(n)) and c["iterations"] == n
    q = (n // 100) * 100 - 1  # last surface write: (iteration + 1) % 100 == 0
    assert c["quoted_iteration"] == q
    assert c["cl"] == h["cl"][q] and c["cd"] == h["cd"][q]
    last = h["part"] == h["part"][-1]
    min_iter = 0 if h["part"][-1] == 0 else int(h["it"][np.argmax(last)]) + MIN_CONTINUE
    assert c["min_iter"] == min_iter
    final = _rule_at(h, n)
    _same_window(c["final_window"], final)
    _same_window(c["quoted_window"], _rule_at(h, q + 1))
    first = next(
        (
            r
            for end in range(WINDOW, n + 1, CHECK_EVERY)
            if h["it"][end - 1] >= min_iter and (r := _rule_at(h, end))["met"]
        ),
        None,
    )
    _same_window(c["first_met"], first)
    assert c["converged"] == (first is not None)
    for qn in ("cl", "cd"):
        e = _posterior(h[qn], q, final[f"bound_{qn}"])
        assert _same(c[f"iter_error_{qn}"], e), (qn, c[f"iter_error_{qn}"], e)


_CAPPED = pytest.mark.xfail(
    strict=True,
    reason=(
        "897x257 at alpha 0 reached its 20 000-iteration cap without meeting the stopping rule: "
        "cd still varies by 2.7e-5 cd within the last 500 iterations (bound 1e-5 cd). Its "
        "a-posteriori cd estimate (2.1e-6) assumes the last 1000-iteration block ratio 0.82, "
        "which is rising; at 0.95 it would be 9.4e-6, above |eps21|/10 = 9.2e-6"
    ),
)


@pytest.mark.parametrize("level", LEVELS)
@pytest.mark.parametrize("alpha", [pytest.param(a, id=f"{a:g}") for a in ALPHAS])
def test_every_case_met_the_stopping_rule(level, alpha, request):
    """500-iteration window: range of cl <= 1e-6 max(|cl|, 0.1), of cd <= 1e-5 cd, each paired
    with an Aitken trend estimate within the same bound (10x tighter than the design section
    7.1 window, which accepted iteration errors of 2-6x its bound on these grids). The run
    must have ended at least 200 iterations after the rule held (first_met is recomputed from
    the history by test_stored_convergence_record_is_recomputed_from_the_history)."""
    if level == "897x257" and alpha == 0.0:
        request.applymarker(_CAPPED)
    c = _case(level, alpha)
    assert c["converged"] and c["stop_reason"] == "rule", (c["stop_reason"], c["final_window"])
    w = c["first_met"]
    assert w["met"] and w["iter"] >= c["min_iter"]
    assert c["iterations"] - 1 >= w["iter"] + STOP_AFTER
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


def _usable(c: dict, q: str, compared: float) -> bool:
    """Usable in a comparison: stopped by the rule with the quoted state still satisfying it;
    otherwise (capped, or the rule no longer holds at the quoted state) only if the iteration
    error is <= 1/10 of the compared quantity."""
    if c["stop_reason"] == "rule" and c["quoted_window"]["met"]:
        return True
    if c["stop_reason"] not in ("rule", "cap"):
        return False
    return _iter_err(c, q) <= compared / 10


# ----------------------------------------------------------------------------- code-to-code


_ALPHA0_CL_NOT_USABLE = pytest.mark.xfail(
    strict=True,
    reason=(
        "897x257 at alpha 0 is capped and its cl drifts without contracting (block ratio 1.11, "
        "about 5e-10 per 1000 iterations at cl -3.6e-6), so no iteration-error estimate is formed "
        "and the case is not usable for the |cl| <= 1e-4 symmetry check (needs an estimate "
        "<= 1e-5)"
    ),
)


@pytest.mark.parametrize(
    ("alpha", "q"),
    [
        pytest.param(0.0, "cl", id="0-cl", marks=_ALPHA0_CL_NOT_USABLE),
        pytest.param(0.0, "cd", id="0-cd"),
        pytest.param(10.0, "cl", id="10-cl"),
        pytest.param(10.0, "cd", id="10-cd"),
        pytest.param(15.0, "cl", id="15-cl"),
        pytest.param(15.0, "cd", id="15-cd"),
    ],
)
def test_su2_on_897x257_is_inside_the_tmr_seven_code_spread(alpha, q):
    """TMR: the seven SA codes agree to 'max 1% difference in lift, 4% difference in drag' on
    this grid; SU2 must be within 1 % (cl) / 4 % (cd) of the seven-code mean. alpha 0:
    |cl| <= 1e-4 (symmetric section)."""
    ref = _seven_codes()
    k = ref["alpha_deg"].index(int(alpha))
    c = _case("897x257", alpha)
    if alpha == 0.0 and q == "cl":
        assert _usable(c, q, 1e-4), (c["stop_reason"], c["iter_error_cl"])
        assert abs(c["cl"]) <= 1e-4
        return
    m7 = float(np.mean([v[q][k] for v in ref["codes"].values()]))
    tol = {"cl": 0.01, "cd": 0.04}[q]
    assert _usable(c, q, tol * m7), (c["stop_reason"], c[f"iter_error_{q}"])
    assert abs(c[q] - m7) / m7 <= tol, (c[q], m7)


# ----------------------------------------------------------------------------- grid study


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
    return {
        "p": p,
        "monotone": mono,
        "reliable": reliable,
        "f_re": f_re,
        "gci": g,
        "eps21": e21,
        "eps32": e32,
    }


def _triplet(alpha: float, q: str) -> tuple[float, float, float]:
    return tuple(_case(lv, alpha)[q] for lv in LEVELS)  # type: ignore[return-value]


@pytest.mark.parametrize(
    ("alpha", "q", "p", "f_re", "gci_pct"),
    [
        pytest.param(0.0, "cd", 2.602, 0.008145488, 0.279, id="0-cd"),
        pytest.param(10.0, "cd", 2.257, 0.01234103, 2.263, id="10-cd"),
        pytest.param(15.0, "cl", 2.650, 1.558027, 0.146, id="15-cl"),
        pytest.param(15.0, "cd", 2.391, 0.02119844, 3.304, id="15-cd"),
    ],
)
def test_grid_triplet_is_monotone_with_observed_order_in_range(alpha, q, p, f_re, gci_pct):
    """225/449/897 triplet: monotone (eps32/eps21 > 0) and 0.5 <= p <= 4 (Celik et al. 2008
    reliability), with the observed order, Richardson value and GCI_fine (Fs = 1.25) stated in
    the parameters (rounded to the printed digits). The alpha 10 cl triplet is not monotone in
    the asymptotic sense (p = 5.3) and is covered by the strict xfail of the TMR comparison."""
    g = gci(*_triplet(alpha, q))
    assert g["monotone"] and 0.5 <= g["p"] <= 4.0, g
    assert round(g["p"], 3) == p, g
    assert g["f_re"] == pytest.approx(f_re, rel=1e-6), g
    assert round(100 * g["gci"], 3) == gci_pct, g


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
                    "the 225/449/897 cl triplet is not in the asymptotic range (p = 5.3, so Fs = 3 "
                    "with p = 2 is used) and SU2's extrapolated cl 1.09682 lies 0.54 % above the "
                    "TMR finest-grid (14.7M nodes) CFL3D/FUN3D/TAU mean 1.09092, outside GCI + u_ref "
                    "(0.23 %). TMR's own codes lose ~0.7 % cl between 230k and 14.7M nodes, so "
                    "897x257 cl is pre-asymptotic and three nested levels up to it cannot bound the "
                    "cl discretisation error"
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


# ----------------------------------------------------------------------------- Ladson experiment


@pytest.mark.parametrize("alpha", [0.0, 10.0])
def test_su2_drag_vs_ladson_tripped_within_design_bound(alpha):
    """Design section 7.2: SU2 RANS vs Ladson tripped, |dcd|/cd <= 15 %. Ladson values
    interpolated linearly in alpha between the bracketing Table IX rows."""
    c = _case("897x257", alpha)
    cd_e = _interp_alpha(_ladson_rows(), 1, alpha)
    assert _usable(c, "cd", 0.15 * cd_e), (c["stop_reason"], c["iter_error_cd"])
    assert abs(c["cd"] - cd_e) / cd_e <= 0.15, (c["cd"], cd_e)


@pytest.mark.xfail(
    strict=True,
    reason=(
        "SU2 SA cl at alpha 10 (1.0967) is 3.60 % above Ladson's tripped Table IX value "
        "interpolated to 10 deg (1.0586); bound 3 %. CFL3D SA on the same grid is 3.05 % above, "
        "so this is SA model-form / experiment (wall corrections ~2 %), not an SU2-specific "
        "error; SU2 is within 0.29 % of the TMR seven-code mean"
    ),
)
def test_su2_lift_vs_ladson_tripped_within_design_bound_at_10_deg():
    """Design section 7.2: |dcl|/cl <= 3 % for alpha <= 10 (alpha 0 not assessed: cl_exp ~ 0)."""
    c = _case("897x257", 10.0)
    cl_e = _interp_alpha(_ladson_rows(), 2, 10.0)
    assert abs(c["cl"] - cl_e) / cl_e <= 0.03, (c["cl"], cl_e)


# ----------------------------------------------------------------------------- Gregory Cp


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
    RMS_SU2 <= max(1.25 RMS_CFL3D, RMS_CFL3D + 0.02) over x/c >= 0.01. Where CFL3D itself is
    far from the data (alpha 15: RMS 0.30) this bound is loose in absolute terms."""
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


# ----------------------------------------------------------------------------- Construct2D grids


def _construct2d_vs_tmr_grid(level: str) -> None:
    c = _case(level, 10.0)
    t = _case("449x129", 10.0)
    gi = c["grid_info"]
    assert gi["ni"] == 449 and gi["nj"] == 129 and gi["min_cell_area"] > 0
    assert gi["wake_cut_max_gap"] <= 1e-9 and gi["farfield_radius_min_max"][0] >= 400
    for q, tol in (("cl", 0.01), ("cd", 0.04)):
        for case in (c, t):
            assert _usable(case, q, tol * t[q]), (q, case["stop_reason"], case[f"iter_error_{q}"])
        assert abs(c[q] - t[q]) / t[q] <= tol, (q, c[q], t[q])


@pytest.mark.xfail(
    strict=True,
    reason=(
        "with Construct2D's default surface spacing (LE 4.0e-3 c, TE 5.3e-3 c; TMR 449x129 has "
        "2.06e-4 / 2.05e-3 c) SU2 at alpha 10 gives cl -1.8 % and cd +29 % against the TMR grid "
        "of the same size (bands 1 % / 4 %); iteration error 1.4e-5 in cl, so this is grid error. "
        "LE/TE spacing must be set explicitly."
    ),
)
def test_construct2d_default_spacing_grid_matches_the_tmr_grid_result():
    """Construct2D C-grid, 449x129 nodes, far field 500 c, y+ 0.5 at Re 6e6, default LE/TE
    spacing, vs the TMR 449x129 grid at alpha 10: cl within 1 %, cd within 4 % (TMR
    seven-code spread)."""
    _construct2d_vs_tmr_grid("c2d449x129")


def test_construct2d_grid_with_tmr_surface_spacing_matches_the_tmr_grid_result():
    """As above with lesp = 2.06e-4, tesp = 2.05e-3 (the TMR 449x129 wall spacing). Added after
    the default-spacing grid failed; it checks that the grid generator can reproduce the TMR
    grid's result when given the TMR grid's surface spacing, not agreement with experiment."""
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
