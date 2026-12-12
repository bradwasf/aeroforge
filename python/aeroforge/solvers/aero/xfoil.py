"""XFOIL 6.99 (M. Drela, H. Youngren) subprocess adapter: 2-D viscous/inviscid airfoil polars.

XFOIL runs as a separate program (GPL-2.0-or-later, built project-locally by
``scripts/build_xfoil.sh`` with one patch: ``patches/xfoil/0001-…`` lets the polar save file be
appended under gfortran ≥ 10). Behaviour described below was read from the 6.99 sources
(``xoper.f``, ``xpol.f``, ``xfoil.f`` GETPAN, ``naca.f``) and ``xfoil_doc.txt``.

* **Airfoil**: NACA 4-/5-digit designations use XFOIL's own ``NACA`` generator (``naca.f``,
  open trailing edge); coordinates (Selig order) are written to a file and ``LOAD``-ed. Both
  are then re-panelled with ``PPAR`` (node count ``N``, bunching ``P``, TE/LE density ratio
  ``T``) — exposed as ``npan``, ``bunching``, ``te_le_ratio``.
* **Operating point**: ``VISC Re`` (chord Reynolds number), ``MACH`` (Kármán–Tsien
  compressibility in XFOIL), ``VPAR N`` (e^N amplification exponent ``n_crit``) and
  ``VPAR XTR`` (forced transition x/c, 1 = free).
* **Convergence**: XFOIL appends a point to the accumulated polar (``PACC``) only if the
  viscous iteration converged (``xoper.f``: ``IF(LPACC .AND. (LVCONV .OR. .NOT.LVISC))``). The
  adapter therefore treats a requested α that is absent from the polar file as **not
  converged** and reports NaN for it (with ``converged = False``); unconverged values are never
  reported. Robustness measures (not tuning): the sweep starts at the α closest to 0 and runs
  outward in both directions with ``INIT`` between branches; each failed point is retried in a
  fresh process approached from the nearest converged α on its branch (between it and 0), first
  in 0.25° steps and, if that fails, in 0.1° steps (sequential α continuation, never from the
  far side, so a retry stays on the branch the sweep followed; #62). A point that still fails is
  a **typed failure**: NaN values, ``converged = False``, a ``nonconvergence`` class
  (:func:`classify_nonconvergence`) and the flag :data:`FLAG_NOT_CONVERGED`.
* **Precision**: the polar file has fixed formats (α 3 decimals, CL/CM 4, CD 5); requested α
  are rounded to 0.001° and the rounded values are reported.
* **Coordinates** are normalised before they are written (:func:`normalise_coordinates`):
  leading edge at the origin, unit chord, Selig order. The transformation is recorded in the
  result settings and a warning is issued when it changed anything.
* **Model-form uncertainty** (DECISIONS D-015): :data:`MODEL_FORM` holds the measured XFOIL
  vs experiment errors (Ladson, NASA TM-4074, NACA 0012); results outside that compared regime
  carry an ``unvalidated`` flag.
"""

from __future__ import annotations

import math
import os
import tempfile
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from aeroforge.solvers.aero.avl import (
    BENCHMARK_MACHINE,
    _detect_exe,
    raise_for_subprocess,
    solver_identity,
)
from aeroforge.solvers.base import (
    AnalysisOutput,
    Availability,
    CostClass,
    CostModel,
    CostTerm,
    DomainBound,
    Fidelity,
    Manifest,
    ModelFormUncertainty,
    Quantity,
    RawOutput,
    ResourceEstimate,
    ResultFlag,
    SolverError,
    SolverInputError,
    ValidationStatus,
    check_domain,
)
from aeroforge.solvers.execution import (
    CancelToken,
    ExecutionContext,
    RunLimits,
    run_subprocess,
)

DEG = math.pi / 180.0
EXECUTABLE = "xfoil"
#: XFOIL versions this adapter was written against and verified with (6.99 sources; menu
#: commands, the polar and boundary-layer dump formats). Any other banner is reported
#: unavailable with its version named.
SUPPORTED_VERSIONS: tuple[str, ...] = ("6.99",)
#: XFOIL 6.99 array limit for panel nodes (XFOIL.INC: IQX=370).
MAX_PANEL_NODES = 360
DEFAULTS: dict[str, Any] = {
    "npan": 160,  # XFOIL default node count
    "bunching": 1.0,  # XFOIL default CVPAR
    "te_le_ratio": 0.15,  # XFOIL default CTERAT
    "iter": 100,
    "n_crit": 9.0,
    "xtr_upper": 1.0,
    "xtr_lower": 1.0,
    "viscous": True,
    "retry": True,
    "retry_step_deg": 0.25,
    "retry_fine_step_deg": 0.1,
}

#: Typed failure (#62 item 3): points XFOIL did not converge, with their class in
#: ``nonconvergence``. Status ``unconverged``: the affected values are NaN, never numbers.
FLAG_NOT_CONVERGED = "xfoil.not_converged"
#: ``nonconvergence`` classes (from the converged points of the same run, see
#: :func:`classify_nonconvergence`); ``""`` for a converged point.
NONCONVERGENCE_CLASSES = ("post_cl_max", "isolated", "beyond_converged_range")

POLAR_COLUMNS = ("alpha_deg", "cl", "cd", "cdp", "cm", "top_xtr", "bot_xtr")


