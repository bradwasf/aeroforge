"""XFOIL 6.99 (M. Drela, H. Youngren) subprocess adapter: 2-D viscous/inviscid airfoil polars.

XFOIL runs as a separate program (GPL-2.0-or-later, built project-locally by
``scripts/build_xfoil.sh`` with two patches: ``patches/xfoil/0001-…`` lets the polar save file be
appended under gfortran ≥ 10, ``0002-…`` keeps plotlib from looping forever on a non-finite plot
label, #200). Behaviour described below was read from the 6.99 sources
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
* **A point that never returns** (#200): an XFOIL process stopped by ``RunLimits.cpu_seconds``
  (a per-process limit) loses only the point it was solving. The converged points already in
  the polar file are kept, that point is reported as not converged with the class
  ``stopped_by_cpu_limit`` and the flag :data:`FLAG_POINT_STOPPED`, and the rest of the sweep
  runs in a fresh process, restarted at the last converged α of the branch. It is not
  retried. The wall-clock limit ``RunLimits.timeout_s`` still bounds the whole run and raises
  :class:`SolverTimeoutError` when it is exhausted. The one such hang known in XFOIL 6.99 (a
  plot label of ``CD = Infinity`` that loops forever in plotlib's ``PLNUMBABS``) is removed by
  ``patches/xfoil/0002-plnumbabs-nonfinite-number.patch``; this path is the safeguard for
  binaries built without it and for any other point that does not terminate.
* **Precision**: the polar file has fixed formats (α 3 decimals, CL/CM 4, CD 5); requested α
  are rounded to 0.001° and the rounded values are reported.
* **Coordinates** are normalised before they are written (:func:`normalise_coordinates`):
  leading edge at the origin, unit chord, Selig order. The transformation is recorded in the
  result settings and a warning is issued when it changed anything.
* **Model-form uncertainty**: :data:`MODEL_FORM` holds the measured XFOIL
  vs experiment errors: Ladson, NASA TM-4074 (XFOIL's NACA 0012, M 0.15, Re 2e6–1.89e7) and
  McGhee, NASA TM-4062 (Eppler 387 from its design ordinates, four low-Re blocks, #202). The
  airfoil selects the benchmark (:func:`airfoil_identity`); results outside the compared
  regimes carry an ``unvalidated`` flag.
"""

from __future__ import annotations

import math
import os
import re
import tempfile
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from aeroforge.solvers.aero.avl import (
    _detect_exe,
    raise_for_subprocess,
    solver_identity,
)
from aeroforge.solvers.base import (
    AnalysisOutput,
    Availability,
    CostClass,
    DomainBound,
    Fidelity,
    Manifest,
    ModelFormUncertainty,
    Quantity,
    RawOutput,
    ResultFlag,
    SolverError,
    SolverInputError,
    ValidationStatus,
    check_domain,
    check_settings_keys,
)
from aeroforge.solvers.execution import (
    BoundedText,
    CancelToken,
    ExecutionContext,
    OutputLimit,
    RunLimits,
    run_subprocess,
)

DEG = math.pi / 180.0
EXECUTABLE = "xfoil"
#: XFOIL versions this adapter was written against and verified with (6.99 sources; menu
#: commands, the polar and boundary-layer dump formats). Any other banner is reported
#: unavailable with its version named.
SUPPORTED_VERSIONS: tuple[str, ...] = ("6.99",)
#: Build record written next to the binary by scripts/build_xfoil.sh: the tarball and every
#: in-repo patch applied, with their SHA-256 (see :func:`build_record`).
BUILD_RECORD_SUFFIX = "-build.txt"
#: The patch that makes a NaN boundary layer print as a fixed-width field instead of looping in
#: the plot library (#200). Builds without it stop the diverging point by the CPU limit.
NONFINITE_PATCH = "0002-plnumbabs-nonfinite-number.patch"


def build_record(exe: Path | str) -> dict[str, str] | None:
    """In-repo patches the XFOIL binary ``exe`` was built with, as {patch file name: SHA-256},
    read from the build record scripts/build_xfoil.sh writes beside it. ``None`` when there is
    no record (a build from before the record existed, or one made another way): which patches
    such a binary carries is then unknown, and callers must not assume any of them."""
    exe = Path(exe)
    rec = exe.with_name(exe.stem + BUILD_RECORD_SUFFIX)
    try:
        text = rec.read_text(encoding="utf-8")
    except (FileNotFoundError, NotADirectoryError):
        return None
    out: dict[str, str] = {}
    for line in text.splitlines():
        parts = line.split()
        if len(parts) == 3 and parts[0] == "patch":
            out[parts[1]] = parts[2]
    return out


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
#: Points whose XFOIL process was stopped by ``RunLimits.cpu_seconds`` while solving them
#: (#200): not converged, not retried; the rest of the sweep ran in a fresh process.
FLAG_POINT_STOPPED = "xfoil.point_timeout"
#: ``nonconvergence`` class of a point whose process was stopped by the CPU limit (#200).
STOPPED_CLASS = "stopped_by_cpu_limit"
#: ``nonconvergence`` classes (from the converged points of the same run, see
#: :func:`classify_nonconvergence`, and :data:`STOPPED_CLASS`); ``""`` for a converged point.
NONCONVERGENCE_CLASSES = ("post_cl_max", "isolated", "beyond_converged_range", STOPPED_CLASS)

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


