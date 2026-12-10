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
  outward in both directions with ``INIT`` between branches; each failed point is retried once
  in a fresh process approached in 0.25° steps from the nearest converged α on its branch.
* **Precision**: the polar file has fixed formats (α 3 decimals, CL/CM 4, CD 5); requested α
  are rounded to 0.001° and the rounded values are reported.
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

from aeroforge.solvers.aero.avl import BENCHMARK_MACHINE, _detect_exe
from aeroforge.solvers.base import (
    AnalysisOutput,
    Availability,
    CostClass,
    CostModel,
    CostTerm,
    DomainBound,
    Fidelity,
    Manifest,
    Quantity,
    RawOutput,
    ResourceEstimate,
    SolverCancelledError,
    SolverError,
    SolverInputError,
    SolverTimeoutError,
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
}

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
    warnings: list[str] = field(default_factory=list)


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
    if res.cancelled:
        raise SolverCancelledError("XFOIL run cancelled (process group killed)")
    if res.timed_out:
        raise SolverTimeoutError(f"XFOIL exceeded {limits.timeout_s} s and was killed")
    if res.returncode != 0:
        raise SolverError(f"XFOIL exited with status {res.returncode}: {res.stderr[-2000:]}")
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
        version_source="banner of the executable ('XFOIL Version 6.99')",
    )

    def detect(self) -> Availability:
        try:
            return _detect_exe(EXECUTABLE, r"XFOIL\s+Version\s+(\S+)")
        except Exception as e:  # never raise from detect
            return Availability(False, reason=f"detect failed: {e}")

    def estimate(self, case: XfoilCase) -> ResourceEstimate:
        """Pre-run resource estimate for a translated case (D-018; see :data:`COST_MODEL`)."""
        return COST_MODEL.estimate(npan=case.npan, n_points=int(case.alpha_deg.size))

    def translate(self, model_view: Any, settings: Mapping[str, Any]) -> XfoilCase:
        """Settings: ``alpha`` [rad] (required), ``reynolds`` (required if viscous), ``mach``
        (default 0), ``n_crit``, ``xtr_upper``, ``xtr_lower``, ``viscous``, ``npan``,
        ``bunching``, ``te_le_ratio``, ``iter``, ``retry``, ``retry_step_deg``."""
        av = self.detect()
        if not av.available or av.location is None:
            raise SolverInputError(f"XFOIL unavailable: {av.reason}")
        spec, label = _airfoil_spec(model_view)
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
        return XfoilCase(
            airfoil=spec, label=label, alpha_deg=a, reynolds=re_, mach=mach,
            n_crit=float(s["n_crit"]), xtr_upper=float(s["xtr_upper"]),
            xtr_lower=float(s["xtr_lower"]), viscous=viscous, npan=npan,
            bunching=float(s["bunching"]), te_le_ratio=float(s["te_le_ratio"]),
            iter=int(s["iter"]), retry=bool(s["retry"]),
            retry_step_deg=float(s["retry_step_deg"]), executable=Path(av.location),
            version=av.version)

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
            for k, target in enumerate(v for v in case.alpha_deg if round(v, 3) not in found):
                ctx.check_deadline()
                row = self._retry(case, wd, target, found, k, ctx)
                if row is not None:
                    found[round(target, 3)] = row
                    retried.add(round(target, 3))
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
               k: int, ctx: ExecutionContext):
        """Approach ``target`` from the nearest converged α between it and 0 (same branch)."""
        cands = [a for a in found if (a <= target if target >= 0 else a >= target)
                 and abs(a) <= abs(target) + 1e-9]
        start = max(cands, key=lambda a: -abs(a - target)) if cands else 0.0
        n = max(math.ceil(abs(target - start) / case.retry_step_deg), 1)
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
            "reynolds": np.full(conv.size, case.reynolds), "mach": np.full(conv.size, case.mach),
        }
        units = {k: "1" for k in vals}
        units.update(alpha="rad", converged="-", retried="-")
        warnings: list[str] = []
        nf = int((~conv).sum())
        if nf:
            bad = ", ".join(f"{v:g}" for v in case.alpha_deg[~conv])
            warnings.append(f"{nf} of {conv.size} points did not converge (alpha_deg: {bad}); "
                            "reported as NaN")
        nr = int(raw.payload["retried"].sum())
        if nr:
            warnings.append(f"{nr} points converged only in the retry pass (approached in "
                            f"{case.retry_step_deg}° steps from a converged neighbour)")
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
            domain_warnings=check_domain(
                self.manifest.valid_domain,
                {"alpha": vals["alpha"], "mach": vals["mach"],
                 **({"reynolds": vals["reynolds"]} if case.viscous else {})}),
            settings={"airfoil": case.label, "npan": case.npan, "bunching": case.bunching,
                      "te_le_ratio": case.te_le_ratio, "iter": case.iter,
                      "n_crit": case.n_crit, "xtr_upper": case.xtr_upper,
                      "xtr_lower": case.xtr_lower, "viscous": case.viscous,
                      "retry": case.retry, "alpha_deg_rounded": case.alpha_deg.tolist()},
        )


def polar(airfoil: Any, alpha: Sequence[float], **settings: Any) -> AnalysisOutput:
    """Convenience: run one XFOIL polar through the framework (temporary work directory)."""
    from aeroforge.solvers.registry import execute

    return execute(XfoilAdapter(), airfoil, {"alpha": list(alpha), **settings})