@dataclass
class XfoilCase:
    """Translated XFOIL input. ``alpha_deg`` are the (rounded, de-duplicated) requested angles."""

    airfoil: tuple[str, Any]  # ("naca", "2412") | ("coords", ndarray (N, 2))
    label: str
    alpha_deg: np.ndarray
    reynolds: float
    mach: float
    n_crit: float
    xtr_upper: float
    xtr_lower: float
    viscous: bool
    npan: int
    bunching: float
    te_le_ratio: float
    iter: int
    retry: bool
    retry_step_deg: float
    executable: Path
    version: str | None
    #: second retry step [deg] (#62); 0 = no second retry
    retry_fine_step_deg: float = 0.1
    warnings: list[str] = field(default_factory=list)
    #: what :func:`normalise_coordinates` did to coordinate input (None for NACA designations)
    normalisation: dict[str, Any] | None = None
    #: SHA-256 of ``executable`` at translate time (K1)
    executable_sha256: str | None = None


#: |chord − 1|, |LE offset| [chord units] below which coordinate input counts as already
#: normalised and is passed through unchanged: 1e-5, the resolution of XFOIL's own LE search
#: (LEFIND stops at DSEPS = 1e-5 of the arc length, xgeom.f, ≈ 2e-5 chord). The spline LE of XFOIL-paneled
#: NACA ordinates lies within 1.5e-6 of (0, 0); a 1e-5 shift changes cm by ≈ 1e-5·cl, far below
#: the polar file's 1e-4 resolution.
_NORM_TOL = 1e-5


def _spline_leading_edge(xy: np.ndarray) -> np.ndarray:
    """Leading edge as XFOIL's LEFIND (xgeom.f) defines it: the point of the arc-length spline
    where ``(r − r_TE) · r′ = 0``, searched next to the coordinate point farthest from the TE
    midpoint (paneled ordinates usually have no node exactly at the LE)."""
    from scipy.interpolate import CubicSpline
    from scipy.optimize import brentq

    s = np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(xy, axis=0).T))])
    keep = np.concatenate([[True], np.diff(s) > 0.0])  # drop repeated points
    s, pts = s[keep], xy[keep]
    te = 0.5 * (pts[0] + pts[-1])
    i = int(np.argmax(np.hypot(*(pts - te).T)))
    if i in (0, len(pts) - 1):
        raise SolverInputError("leading edge (farthest point from the TE midpoint) is an end "
                               "point; coordinates must run TE → upper → LE → lower → TE")
    sx, sy = CubicSpline(s, pts[:, 0]), CubicSpline(s, pts[:, 1])

    def g(t: float) -> float:
        return float((sx(t) - te[0]) * sx(t, 1) + (sy(t) - te[1]) * sy(t, 1))

    a, b = s[i - 1], s[i + 1]
    if g(a) * g(b) < 0.0:
        t = brentq(g, a, b, xtol=1e-12 * s[-1])
        return np.array([float(sx(t)), float(sy(t))])
    return pts[i].copy()  # sharp LE or no sign change: the farthest point itself


def normalise_coordinates(xy: Any) -> tuple[np.ndarray, dict[str, Any]]:
    """Leading edge at the origin, unit chord, Selig order (TE → upper → LE → lower → TE).

    Definitions follow XFOIL's own ``NORM`` (xgeom.f): the trailing edge is the midpoint of
    the first and last points, the leading edge the spline point where the surface tangent is
    perpendicular to the line to the TE (LEFIND), and the chord is the x-extent
    ``x_TE − x_LE``; coordinates are shifted by the LE and divided by the chord. Like XFOIL's
    NORM, the shape is not rotated: α stays referred to the x axis of the given coordinates,
    and an inclined LE–TE line is reported (``chord_line_angle_deg``). Clockwise input is
    reversed. Input within :data:`_NORM_TOL` of normalised is returned unchanged.

    Returns
    -------
    (ndarray (N, 2), dict)
        The (possibly) normalised coordinates and a record: input chord, LE point, chord-line
        angle, whether the order was reversed, and ``changed``.

    Raises
    ------
    SolverInputError
        Fewer than 10 points, non-finite values, zero enclosed area, a leading edge at the
        first or last point (not a TE → LE → TE loop), or a non-positive chord.
    """
    xy = np.asarray(xy, dtype=float)
    if xy.ndim != 2 or xy.shape[1] != 2 or xy.shape[0] < 10:
        raise SolverInputError("coordinates must be an (N≥10, 2) array")
    if not np.all(np.isfinite(xy)):
        raise SolverInputError("coordinates contain non-finite values")
    x, y = xy[:, 0], xy[:, 1]
    area2 = float(np.sum(x * np.roll(y, -1) - np.roll(x, -1) * y))  # shoelace, closed loop
    if area2 == 0.0:
        raise SolverInputError("coordinates enclose no area")
    reversed_ = area2 < 0.0  # Selig order is counter-clockwise (positive area)
    if reversed_:
        xy = xy[::-1].copy()
    te = 0.5 * (xy[0] + xy[-1])
    le = _spline_leading_edge(xy)
    chord = float(te[0] - le[0])
    if not chord > 0.0:
        raise SolverInputError(f"coordinates have non-positive x-chord {chord!r}")
    angle = math.degrees(math.atan2(float(te[1] - le[1]), float(te[0] - le[0])))
    shift = bool(abs(chord - 1.0) > _NORM_TOL or float(np.max(np.abs(le))) > _NORM_TOL)
    out = (xy - le) / chord if shift else xy
    rec = {"input_chord": chord, "input_leading_edge": le.tolist(),
           "chord_line_angle_deg": angle, "reversed": reversed_,
           "changed": bool(reversed_ or shift)}
    return out, rec