#: Byte budget of one XFOIL process's standard output (#235). A sweep writes a few hundred kB
#: (0.2–0.8 MB measured for 89–177 angles); a process whose boundary layer has gone NaN writes
#: TRCHEK2 messages at tens of MB/s (1.1–1.2 GB per grit-80 NACA 0012 sweep before #235). A
#: process past the budget is stopped like a diverged one (see :func:`_run_xfoil`).
LOG_MAX_BYTES = 64 << 20
#: Bytes of each process's output kept in its log (head and tail); the middle is counted only.
LOG_KEEP_BYTES = 1 << 20
#: A non-finite number in XFOIL's printed output (gfortran writes ``NaN``).
_NAN = re.compile(r"\bNaN\b")
_BAD_INPUT = ("File OPEN error", "Unrecognized", "not recognized")


class _Watch:
    """Reads XFOIL's standard output line by line while it runs (#235): counts VISCAL's
    ``Convergence failed``, keeps the last iteration line and the first line reporting bad
    input, and asks for the process to be stopped at the first NaN when ``stop_on_nan``."""

    def __init__(self, stop_on_nan: bool) -> None:
        self.stop_on_nan = stop_on_nan
        self.n_failed = 0
        self.last_iter = ""
        self.bad = ""
        self.diverged = False

    def __call__(self, line: str) -> bool:
        if "Convergence failed" in line:
            self.n_failed += 1
        if _ITER_ALPHA.search(line):
            self.last_iter = line
        if not self.bad and any(b in line for b in _BAD_INPUT):
            self.bad = line
        if _NAN.search(line):
            self.diverged = True
            return self.stop_on_nan
        return False


@dataclass
class _Run:
    """One XFOIL process: its log (head and tail, at most ``2·LOG_KEEP_BYTES``), the bytes it
    wrote, why it was stopped early (``"cpu"``: ``RunLimits.cpu_seconds``; ``"diverged"``: a
    NaN in its output; ``"output"``: :data:`LOG_MAX_BYTES`; ``None``: it ran to its end) and
    what :class:`_Watch` saw."""

    log: str
    n_bytes: int
    stop: str | None
    watch: _Watch


@dataclass
class _Totals:
    """Output of all the processes of one run: the first pass's log (head and tail), its
    ``Convergence failed`` count, and the bytes every process wrote (first pass and retries)."""

    log: BoundedText = field(default_factory=lambda: BoundedText(LOG_KEEP_BYTES,
                                                                 LOG_KEEP_BYTES))
    n_failed_first_pass: int = 0
    n_bytes: int = 0


def _run_xfoil(exe: Path, script: str, workdir: Path, limits: RunLimits, cancel: CancelToken,
               log_name: str, *, allow_stop: bool = False) -> _Run:
    """Run one XFOIL process; its log (bounded, see :class:`_Run`) is written to ``log_name``.

    Standard output is read from a pipe as it is written and never held whole (#235). With
    ``allow_stop`` the process is stopped at the first NaN it prints (its boundary layer has
    diverged: every later iteration of that process only repeats it), past
    :data:`LOG_MAX_BYTES`, or by ``RunLimits.cpu_seconds``, and the stop is returned; without
    it, or for any other abnormal end, it raises. gfortran buffers standard output into a
    pipe, so a process stopped by the CPU limit can lose its last few kB; a NaN stop happens
    after the line that triggered it arrived, with everything printed before it."""
    watch = _Watch(stop_on_nan=allow_stop)
    res = run_subprocess([exe], cwd=workdir, limits=limits, cancel=cancel, stdin_text=script,
                         env={**os.environ, "DISPLAY": ""},
                         output_limit=OutputLimit(LOG_MAX_BYTES, LOG_KEEP_BYTES, LOG_KEEP_BYTES,
                                                  watch))
    (workdir / log_name).write_text(res.stdout)
    killed_by_us = res.cancelled or res.timed_out or res.rss_exceeded
    stop: str | None = None
    if allow_stop and not killed_by_us:
        if res.output_stop is not None:
            stop = "diverged" if res.output_stop == "stop_on" else "output"
        elif limits.cpu_seconds is not None and res.cpu_exceeded:
            stop = "cpu"
    if stop is None:
        if res.output_stop == "max_bytes" and not killed_by_us:
            raise SolverError(f"XFOIL wrote more than {LOG_MAX_BYTES} bytes of output and was "
                              f"stopped; log: {workdir / log_name}")
        raise_for_subprocess(res, "XFOIL", limits)
    for bad in _BAD_INPUT:
        if bad in res.stdout:
            k = res.stdout.index(bad)
            raise SolverError(f"XFOIL reported {bad!r}: …{res.stdout[max(k - 300, 0):k + 300]}")
    if watch.bad:
        raise SolverError(f"XFOIL reported: {watch.bad.strip()[:300]}")
    return _Run(res.stdout, res.stdout_bytes or 0, stop, watch)


#: VISCAL's iteration line (xoper.f FORMAT 2020: ``a = F7.3  CL = …``).
_ITER_ALPHA = re.compile(r"\ba =\s*(-?\d+\.\d+)\s+CL =")


def _stopped_alpha(log: str, sequence: Sequence[float], recorded: set[float]) -> float:
    """The α a process stopped by the CPU limit was solving, from ``sequence`` (the angles it
    was given, in order): the later of the α of its last iteration line in the log and the
    angle after the last one it wrote to its polar file (``recorded``; XFOIL closes that file
    after each point, so it is complete). The log can lack its buffered tail, so its last
    iteration line can belong to an earlier angle; the polar file bounds that from below. An
    angle between the two that did not converge is then taken as the stopped one (it is not
    converged either way); the restart reaches the real one and stops again."""
    seq = [round(v, 3) for v in sequence]
    done = [i for i, v in enumerate(seq) if v in recorded]
    i = min(done[-1] + 1, len(seq) - 1) if done else 0
    hits = [round(float(h), 3) for h in _ITER_ALPHA.findall(log)]
    if hits and hits[-1] in seq:
        j = len(seq) - 1 - seq[::-1].index(hits[-1])  # last occurrence (a restart point recurs)
        i = max(i, j)
    return seq[i]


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
    """Identity of the XFOIL that :func:`naca_coordinates` runs."""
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


_LADSON = ("Ladson, NASA TM-4074 (1988) Table I [LADSON-TM4074], benchmark case "
           "ladson1988.naca0012.m015.free (validation/benchmarks, feat/benchmarks); comparison: "
           "tests/test_solvers_xfoil_model_form.py")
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