def _airfoil_spec(model_view: Any) -> tuple[tuple[str, Any], str]:
    """Accept {'naca': ..}, {'coordinates': ..}, or a canonical ``aeroforge.model.Airfoil``."""
    from aeroforge.model.aircraft import Airfoil

    if isinstance(model_view, Airfoil):
        model_view = ({"naca": model_view.naca} if model_view.naca is not None
                      else {"coordinates": model_view.coordinates})
    if not isinstance(model_view, Mapping):
        raise SolverInputError("airfoil spec must be {'naca': ..}, {'coordinates': ..} or an "
                               "aeroforge.model.Airfoil")
    if "naca" in model_view:
        des = str(model_view["naca"]).strip().upper().removeprefix("NACA").strip()
        if not (des.isdigit() and len(des) in (4, 5)):
            raise SolverInputError(f"NACA designation must be 4 or 5 digits, got {des!r}")
        if len(des) == 5 and des[:3] not in ("210", "220", "230", "240", "250"):
            raise SolverInputError(f"XFOIL's NACA5 supports the non-reflexed 2x0 series only "
                                   f"(naca.f), got {des!r}")
        return ("naca", des), f"NACA {des}"
    if "coordinates" in model_view:
        xy = np.asarray(model_view["coordinates"], dtype=float)
        if xy.ndim != 2 or xy.shape[1] != 2 or xy.shape[0] < 10:
            raise SolverInputError("coordinates must be an (N≥10, 2) array")
        if not np.all(np.isfinite(xy)):
            raise SolverInputError("coordinates contain non-finite values")
        return ("coords", xy), str(model_view.get("name", "coordinates"))
    raise SolverInputError("airfoil spec needs 'naca' or 'coordinates'")


def _airfoil_commands(spec: tuple[str, Any], npan: int, bunching: float, te_le: float,
                      workdir: Path) -> list[str]:
    kind, val = spec
    if kind == "naca":
        cmd = [f"naca {val}"]
    else:
        with open(workdir / "airfoil.dat", "w") as f:
            f.write("aeroforge-airfoil\n")
            for x, y in val:
                f.write(f"{x:.10f} {y:.10f}\n")
        cmd = ["load airfoil.dat"]
    # PPAR: set node count, bunching and TE/LE ratio; <cr> regenerates the paneling (PANGEN),
    # a second <cr> leaves the menu (xfoil.f GETPAN).
    cmd += ["ppar", f"n {npan}", f"p {bunching:.8g}", f"t {te_le:.8g}", "", ""]
    return cmd


def parse_polar(text: str) -> np.ndarray:
    """Rows of an XFOIL polar save file → array (n, 7): α°, CL, CD, CDp, CM, Top_Xtr, Bot_Xtr."""
    rows = []
    started = False
    for line in text.splitlines():
        if line.strip().startswith("------"):
            started = True
            continue
        if not started:
            continue
        t = line.split()
        if len(t) >= 7:
            try:
                rows.append([float(v) for v in t[:7]])
            except ValueError:
                continue
    return np.asarray(rows, dtype=float).reshape(-1, 7)


def _run_xfoil(exe: Path, script: str, workdir: Path, limits: RunLimits, cancel: CancelToken,
               log_name: str) -> str:
    res = run_subprocess([exe], cwd=workdir, limits=limits, cancel=cancel, stdin_text=script,
                         env={**os.environ, "DISPLAY": ""})
    (workdir / log_name).write_text(res.stdout)
    raise_for_subprocess(res, "XFOIL", limits)
    for bad in ("File OPEN error", "Unrecognized", "not recognized"):
        if bad in res.stdout:
            k = res.stdout.index(bad)
            raise SolverError(f"XFOIL reported {bad!r}: …{res.stdout[max(k - 300, 0):k + 300]}")
    return res.stdout


def naca_coordinates(designation: str, npan: int = 160, *, timeout_s: float = 30.0) -> np.ndarray:
    """NACA 4/5-digit ordinates generated by XFOIL's ``NACA`` routine and ``PPAR`` paneling.

    Returns an (npan, 2) array in Selig order (TE → upper → LE → lower → TE), open TE as
    generated by ``naca.f``. Raises :class:`SolverInputError` if XFOIL is unavailable.
    """
    av = XfoilAdapter().detect()
    if not av.available or av.location is None:
        raise SolverInputError(f"XFOIL unavailable for NACA {designation}: {av.reason}")
    spec, _ = _airfoil_spec({"naca": designation})
    with tempfile.TemporaryDirectory(prefix="aeroforge-naca-") as td:
        wd = Path(td)
        cmd = ["plop", "g", "", *_airfoil_commands(spec, npan, 1.0, 0.15, wd),
               "save naca.dat", "", "quit", ""]
        _run_xfoil(Path(av.location), "\n".join(cmd), wd, RunLimits(timeout_s=timeout_s),
                   CancelToken(), "naca.log")
        lines = (wd / "naca.dat").read_text().splitlines()[1:]
    xy = np.array([[float(v) for v in ln.split()[:2]] for ln in lines if ln.strip()])
    return xy


def _naca_coordinates_identity() -> dict[str, Any]:
    """Identity of the XFOIL that :func:`naca_coordinates` runs (round-4 defect K1b)."""
    av = XfoilAdapter().detect()
    return {"program": "xfoil", **solver_identity(av.location or "", av.executable_sha256,
                                                  av.version)}


naca_coordinates.solver_identity = _naca_coordinates_identity  # type: ignore[attr-defined]


_DOMAIN = (
    DomainBound("reynolds", 1.0e4, 1.0e8, "1",
                "AeroForge policy for the e^N/integral-BL model; low-Re laminar-separation "
                "bubbles and very high Re are outside what AeroForge has checked"),
    DomainBound("mach", 0.0, 0.5, "1",
                "Kármán–Tsien correction of the incompressible panel solution; subcritical "
                "flow only (xfoil_doc)"),
    DomainBound("alpha", -20 * DEG, 20 * DEG, "rad",
                "attached or mildly separated flow; post-stall results are unreliable"),
)


#: Fitted to benchmarks/results/avl_xfoil-darwin-arm64.json (relative-error NNLS; max fit
#: error 29 % CPU, 6 % memory, 7 % disk): NACA 2412, Re 3e6, α 0-15°, one process, no retry
#: pass. Each failed point that is retried costs about one more process with up to
#: |Δα|/retry_step_deg + 1 points.
COST_MODEL = CostModel(
    size_variables=(("npan", "panel nodes"), ("n_points", "angles of attack")),
    cpu_terms=(CostTerm(4.32e-3), CostTerm(6.46e-10, (("npan", 3),)),
               CostTerm(2.37e-7, (("n_points", 1), ("npan", 2))),
               CostTerm(5.03e-10, (("n_points", 1), ("npan", 3)))),
    memory_terms=(CostTerm(5.63e6), CostTerm(40.3, (("npan", 2),))),
    disk_terms=(CostTerm(239.0), CostTerm(44.6, (("npan", 1),)),
                CostTerm(136.0, (("n_points", 1),))),
    measured_on=BENCHMARK_MACHINE,
    benchmark="benchmarks/avl_xfoil.py (NACA 2412, Re 3e6, npan 80-360, 1-31 points)",
)


_LADSON = ("Ladson, NASA TM-4074 (1988) Table I [LADSON-TM4074], benchmark case "
           "ladson1988.naca0012.m015.free (validation/benchmarks, feat/benchmarks); comparison: "
           "validation/reports/avl-xfoil-verification.md §5.3, reproduced by the implementer "
           "(tests/test_solvers_xfoil_model_form.py)")
_COND = ("NACA 0012 from XFOIL's NACA generator", "viscous, npan 160, bunching 1, TE/LE 0.15",
         "free transition, n_crit 9")
_M015 = DomainBound("mach", 0.15, 0.15, "1", "TM-4074 Table I average free-stream Mach number")
_LIN = DomainBound("alpha", -4.3 * DEG, 4.3 * DEG, "rad",
                   "tabulated |α| ≤ 4.25° (slope fit and cd_min range)")
_STALL = DomainBound("alpha", 0.0, 24.0 * DEG, "rad", "sweep 0…24° through the peak")
_NOTE_EXP = ("experiment: repeatability cl ±0.004, cd ±0.0002 at α = 0, wall corrections "
             "applied (TM-4074 pp. 2-3); elevated tunnel turbulence (TM-4074 p. 2)")


def _re(lo: float, hi: float) -> DomainBound:
    return DomainBound("reynolds", lo, hi, "1", "TM-4074 Table I test Reynolds numbers")


#: Model-form uncertainty of XFOIL 6.99 against experiment (DECISIONS D-015 §2): relative
#: error ``XFOIL / experiment − 1`` per metric, as the envelope of the compared Reynolds blocks
#: (min and max rounded outward to 0.1 %), with Reynolds sub-bands where the error changes
#: with Re. Measured values (2026-12-10; Re 2.0/3.94/5.97/8.86/11.9/18.9 e6):
#: cl_α +7.34/+10.09/+6.64/+5.93/+4.23/+3.56 %; cd_min −16.29/−19.18/−21.69/−19.37/−17.02/
#: −17.99 %; cl_max +7.75/+12.72/+5.53/(8.86e6 not resolved in the experiment)/+15.40/+17.09 %.
#: cl_α: least-squares slope over the tabulated |α| ≤ 4.3°; cd_min: minimum over |α| ≤ 4.3°
#: (XFOIL in 0.25° steps); cl_max: tabulated maximum, XFOIL in 0.25° steps (peaks 1.2–2.2° late).
MODEL_FORM: tuple[ModelFormUncertainty, ...] = (
    ModelFormUncertainty("cl_alpha", 0.035, 0.101, (_re(2.0e6, 18.9e6), _M015, _LIN), _COND,
                         _LADSON, 6, "XFOIL over-predicts the lift-curve slope; " + _NOTE_EXP),
    ModelFormUncertainty("cl_alpha", 0.066, 0.101, (_re(2.0e6, 5.97e6), _M015, _LIN), _COND,
                         _LADSON, 3, "lower Reynolds band; the 3.94e6 block has only 3 points "
                         "in the fit range (slope repeatability ≈ ±0.7 %)"),
    ModelFormUncertainty("cl_alpha", 0.035, 0.060, (_re(8.86e6, 18.9e6), _M015, _LIN), _COND,
                         _LADSON, 3, "upper Reynolds band"),
    ModelFormUncertainty("cd_min", -0.217, -0.162, (_re(2.0e6, 18.9e6), _M015, _LIN), _COND,
                         _LADSON, 6, "XFOIL under-predicts minimum drag at Ncrit 9; consistent "
                         "with the elevated turbulence of the tunnel (earlier transition in "
                         "the experiment); " + _NOTE_EXP),
    ModelFormUncertainty("cl_max", 0.055, 0.171, (_re(2.0e6, 18.9e6), _M015, _STALL), _COND,
                         _LADSON, 5, "XFOIL over-predicts cl_max and stalls 1.2–2.2° late; the "
                         "8.86e6 block is excluded (experiment table ends at its maximum)"),
    ModelFormUncertainty("cl_max", 0.055, 0.128, (_re(2.0e6, 5.97e6), _M015, _STALL), _COND,
                         _LADSON, 3, "lower Reynolds band"),
    ModelFormUncertainty("cl_max", 0.154, 0.171, (_re(11.9e6, 18.9e6), _M015, _STALL), _COND,
                         _LADSON, 2, "upper Reynolds band: the error grows with Re"),
)