#: Model-form uncertainty of XFOIL 6.99 against experiment (validation/benchmarks/): relative
#: error ``XFOIL / experiment − 1`` per metric, as the envelope of the compared Reynolds blocks
#: (min and max rounded outward to 0.1 %), with Reynolds sub-bands where the error changes
#: with Re. Measured values (2026-12-10; Re 2.0/3.94/5.97/8.86/11.9/18.9 e6):
#: cl_α +7.34/+10.09/+6.64/+5.93/+4.23/+3.56 %; cd_min −16.29/−19.18/−21.69/−19.37/−17.02/
#: −17.99 %; cl_max +7.75/+12.72/+5.53/(8.86e6 not resolved in the experiment)/+15.40/+17.09 %.
#: cl_α: least-squares slope over the tabulated |α| ≤ 4.3°; cd_min: minimum over |α| ≤ 4.3°
#: (XFOIL in 0.25° steps); cl_max: tabulated maximum, XFOIL in 0.25° steps (peaks 1.2–2.2° late).
LADSON_MODEL_FORM: tuple[ModelFormUncertainty, ...] = (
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

#: Solver settings and airfoil of the Ladson runs (XFOIL's NACA generator, adapter defaults, free
#: transition, Ncrit 9). A NACA 0012 run that differs in any of them is outside that regime.
BENCHMARK_SETTINGS = {"airfoil": ("naca", "0012"), "viscous": True, "npan": 160,
                      "bunching": 1.0, "te_le_ratio": 0.15, "n_crit": 9.0, "xtr_upper": 1.0,
                      "xtr_lower": 1.0}

#: Outputs never compared with experiment in the Ladson comparison.
NOT_BENCHMARKED = ("cm", "cdp", "top_xtr", "bot_xtr")


# ---- Eppler 387, NASA TM-4062 (#202) -------------------------------------------------------------
#: Airfoil identity of coordinate input equal to the TM-4062 design ordinates (:func:`airfoil_identity`).
AIRFOIL_E387_TM4062 = "eppler387_tm4062"
#: Largest coordinate difference [chord] after :func:`normalise_coordinates` at which coordinate
#: input counts as the TM-4062 design ordinates: half the printed resolution (5 decimals).
E387_FINGERPRINT_TOL = 5e-6


def e387_tm4062_coordinates() -> np.ndarray:
    """Eppler 387 design ordinates of NASA TM-4062 Table I, Selig order (TE → upper → LE → lower
    → TE), as printed: the coordinate input the E387 model-form entries were measured with."""
    from aeroforge.solvers.aero._xfoil_benchmarks import E387_TM4062_LOWER, E387_TM4062_UPPER

    up = np.array([[float(x), float(z)] for x, z in E387_TM4062_UPPER])
    lo = np.array([[float(x), float(z)] for x, z in E387_TM4062_LOWER])
    return np.vstack([up[::-1], lo[1:]])


_E387_NORMALISED: np.ndarray | None = None


def airfoil_identity(airfoil: tuple[str, Any]) -> str | None:
    """Which benchmarked airfoil an ``XfoilCase.airfoil`` is, if any.

    ``("naca", d)`` → ``"naca<d>"``. Coordinate input → :data:`AIRFOIL_E387_TM4062` if, after
    :func:`normalise_coordinates` (the adapter's own normalisation, applied to both), it has the
    same points as the TM-4062 design ordinates within :data:`E387_FINGERPRINT_TOL`; otherwise
    ``None``. Only that point set was compared with the experiment: the same shape given by
    other points is panelled from a different spline and counts as another airfoil.
    """
    global _E387_NORMALISED
    kind, val = airfoil
    if kind == "naca":
        return f"naca{val}"
    xy = np.asarray(val, dtype=float)
    if _E387_NORMALISED is None:
        _E387_NORMALISED = normalise_coordinates(e387_tm4062_coordinates())[0]
    ref = _E387_NORMALISED
    if xy.shape == ref.shape:
        try:
            norm, _ = normalise_coordinates(xy)
        except SolverInputError:
            return None
        if float(np.max(np.abs(norm - ref))) <= E387_FINGERPRINT_TOL:
            return AIRFOIL_E387_TM4062
    return None


_MCGHEE = ("McGhee, Walker, Millard, NASA TM-4062 (1988) Table B1 (15 psi, increasing α) "
           "[MCGHEE-TM4062], transcribed in validation/reference/eppler387_tm4062.json; "
           "comparison and pre-registered tolerances: tests/verify_avl_xfoil_e387.py")
_E387_COND = ("Eppler 387, coordinate input equal to the TM-4062 Table I design ordinates "
              "(airfoil_identity 'eppler387_tm4062')",
              "viscous, npan 160, bunching 1, TE/LE 0.15", "free transition, n_crit 9")
#: Measured XFOIL / experiment − 1 per Reynolds block of TM-4062 (2026-12-14, adapter defaults,
#: tests/verify_avl_xfoil_e387.py metrics; the tunnel ran each block at its own Mach number):
#: (Re, M, α range of the compared points [deg], cl_α, cl at α = 0, mean cm, cd min, cd max,
#: cl_max). cl_α: least squares over −2° ≤ α ≤ 4°; cl(0): measured points with |α| ≤ 0.02°;
#: cm: mean over −2…4°; cd: every measured point in −2…4°; cl_max: XFOIL 0…16° in 0.25° steps.
#: Pre-registered tolerances met at R = 200 000 only (cl_α 10 %, cl(0) 0.05, cm 0.010 absolute,
#: cd 20 %/30 %, cl_max 10 %): R = 100 000 exceeds them for cl_α and cl_max, 300 000 and
#: 460 000 for one cd point each.
_E387_MEASURED = (
    (100_000, 0.03, (-1.99, 4.00), 0.11385, 0.07183, -0.04217, -0.14716, -0.04747, 0.10406),
    (200_000, 0.06, (-1.99, 3.99), 0.04927, 0.12778, 0.03307, -0.14211, -0.05254, 0.08773),
    (300_000, 0.09, (-1.00, 4.00), 0.05457, 0.11782, 0.02064, -0.20990, -0.06667, 0.07850),
    (460_000, 0.13, (-1.99, 3.00), 0.05197, 0.10393, 0.01884, -0.20714, -0.04744, 0.06285),
)


def _outward(lo: float, hi: float) -> tuple[float, float]:
    """Round a measured band outward to 0.1 % (as the Ladson bands)."""
    return math.floor(lo * 1000.0 + 1e-9) / 1000.0, math.ceil(hi * 1000.0 - 1e-9) / 1000.0


def _e387_entries() -> tuple[ModelFormUncertainty, ...]:
    out = []
    for re_, mach, (a_lo, a_hi), cla, cl0, cm, cd_lo, cd_hi, clmax in _E387_MEASURED:
        regime = (DomainBound("reynolds", re_, re_, "1", "TM-4062 Reynolds-number block"),
                  DomainBound("mach", mach, mach, "1", "TM-4062 Mach number of that block"))
        lin = (*regime, DomainBound("alpha", a_lo * DEG, a_hi * DEG, "rad",
                                    "measured α of the block in −2…4°"))
        stall = (*regime, DomainBound("alpha", 0.0, 16.0 * DEG, "rad", "sweep 0…16°"))
        zero = (*regime, DomainBound("alpha", 0.0, 0.0, "rad", "α = 0"))
        for metric, (lo, hi), reg in (("cl_alpha", (cla, cla), lin),
                                      ("cl_at_zero_alpha", (cl0, cl0), zero),
                                      ("cm_mean", (cm, cm), lin), ("cd", (cd_lo, cd_hi), lin),
                                      ("cl_max", (clmax, clmax), stall)):
            out.append(ModelFormUncertainty(
                metric, *_outward(lo, hi), reg, _E387_COND, _MCGHEE, 1,
                f"R = {re_:,}, M = {mach:g}: one block, so the band is that block's error "
                "rounded outward to 0.1 % (cd: the range over its points), not an envelope"))
    return tuple(out)


#: Model-form uncertainty of XFOIL 6.99 for the Eppler 387 at low Reynolds number (#202), per
#: TM-4062 block; applies only to E387 runs at that block's (Re, M) and α range.
E387_MODEL_FORM: tuple[ModelFormUncertainty, ...] = _e387_entries()
E387_SETTINGS = {k: v for k, v in BENCHMARK_SETTINGS.items() if k != "airfoil"}
#: Outputs never compared with experiment in the E387 comparison.
E387_NOT_BENCHMARKED = ("cdp", "top_xtr", "bot_xtr")

#: Every model-form entry (the manifest's). Each applies only to its own benchmark's airfoil and
#: settings (:func:`model_form_flags`).
MODEL_FORM: tuple[ModelFormUncertainty, ...] = LADSON_MODEL_FORM + E387_MODEL_FORM


@dataclass(frozen=True)
class _Benchmark:
    airfoil: str  # airfoil_identity
    label: str
    settings: Mapping[str, Any]
    entries: tuple[ModelFormUncertainty, ...]
    not_benchmarked: tuple[str, ...]
    linear_metrics: tuple[str, ...]
    linear_quantities: tuple[str, ...]


_BENCHMARKS = (
    _Benchmark("naca0012", "NACA 0012 (XFOIL's NACA generator), Ladson TM-4074",
               {k: v for k, v in BENCHMARK_SETTINGS.items() if k != "airfoil"},
               LADSON_MODEL_FORM, NOT_BENCHMARKED, ("cl_alpha", "cd_min"), ("cl", "cd")),
    _Benchmark(AIRFOIL_E387_TM4062, "Eppler 387 (TM-4062 design ordinates), McGhee TM-4062",
               E387_SETTINGS, E387_MODEL_FORM, E387_NOT_BENCHMARKED,
               ("cl_alpha", "cm_mean", "cd"), ("cl", "cd", "cm")),
)


def model_form_flags(case: XfoilCase) -> tuple[list[ResultFlag], list[ModelFormUncertainty]]:
    """Model-form flags for one polar: which outputs lie outside the benchmarked regime.

    Returns the flags and the :data:`MODEL_FORM` entries whose regime contains the run (the
    metric-level uncertainties that apply). The airfoil selects the benchmark
    (:func:`airfoil_identity`: XFOIL's NACA 0012 for Ladson TM-4074, the TM-4062 design
    ordinates for the Eppler 387); only that benchmark's entries can apply. Everything outside
    a compared regime — another airfoil, other solver settings, Reynolds or Mach outside the
    compared values — is ``unvalidated``; inside it, the outputs that benchmark never compared
    are ``unvalidated``, and the linear-range outputs at α beyond its compared range are covered
    only by the cl_max metric and flagged.
    """
    outs = ("cl", "cd", "cdp", "cm", "top_xtr", "bot_xtr")
    why = []
    ident = airfoil_identity(case.airfoil)
    bench = next((b for b in _BENCHMARKS if b.airfoil == ident), None)
    have = {"viscous": case.viscous, "npan": case.npan, "bunching": case.bunching,
            "te_le_ratio": case.te_le_ratio, "n_crit": case.n_crit,
            "xtr_upper": case.xtr_upper, "xtr_lower": case.xtr_lower}
    applicable: list[ModelFormUncertainty] = []
    if bench is None:
        shown = case.airfoil if case.airfoil[0] == "naca" else ("coordinates", None)
        why.append(f"airfoil = {shown!r} (compared: "
                   + "; ".join(b.label for b in _BENCHMARKS) + ")")
    else:
        for k, want in bench.settings.items():
            if have[k] != want:
                why.append(f"{k} = {have[k]!r} (compared: {want!r})")
        point = {"reynolds": case.reynolds, "mach": case.mach}
        applicable = [m for m in bench.entries if m.applies(point)]
        if not applicable:
            why.append(f"Re = {case.reynolds:.4g}, M = {case.mach:.4g} outside the compared "
                       f"regime of {bench.label}")
    if why or not applicable or bench is None:
        reason = "; ".join(why) or "no benchmark has been compared"
        return [ResultFlag(
            code="xfoil.outside_benchmark_regime", quantities=outs,
            message=f"XFOIL result outside the regime compared with experiment ({reason}); "
                    "model-form uncertainty unknown (compared regime: "
                    "Manifest.model_form_uncertainty)")], []
    nb = bench.not_benchmarked
    flags = [ResultFlag(code="xfoil.quantity_not_benchmarked", quantities=nb,
                        message=f"{', '.join(nb)} have not been compared with experiment "
                                f"({bench.label}); model-form uncertainty unknown")]
    lin = [m for m in applicable if m.metric in bench.linear_metrics]
    lo = min(b.lo for m in lin for b in m.regime if b.variable == "alpha")
    hi = max(b.hi for m in lin for b in m.regime if b.variable == "alpha")
    a = np.radians(case.alpha_deg)
    out_a = case.alpha_deg[(a < lo - 1e-12) | (a > hi + 1e-12)]
    if out_a.size:
        q = bench.linear_quantities
        flags.append(ResultFlag(
            code="xfoil.alpha_outside_benchmarked_range", quantities=q,
            message=f"{', '.join(q)} at α = {', '.join(f'{v:g}' for v in out_a)}° lie outside "
                    f"the compared linear range [{math.degrees(lo):g}°, {math.degrees(hi):g}°]; "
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
                     "('post_cl_max', 'isolated', 'beyond_converged_range', "
                     "'stopped_by_cpu_limit'), '' if converged"),
        ),
        conventions="α positive nose-up; cm about c/4 nose-up positive; x/c chord-normalised",
        valid_domain=_DOMAIN,
        fidelity=Fidelity.POTENTIAL_FLOW_VISCOUS,
        cost_class=CostClass.SECONDS,
        validation_status=ValidationStatus.NUMERICALLY_VERIFIED,
        known_limitations=(
            "2-D, steady; integral boundary layer with e^N transition; trailing-edge-separated "
            "flow near and beyond cl_max is approximate",
            "polar file precision: α 0.001°, cl/cm 1e-4, cd 1e-5 (fixed formats)",
            "points that do not converge are reported as NaN (never as values)",
            "NACA 5-digit: non-reflexed 210–250 mean lines only (naca.f)",
        ),
        homepage="https://web.mit.edu/drela/Public/web/xfoil/",
        model_form_uncertainty=MODEL_FORM,
        version_source="banner of the executable ('XFOIL Version 6.99')",
    )

    def detect(self) -> Availability:
        try:
            return _detect_exe(EXECUTABLE, r"XFOIL\s+Version\s+(\S+)",
                               supported=SUPPORTED_VERSIONS)
        except Exception as e:  # never raise from detect
            return Availability(False, reason=f"detect failed: {e}")

    def translate(self, model_view: Any, settings: Mapping[str, Any]) -> XfoilCase:
        """Settings: ``alpha`` [rad] (required), ``reynolds`` (required if viscous), ``mach``
        (default 0), ``n_crit``, ``xtr_upper``, ``xtr_lower``, ``viscous``, ``npan``,
        ``bunching``, ``te_le_ratio``, ``iter``, ``retry``, ``retry_step_deg``,
        ``retry_fine_step_deg`` (second retry, 0 = none)."""
        check_settings_keys(self.manifest.id, settings, ("alpha", "reynolds", "mach", *DEFAULTS))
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
        tot = _Totals()
        found, stopped, diverged = self._sweep(case, wd, ctx, tot)
        retried: set[float] = set()
        if case.retry and case.viscous:
            steps = [case.retry_step_deg] + ([case.retry_fine_step_deg]
                                             if case.retry_fine_step_deg > 0 else [])
            a0 = float(case.alpha_deg[int(np.argmin(np.abs(case.alpha_deg)))])
            k = 0
            for j, step in enumerate(steps):
                todo = [float(v) for v in case.alpha_deg
                        if round(v, 3) not in found and round(float(v), 3) not in stopped]
                if j > 0:  # outward on each branch, so that a failed finer retry can end it
                    todo.sort(key=lambda v: (v < a0, abs(v - a0)))  # (first pass: as before)
                dead: set[bool] = set()  # branches (v >= a0) whose finer retries stopped
                for target in todo:
                    up = target >= a0
                    if up in dead:
                        continue
                    ctx.check_deadline()
                    row = self._retry(case, wd, target, found, k, ctx, step, tot)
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
        stp = np.array([round(float(v), 3) in stopped for v in case.alpha_deg])
        div = np.array([diverged.get(round(float(v), 3), "") for v in case.alpha_deg],
                       dtype=object)
        return RawOutput(payload={"rows": rows, "converged": conv, "retried": ret,
                                  "stopped": stp, "diverged": div,
                                  "n_failed_first_pass": tot.n_failed_first_pass,
                                  "stdout_bytes": tot.n_bytes},
                         wall_time_s=time.perf_counter() - t0, log=tot.log.text())

    def _sweep(self, case: XfoilCase, wd: Path, ctx: ExecutionContext, tot: _Totals
               ) -> tuple[dict[float, Any], set[float], dict[float, str]]:
        """The first pass: outward from the α closest to 0, then (``INIT``) the negative branch,
        in one process. If the process is stopped while it solves an angle, the converged
        points in its polar file are kept, the α it was solving is recorded, and the rest of
        the sweep runs in a fresh process that restarts each unfinished branch at its last
        converged α (whose new result is not used). Stops: ``RunLimits.cpu_seconds`` (#200;
        the angle is recorded as stopped and not retried), and a NaN in XFOIL's output or
        output past :data:`LOG_MAX_BYTES` (#235; the angle is recorded as diverged and is
        retried like any other failure). Without the NaN stop, the process went on from the
        diverged state: in the grit-80 NACA 0012 sweeps of #235 (Re 2–6·10⁶) no later angle of
        the positive branch converged and the negative branch converged again 0.75–1° on,
        while the process wrote 1.1–1.2 GB. Each restart removes at least one angle from the
        sweep, so the number of processes is bounded by the number of angles.

        Returns the converged rows by α, the stopped angles and the diverged angles
        (α → ``"diverged"`` or ``"output"``); logs and counts go to ``tot``."""
        up, down = self._branches(case.alpha_deg)
        a0 = up[0]
        pending: list[list[float]] = [[round(v, 3) for v in up], [round(v, 3) for v in down]]
        warm: list[float | None] = [None, None]
        requested = {round(float(v), 3) for v in case.alpha_deg}
        found: dict[float, Any] = {}
        stopped: set[float] = set()
        diverged: dict[float, str] = {}
        k = 0
        while pending[0] or pending[1]:
            ctx.check_deadline()
            sfx = "" if k == 0 else f".{k:02d}"
            pol_name = f"polar{sfx}.txt"
            cmd = [*self._preamble(case, wd), "pacc", pol_name, ""]
            order: list[int] = []
            seq: list[float] = []
            for b in (0, 1):
                if not pending[b]:
                    continue
                if order:
                    cmd.append("init")
                order.append(b)
                w = warm[b]
                path = ([w] if w is not None else []) + pending[b]
                seq += path
                cmd += [f"alfa {v:.3f}" for v in path]
            cmd += ["pacc", "", "quit", ""]
            script = "\n".join(cmd)
            (wd / f"commands{sfx}.txt").write_text(script)
            run = _run_xfoil(case.executable, script, wd, self._limits(ctx), ctx.cancel,
                             f"xfoil{sfx}.log", allow_stop=True)
            tot.log.append(run.log.encode() + b"\n")
            tot.n_failed_first_pass += run.watch.n_failed
            tot.n_bytes += run.n_bytes
            pf = wd / pol_name
            rows = parse_polar(pf.read_text()) if pf.is_file() else np.zeros((0, 7))
            recorded = {round(float(r[0]), 3) for r in rows}
            for r in rows:
                a = round(float(r[0]), 3)
                if a in requested and a not in found:
                    found[a] = r
            if run.stop is None:
                break
            h = _stopped_alpha(run.watch.last_iter, seq, recorded)
            for b in order:
                if warm[b] is not None and h == warm[b] and h not in pending[b]:
                    warm[b] = None  # the restart point itself stopped: restart cold
                    break
                if h in pending[b]:
                    if run.stop == "cpu":
                        stopped.add(h)
                    else:
                        diverged[h] = run.stop
                    pending[b] = pending[b][pending[b].index(h) + 1:]
                    inner = [a for a in found
                             if (a0 <= a < h if b == 0 else h < a < a0)]
                    warm[b] = max(inner, key=lambda a: abs(a - a0)) if inner else None
                    break
                pending[b] = []  # this branch ran to its end before the stop
            k += 1
        return found, stopped, diverged

    def _limits(self, ctx: ExecutionContext) -> RunLimits:
        lim = ctx.limits
        if lim.timeout_s is None:
            return lim
        return RunLimits(timeout_s=max(lim.timeout_s - ctx.elapsed_s(), 0.1),
                         cpu_seconds=lim.cpu_seconds, address_space_bytes=lim.address_space_bytes,
                         max_rss_bytes=lim.max_rss_bytes)

    def _retry(self, case: XfoilCase, wd: Path, target: float, found: Mapping[float, Any],
               k: int, ctx: ExecutionContext, step_deg: float, tot: _Totals):
        """Approach ``target`` in steps of at most ``step_deg`` from the nearest converged α
        between it and 0 (same branch). A process that diverges (NaN) before ``target`` is
        stopped there (#235): the retry has failed. Adds the bytes it wrote to ``tot``."""
        cands = [a for a in found if (a <= target if target >= 0 else a >= target)
                 and abs(a) <= abs(target) + 1e-9]
        start = max(cands, key=lambda a: -abs(a - target)) if cands else 0.0
        n = max(math.ceil(abs(target - start) / step_deg), 1)
        path = [round(start + (target - start) * j / n, 3) for j in range(0, n + 1)]
        name = f"retry{k:03d}.txt"
        cmd = [*self._preamble(case, wd), "pacc", name, ""]
        cmd += [f"alfa {v:.3f}" for v in path] + ["pacc", "", "quit", ""]
        run = _run_xfoil(case.executable, "\n".join(cmd), wd, self._limits(ctx), ctx.cancel,
                         f"retry{k:03d}.log", allow_stop=True)
        tot.n_bytes += run.n_bytes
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
            "nonconvergence": classify_nonconvergence(case.alpha_deg, rows[:, 1], conv,
                                                      raw.payload.get("stopped")),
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
        stp = np.asarray(raw.payload.get("stopped", np.zeros(conv.size, bool)), bool)
        if stp.any():
            at = ", ".join(f"{v:g}" for v in case.alpha_deg[stp])
            flags.append(ResultFlag(
                code=FLAG_POINT_STOPPED, quantities=("cl", "cd", "cdp", "cm", "top_xtr",
                                                     "bot_xtr"), status="unconverged",
                message=f"the XFOIL process was stopped by the CPU-time limit "
                        f"(RunLimits.cpu_seconds) while it solved α = {at}°: not converged, "
                        "values NaN, not retried; the other points come from a fresh process "
                        "restarted at the last converged α of the branch"))
        div = np.asarray(raw.payload.get("diverged", np.full(conv.size, "")), dtype=object)
        for why, what in (("diverged", "printed NaN (its boundary layer diverged)"),
                          ("output", f"wrote more than {LOG_MAX_BYTES} bytes")):
            at = case.alpha_deg[div == why]
            if at.size:
                warnings.append(
                    f"the first-pass XFOIL process {what} while it solved α = "
                    f"{', '.join(f'{v:g}' for v in at)}°; it was stopped there and the sweep "
                    "went on in a fresh process restarted at the last converged α of the branch "
                    "(these angles were then retried like any other failure)")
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