#: Solver settings and airfoil of the compared runs (validation/reports/avl-xfoil-verification.md
#: §5.3: XFOIL's NACA generator, adapter defaults, free transition, Ncrit 9). A run that differs
#: in any of them is outside the benchmarked regime.
BENCHMARK_SETTINGS = {"airfoil": ("naca", "0012"), "viscous": True, "npan": 160,
                      "bunching": 1.0, "te_le_ratio": 0.15, "n_crit": 9.0, "xtr_upper": 1.0,
                      "xtr_lower": 1.0}

#: Outputs never compared with experiment.
NOT_BENCHMARKED = ("cm", "cdp", "top_xtr", "bot_xtr")


def model_form_flags(case: XfoilCase) -> tuple[list[ResultFlag], list[ModelFormUncertainty]]:
    """D-015 flags for one polar: which outputs lie outside the benchmarked regime.

    Returns the flags and the :data:`MODEL_FORM` entries whose regime contains the run (the
    metric-level uncertainties that apply). Everything outside the compared regime — another
    airfoil or coordinate input, other solver settings, Reynolds or Mach outside the compared
    values — is ``unvalidated``; inside it, cm, cdp and transition (never compared) are
    ``unvalidated``, and cl/cd at |α| beyond the compared linear range are covered only by the
    cl_max metric and flagged.
    """
    outs = ("cl", "cd", "cdp", "cm", "top_xtr", "bot_xtr")
    why = []
    have = {"airfoil": case.airfoil if case.airfoil[0] == "naca" else ("coordinates", None),
            "viscous": case.viscous, "npan": case.npan, "bunching": case.bunching,
            "te_le_ratio": case.te_le_ratio, "n_crit": case.n_crit,
            "xtr_upper": case.xtr_upper, "xtr_lower": case.xtr_lower}
    for k, want in BENCHMARK_SETTINGS.items():
        if have[k] != want:
            why.append(f"{k} = {have[k]!r} (compared: {want!r})")
    point = {"reynolds": case.reynolds, "mach": case.mach}
    applicable = [m for m in MODEL_FORM if m.applies(point)]
    if not applicable:
        why.append(f"Re = {case.reynolds:.4g}, M = {case.mach:.4g} outside the compared regime")
    if why or not MODEL_FORM:
        reason = "; ".join(why) or "no benchmark has been compared"
        return [ResultFlag(
            code="xfoil.outside_benchmark_regime", quantities=outs,
            message=f"XFOIL result outside the regime compared with experiment ({reason}); "
                    "model-form uncertainty unknown (DECISIONS D-015; compared regime: "
                    "Manifest.model_form_uncertainty)")], []
    flags = [ResultFlag(code="xfoil.quantity_not_benchmarked", quantities=NOT_BENCHMARKED,
                        message="cm, cdp and transition locations have not been compared with "
                                "experiment; model-form uncertainty unknown")]
    lin = [m for m in applicable if m.metric in ("cl_alpha", "cd_min")]
    lo = min(b.lo for m in lin for b in m.regime if b.variable == "alpha")
    hi = max(b.hi for m in lin for b in m.regime if b.variable == "alpha")
    a = np.radians(case.alpha_deg)
    out_a = case.alpha_deg[(a < lo - 1e-12) | (a > hi + 1e-12)]
    if out_a.size:
        flags.append(ResultFlag(
            code="xfoil.alpha_outside_benchmarked_range", quantities=("cl", "cd"),
            message=f"cl, cd at α = {', '.join(f'{v:g}' for v in out_a)}° lie outside the "
                    f"compared linear range [{math.degrees(lo):g}°, {math.degrees(hi):g}°]; "
                    "only the cl_max metric was compared there"))
    return flags, applicable


class XfoilAdapter:
    """XFOIL 6.99 airfoil polars (subprocess, project-local binary)."""

    manifest = Manifest(
        id="xfoil",
        name="XFOIL 6.99 panel method with viscous-inviscid interaction (Drela)",
        licence="GPL-2.0-or-later (XFOIL source headers); separate program, not linked",
        analysis_types=("airfoil_polar",),
        inputs=(
            Quantity("airfoil", "-", "{'naca': '2412'|'23012'}, {'coordinates': (N,2)} or "
                     "aeroforge.model.Airfoil"),
            Quantity("alpha", "rad", "angles of attack (rounded to 0.001 deg)"),
            Quantity("reynolds", "1", "chord Reynolds number (viscous runs)"),
            Quantity("mach", "1", "freestream Mach number"),
            Quantity("n_crit", "1", "e^N amplification exponent"),
            Quantity("xtr_upper, xtr_lower", "1", "forced transition x/c (1 = free)"),
            Quantity("npan, bunching, te_le_ratio", "1", "PPAR paneling parameters"),
        ),
        outputs=(
            Quantity("cl", "1", "section lift coefficient (NaN if not converged)"),
            Quantity("cd", "1", "section drag coefficient (wake momentum deficit)"),
            Quantity("cdp", "1", "pressure-drag part of cd"),
            Quantity("cm", "1", "pitching moment about c/4, nose-up positive"),
            Quantity("top_xtr, bot_xtr", "1", "transition x/c, upper and lower"),
            Quantity("converged", "-", "True where XFOIL converged; other points are NaN"),
            Quantity("retried", "-", "True where the point converged only in the retry pass"),
            Quantity("nonconvergence", "-", "class of a point that did not converge "
                     "('post_cl_max', 'isolated', 'beyond_converged_range'), '' if converged"),
        ),
        conventions="α positive nose-up; cm about c/4 nose-up positive; x/c chord-normalised",
        valid_domain=_DOMAIN,
        fidelity=Fidelity.POTENTIAL_FLOW_VISCOUS,
        cost_class=CostClass.SECONDS,
        validation_status=ValidationStatus.IMPLEMENTED,
        known_limitations=(
            "2-D, steady; integral boundary layer with e^N transition; trailing-edge-separated "
            "flow near and beyond cl_max is approximate",
            "polar file precision: α 0.001°, cl/cm 1e-4, cd 1e-5 (fixed formats)",
            "points that do not converge are reported as NaN (never as values)",
            "NACA 5-digit: non-reflexed 210–250 mean lines only (naca.f)",
        ),
        homepage="https://web.mit.edu/drela/Public/web/xfoil/",
        cost_model=COST_MODEL,
        model_form_uncertainty=MODEL_FORM,
        version_source="banner of the executable ('XFOIL Version 6.99')",
    )

    def detect(self) -> Availability:
        try:
            return _detect_exe(EXECUTABLE, r"XFOIL\s+Version\s+(\S+)",
                               supported=SUPPORTED_VERSIONS)
        except Exception as e:  # never raise from detect
            return Availability(False, reason=f"detect failed: {e}")

    def estimate(self, case: XfoilCase) -> ResourceEstimate:
        """Pre-run resource estimate for a translated case (D-018; see :data:`COST_MODEL`)."""
        return COST_MODEL.estimate(npan=case.npan, n_points=int(case.alpha_deg.size))

    def translate(self, model_view: Any, settings: Mapping[str, Any]) -> XfoilCase:
        """Settings: ``alpha`` [rad] (required), ``reynolds`` (required if viscous), ``mach``
        (default 0), ``n_crit``, ``xtr_upper``, ``xtr_lower``, ``viscous``, ``npan``,
        ``bunching``, ``te_le_ratio``, ``iter``, ``retry``, ``retry_step_deg``,
        ``retry_fine_step_deg`` (second retry, 0 = none)."""
        av = self.detect()
        if not av.available or av.location is None:
            raise SolverInputError(f"XFOIL unavailable: {av.reason}")
        spec, label = _airfoil_spec(model_view)
        norm: dict[str, Any] | None = None
        warns: list[str] = []
        if spec[0] == "coords":
            xy, norm = normalise_coordinates(spec[1])
            spec = ("coords", xy)
            if norm["changed"]:
                warns.append(
                    "airfoil coordinates normalised before the run: LE "
                    f"{tuple(round(v, 9) for v in norm['input_leading_edge'])} → origin, chord "
                    f"{norm['input_chord']:.9g} → 1"
                    + (", order reversed to TE → upper → LE → lower → TE" if norm["reversed"]
                       else ""))
            if abs(math.radians(norm["chord_line_angle_deg"])) > _NORM_TOL:
                warns.append(f"airfoil LE–TE line is inclined {norm['chord_line_angle_deg']:.6g}° "
                             "to the x axis; not rotated (as XFOIL's NORM), so α is measured "
                             "from the x axis of the given coordinates")
        s = {**DEFAULTS, **dict(settings)}
        if "alpha" not in s:
            raise SolverInputError("settings need 'alpha' [rad]")
        a = np.round(np.degrees(np.atleast_1d(np.asarray(s["alpha"], dtype=float))), 3)
        if a.size == 0 or not np.all(np.isfinite(a)):
            raise SolverInputError("alpha must be a non-empty finite sequence")
        a = np.unique(a)
        viscous = bool(s["viscous"])
        re_ = float(s.get("reynolds", 0.0) or 0.0)
        if viscous and not (re_ > 0 and math.isfinite(re_)):
            raise SolverInputError("viscous XFOIL runs need settings['reynolds'] > 0")
        mach = float(s.get("mach", 0.0))
        if not (0.0 <= mach < 1.0):
            raise SolverInputError("mach must be in [0, 1)")
        npan = int(s["npan"])
        if not (20 <= npan <= MAX_PANEL_NODES):
            raise SolverInputError(f"npan must be in [20, {MAX_PANEL_NODES}] (XFOIL IQX limit)")
        for k in ("xtr_upper", "xtr_lower"):
            if not (0.0 <= float(s[k]) <= 1.0):
                raise SolverInputError(f"{k} must be in [0, 1]")
        if float(s["n_crit"]) <= 0:
            raise SolverInputError("n_crit must be > 0")
        if not float(s["retry_step_deg"]) > 0 or not float(s["retry_fine_step_deg"]) >= 0:
            raise SolverInputError("retry_step_deg must be > 0 and retry_fine_step_deg >= 0")
        return XfoilCase(
            airfoil=spec, label=label, alpha_deg=a, reynolds=re_, mach=mach,
            n_crit=float(s["n_crit"]), xtr_upper=float(s["xtr_upper"]),
            xtr_lower=float(s["xtr_lower"]), viscous=viscous, npan=npan,
            bunching=float(s["bunching"]), te_le_ratio=float(s["te_le_ratio"]),
            iter=int(s["iter"]), retry=bool(s["retry"]),
            retry_step_deg=float(s["retry_step_deg"]),
            retry_fine_step_deg=float(s["retry_fine_step_deg"]), executable=Path(av.location),
            version=av.version, warnings=warns, normalisation=norm,
            executable_sha256=av.executable_sha256)

    # ---- run -----------------------------------------------------------------------------------
    def _preamble(self, case: XfoilCase, wd: Path) -> list[str]:
        cmd = ["plop", "g", ""]
        cmd += _airfoil_commands(case.airfoil, case.npan, case.bunching, case.te_le_ratio, wd)
        cmd += ["oper", f"iter {case.iter}"]
        if case.viscous:
            cmd += [f"visc {case.reynolds:.10g}"]
        cmd += [f"mach {case.mach:.10g}"]
        if case.viscous:
            cmd += ["vpar", f"n {case.n_crit:.10g}",
                    f"xtr {case.xtr_upper:.10g} {case.xtr_lower:.10g}", ""]
        return cmd

    def _branches(self, a: np.ndarray) -> tuple[list[float], list[float]]:
        i0 = int(np.argmin(np.abs(a)))
        return [float(v) for v in a[i0:]], [float(v) for v in a[:i0][::-1]]

    def run(self, case: XfoilCase, ctx: ExecutionContext) -> RawOutput:
        ctx.check_deadline()
        t0 = time.perf_counter()
        wd = Path(ctx.workdir)
        up, down = self._branches(case.alpha_deg)
        cmd = [*self._preamble(case, wd), "pacc", "polar.txt", ""]
        cmd += [f"alfa {v:.3f}" for v in up]
        if down:
            cmd += ["init"] + [f"alfa {v:.3f}" for v in down]
        cmd += ["pacc", "", "quit", ""]
        script = "\n".join(cmd)
        (wd / "commands.txt").write_text(script)
        log = _run_xfoil(case.executable, script, wd, self._limits(ctx), ctx.cancel, "xfoil.log")
        pol = parse_polar((wd / "polar.txt").read_text()) if (wd / "polar.txt").is_file() else (
            np.zeros((0, 7)))
        found = {round(r[0], 3): r for r in pol}
        retried: set[float] = set()
        if case.retry and case.viscous:
            steps = [case.retry_step_deg] + ([case.retry_fine_step_deg]
                                             if case.retry_fine_step_deg > 0 else [])
            a0 = float(case.alpha_deg[int(np.argmin(np.abs(case.alpha_deg)))])
            k = 0
            for j, step in enumerate(steps):
                todo = [float(v) for v in case.alpha_deg if round(v, 3) not in found]
                if j > 0:  # outward on each branch, so that a failed finer retry can end it
                    todo.sort(key=lambda v: (v < a0, abs(v - a0)))  # (first pass: as before)
                dead: set[bool] = set()  # branches (v >= a0) whose finer retries stopped
                for target in todo:
                    up = target >= a0
                    if up in dead:
                        continue
                    ctx.check_deadline()
                    row = self._retry(case, wd, target, found, k, ctx, step)
                    k += 1
                    if row is not None:
                        found[round(target, 3)] = row
                        retried.add(round(target, 3))
                    elif j > 0 and not any((a > target) if up else (a < target) for a in found
                                           if (a >= a0) == up):
                        # the finer retry failed and nothing beyond it converged: continuation
                        # to points further out must pass through it, so it stops here (cost
                        # only; such points keep the coarse-retry outcome, NaN)
                        dead.add(up)
        rows = np.full((case.alpha_deg.size, 7), np.nan)
        conv = np.zeros(case.alpha_deg.size, dtype=bool)
        for i, v in enumerate(case.alpha_deg):
            r = found.get(round(float(v), 3))
            if r is not None:
                rows[i] = r
                conv[i] = True
        ret = np.array([round(float(v), 3) in retried for v in case.alpha_deg])
        return RawOutput(payload={"rows": rows, "converged": conv, "retried": ret,
                                  "n_failed_first_pass": log.count("Convergence failed")},
                         wall_time_s=time.perf_counter() - t0, log=log)

    def _limits(self, ctx: ExecutionContext) -> RunLimits:
        lim = ctx.limits
        if lim.timeout_s is None:
            return lim
        return RunLimits(timeout_s=max(lim.timeout_s - ctx.elapsed_s(), 0.1),
                         cpu_seconds=lim.cpu_seconds, address_space_bytes=lim.address_space_bytes,
                         max_rss_bytes=lim.max_rss_bytes)

    def _retry(self, case: XfoilCase, wd: Path, target: float, found: Mapping[float, Any],
               k: int, ctx: ExecutionContext, step_deg: float):
        """Approach ``target`` in steps of at most ``step_deg`` from the nearest converged α
        between it and 0 (same branch)."""
        cands = [a for a in found if (a <= target if target >= 0 else a >= target)
                 and abs(a) <= abs(target) + 1e-9]
        start = max(cands, key=lambda a: -abs(a - target)) if cands else 0.0
        n = max(math.ceil(abs(target - start) / step_deg), 1)
        path = [round(start + (target - start) * j / n, 3) for j in range(0, n + 1)]
        name = f"retry{k:03d}.txt"
        cmd = [*self._preamble(case, wd), "pacc", name, ""]
        cmd += [f"alfa {v:.3f}" for v in path] + ["pacc", "", "quit", ""]
        _run_xfoil(case.executable, "\n".join(cmd), wd, self._limits(ctx), ctx.cancel,
                   f"retry{k:03d}.log")
        p = wd / name
        if not p.is_file():
            return None
        for r in parse_polar(p.read_text()):
            if round(r[0], 3) == round(target, 3):
                return r
        return None

    # ---- normalize -----------------------------------------------------------------------------
    def normalize(self, raw: RawOutput, case: XfoilCase) -> AnalysisOutput:
        rows = raw.payload["rows"]
        conv = raw.payload["converged"]
        vals: dict[str, Any] = {
            "alpha": np.radians(case.alpha_deg),
            "cl": rows[:, 1], "cd": rows[:, 2], "cdp": rows[:, 3], "cm": rows[:, 4],
            "top_xtr": rows[:, 5], "bot_xtr": rows[:, 6],
            "converged": conv, "retried": raw.payload["retried"],
            "nonconvergence": classify_nonconvergence(case.alpha_deg, rows[:, 1], conv),
            "reynolds": np.full(conv.size, case.reynolds), "mach": np.full(conv.size, case.mach),
        }
        units = {k: "1" for k in vals}
        units.update(alpha="rad", converged="-", retried="-", nonconvergence="-")
        warnings: list[str] = list(case.warnings)
        nf = int((~conv).sum())
        flags, applicable = model_form_flags(case)
        if nf:
            bad = ", ".join(f"{v:g}" for v in case.alpha_deg[~conv])
            warnings.append(f"{nf} of {conv.size} points did not converge (alpha_deg: {bad}); "
                            "reported as NaN")
            cls = vals["nonconvergence"]
            by = {c: ", ".join(f"{v:g}" for v in case.alpha_deg[cls == c])
                  for c in NONCONVERGENCE_CLASSES if np.any(cls == c)}
            flags.append(ResultFlag(
                code=FLAG_NOT_CONVERGED, quantities=("cl", "cd", "cdp", "cm", "top_xtr",
                                                     "bot_xtr"), status="unconverged",
                message=f"XFOIL did not converge at {nf} of {conv.size} angles; their values are "
                        "NaN (not numbers): " + "; ".join(f"{c} at α = {a}°"
                                                          for c, a in by.items())
                        + ". post_cl_max: beyond the largest converged c_l of its branch, with "
                        "no converged point further out (XFOIL's own stall; a legitimate "
                        "failure of the viscous solution); isolated: converged neighbours on "
                        "both sides (a convergence difficulty, typically a transition jump); "
                        "beyond_converged_range: no converged point between it and the end of "
                        "its branch and no c_l maximum before it"))
        nr = int(raw.payload["retried"].sum())
        if nr:
            warnings.append(f"{nr} points converged only in the retry pass (approached in "
                            f"{case.retry_step_deg}° or {case.retry_fine_step_deg}° steps from a "
                            "converged neighbour)")
        if not case.viscous:
            warnings.append("inviscid run: cd = 0")
        return AnalysisOutput(
            adapter_id=self.manifest.id,
            solver_version=case.version,
            analysis_type="airfoil_polar",
            values=vals,
            units=units,
            wall_time_s=raw.wall_time_s,
            warnings=warnings,
            flags=flags,
            domain_warnings=check_domain(
                self.manifest.valid_domain,
                {"alpha": vals["alpha"], "mach": vals["mach"],
                 **({"reynolds": vals["reynolds"]} if case.viscous else {})}),
            settings={"solver_identity": solver_identity(case.executable,
                                                         case.executable_sha256, case.version),
                      "airfoil": case.label, "npan": case.npan, "bunching": case.bunching,
                      "te_le_ratio": case.te_le_ratio, "iter": case.iter,
                      "n_crit": case.n_crit, "xtr_upper": case.xtr_upper,
                      "xtr_lower": case.xtr_lower, "viscous": case.viscous,
                      "retry": case.retry, "retry_step_deg": case.retry_step_deg,
                      "retry_fine_step_deg": case.retry_fine_step_deg,
                      "alpha_deg_rounded": case.alpha_deg.tolist(),
                      "coordinate_normalisation": case.normalisation,
                      "model_form_uncertainty": [m.to_json_dict() for m in applicable]},
        )