def classify_nonconvergence(alpha_deg: np.ndarray, cl: np.ndarray, conv: np.ndarray,
                            stopped: np.ndarray | None = None) -> np.ndarray:
    """Class of each non-converged point from the converged points of the same run (#62).

    Branches as the sweep runs them: α ≥ α₀ and α < α₀, α₀ the requested angle closest to 0.
    For a failed point at α on a branch, with the converged points of that branch between α₀
    and α ("inner") and beyond α ("outer"):

    * ``isolated``: converged points on both sides (inner and outer non-empty);
    * ``post_cl_max``: no outer converged point, and the inner converged c_l reached its
      extreme (the maximum on the positive branch, the minimum on the negative one) before the
      last inner point, or the failure lies beyond that extreme (|c_l| stopped growing);
      XFOIL's own stall, a legitimate failure of its viscous solution;
    * ``beyond_converged_range``: otherwise (no outer converged point and no extremum yet);
    * :data:`STOPPED_CLASS`: where ``stopped`` is True (the process was stopped by the CPU
      limit while solving the point, #200), whatever the neighbours.

    Returns a string array of classes, ``""`` where converged. Uses only the run's own
    outputs: no threshold on α or Re.
    """
    a = np.asarray(alpha_deg, dtype=float)
    cl = np.asarray(cl, dtype=float)
    conv = np.asarray(conv, dtype=bool)
    stp = (np.zeros(a.size, bool) if stopped is None
           else np.asarray(stopped, dtype=bool) & ~conv)
    out = np.full(a.size, "", dtype="<U24")
    if a.size == 0:
        return out
    a0 = a[int(np.argmin(np.abs(a)))]
    out[stp] = STOPPED_CLASS
    for i in np.nonzero(~conv & ~stp)[0]:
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