def classify_nonconvergence(alpha_deg: np.ndarray, cl: np.ndarray, conv: np.ndarray
                            ) -> np.ndarray:
    """Class of each non-converged point from the converged points of the same run (#62).

    Branches as the sweep runs them: α ≥ α₀ and α < α₀, α₀ the requested angle closest to 0.
    For a failed point at α on a branch, with the converged points of that branch between α₀
    and α ("inner") and beyond α ("outer"):

    * ``isolated``: converged points on both sides (inner and outer non-empty);
    * ``post_cl_max``: no outer converged point, and the inner converged c_l reached its
      extreme (the maximum on the positive branch, the minimum on the negative one) before the
      last inner point, or the failure lies beyond that extreme (|c_l| stopped growing);
      XFOIL's own stall, a legitimate failure of its viscous solution;
    * ``beyond_converged_range``: otherwise (no outer converged point and no extremum yet).

    Returns a string array of classes, ``""`` where converged. Uses only the run's own
    outputs: no threshold on α or Re.
    """
    a = np.asarray(alpha_deg, dtype=float)
    cl = np.asarray(cl, dtype=float)
    conv = np.asarray(conv, dtype=bool)
    out = np.full(a.size, "", dtype="<U24")
    if a.size == 0:
        return out
    a0 = a[int(np.argmin(np.abs(a)))]
    for i in np.nonzero(~conv)[0]:
        up = a[i] >= a0
        same = (a >= a0) if up else (a < a0)
        inner = same & conv & ((a < a[i]) if up else (a > a[i]))
        outer = same & conv & ((a > a[i]) if up else (a < a[i]))
        if inner.any() and outer.any():
            out[i] = "isolated"
            continue
        if inner.sum() >= 2:
            ai, ci = a[inner], cl[inner]
            order = np.argsort(ai if up else -ai)  # from α₀ outwards
            ci = ci[order] * (1.0 if up else -1.0)
            if int(np.argmax(ci)) < ci.size - 1 or (ci.size >= 2 and ci[-1] <= ci[-2]):
                out[i] = "post_cl_max"
                continue
        out[i] = "beyond_converged_range"
    return out


def polar(airfoil: Any, alpha: Sequence[float], **settings: Any) -> AnalysisOutput:
    """Convenience: run one XFOIL polar through the framework (temporary work directory)."""
    from aeroforge.solvers.registry import execute

    return execute(XfoilAdapter(), airfoil, {"alpha": list(alpha), **settings})
