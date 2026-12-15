"""AVL 3.52 (Athena Vortex Lattice, M. Drela & H. Youngren) subprocess adapter.

AVL is run as a separate program (GPL-2.0-or-later, built project-locally by
``scripts/build_avl.sh``; never linked, never redistributed). Everything below about AVL's
input format, axes and outputs was read from the 3.52 sources and ``avl_doc`` shipped in the
official tarball (``aoutput.f`` DERMATS/DERMATB, ``aoutmrf.f``, ``aero.f``, ``amake.f``,
``aoper.f`` OPTGET); see docs/modules/avl-xfoil.md.

Pipeline: canonical model → :class:`AvlGeometry` (``.avl`` text, plus ``AFILE`` coordinate
files) → command script on stdin → machine-readable (``MRF``) output files → AeroForge
coefficients and derivatives in SI/radians.

Conventions (docs/conventions.md):

* **Geometry**: AVL geometry axes are x aft, y right, z up = AeroForge structural frame; LE
  points, chords and the moment reference pass through unchanged. Section twist → ``Ainc``
  [deg] (AVL tilts the camber-line normals; the lattice stays on the untwisted chord plane).
* **Outputs**: AVL's default "standard" orientation (X fwd, Y right, Z down) is used, so the
  body-axis totals ``CXtot, CYtot, CZtot, Cltot, Cmtot, Cntot`` are AeroForge body (FRD)
  coefficients about ``Xref, Yref, Zref`` (= ``moment_ref_struct``). ``CL``/``CD`` are
  recomputed from body forces exactly as the AeroSandbox adapters do
  (``CL = CX sin α − CZ cos α``, ``CD = −CX cos α − CZ sin α``) and checked against AVL's own
  ``CLtot``/``CDtot``.
* **Rates**: the OPER option ``O → R`` is toggled so that the run-case rates are body-axis
  ``p̂ = pb/2V, q̂ = qc̄/2V, r̂ = rb/2V`` (AVL's default is stability axes).
* **Derivatives** come from AVL's analytic body-axis matrix (``SB``): derivatives with respect
  to the body velocity components ``u, v, w`` (per unit ``/V``), the body rates (per unit
  non-dimensional rate) and the control variables (per degree). α and β derivatives follow
  from ``(u, v, w)/V = (cos α cos β, sin β, sin α cos β)`` (AVL ``VINFAB``: the freestream is
  ``(cos α cos β, −sin β, sin α cos β)`` in geometry axes, so AVL's β equals AeroForge's).
* **Controls**: AVL rotates a control surface by the right-hand rule about its hinge vector
  (``avl_doc``: "+ deflection is + rotation about hinge vector by righthand rule"). With the
  default hinge vector (along the hinge line from the inboard to the outboard section) the
  trailing edge moves along ``ĥ × x̂``. For each canonical surface the adapter computes that
  direction and by default sets AVL's ``gain = ±1`` so that the AVL control variable equals the AeroForge
  deflection in degrees (elevator/flap TE down, right aileron TE down, rudder TE left). For a
  fin defined root→tip along +z, ``ẑ × x̂ = +ŷ`` (TE right), so the rudder gain is **−1**.
  ``SgnDup`` is +1 for symmetric and −1 for antisymmetric surfaces (``amake.f``: the duplicate
  gets ``−gain·SgnDup`` about the mirrored hinge vector). AVL hinge moments are the
  generalised forces of the control variable (``aero.f``: Σ moment about the hinge vector ×
  gain), so with these gains they are positive in the AeroForge-positive deflection direction.
* **Components**: surfaces that join (a root or tip chord lying on another surface: T- or
  cruciform tail, winglet, fin on a wing) share one AVL ``COMPONENT`` index
  (:func:`junction_components`), as avl_doc prescribes; otherwise AVL's finite vortex core acts
  across the junction and the result depends on the lattice.
"""

from __future__ import annotations

import itertools
import math
import os
import re
import tempfile
import time
from collections.abc import Mapping, Sequence
from copy import copy
from dataclasses import dataclass, field, replace
from functools import cache
from pathlib import Path
from typing import Any

import numpy as np

from aeroforge.portable.files import change_time_ns
from aeroforge.solvers.aero import translate as _translate
from aeroforge.solvers.aero._asb import (
    CONTROL_ROLES,
    FlightCondition,
    Reference,
    body_to_stability,
    body_to_wind,
)
from aeroforge.solvers.aero.translate import mirroring as mirroring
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
    SolverCancelledError,
    SolverError,
    SolverInputError,
    SolverTimeoutError,
    ValidationStatus,
    check_domain,
    check_settings_keys,
)
from aeroforge.solvers.execution import (
    ExecutionContext,
    RunLimits,
    SubprocessResult,
    executable_sha256,
    find_executable,
    run_subprocess,
    script_targets,
)

DEG = math.pi / 180.0
EXECUTABLE = "avl"
#: AVL versions this adapter was written against and verified with (the input format, the OPER
#: menu commands and the output layout were read from the 3.52 sources). Any other banner is
#: reported unavailable with its version named: older builds on PATH (e.g. 3.32) reject commands
#: the adapter sends.
SUPPORTED_VERSIONS: tuple[str, ...] = ("3.52",)

#: Version of the AeroForge → AVL translation (this module's geometry, lattice, control and
#: reference-frame mapping and its output normalisation). Bump it whenever a change can alter
#: the numbers a given model produces; it is part of every AVL result's ``solver_identity`` and
#: of the AVL aero-table key (``database.py``: ``canonical:avl-translate/<version>:<model sha>``
#: plus the executable SHA-256 in the settings blob). It is deliberately separate from the
#: AeroSandbox translation version (``translate.TRANSLATION_VERSION``, added by PR #20), so
#: that a change to one translation never invalidates, or silently reuses, tables of the other.
#: History: ``"1"`` = PR #34; ``"2"`` = a section inserted at a control-surface break between two
#: different airfoils carries their blended mean line instead of the nearer airfoil (#173);
#: ``"3"`` = sections inserted where AVL's chord-weighted interpolation departs from the model's
#: linear-η incidence and camber by more than :data:`SECTION_INTERP_TOL_DEG` (#176, #204),
#: blended mean lines formed from AVL's own reading of the end airfoils (GETCAM), and one
#: ``AFILE`` per airfoil key even when keys shorten to the same file name (#208).
#: Version 4 adds optional section slopes, plain flap effectiveness and fuselage pitch.
#: Version 5 marks observed orders below the existing round-off floor undefined.
#: Version 6 adds optional finite-lattice normalisation for sealed control gains.
TRANSLATION_VERSION = "6"

#: AeroForge coefficient names derived from AVL (all dimensionless).
COEFFS = ("CL", "CD", "CY", "Cl", "Cm", "Cn")
DERIV_VARS = (("alpha", "1/rad"), ("beta", "1/rad"), ("p", "1"), ("q", "1"), ("r", "1"))

#: Default lattice: 12 chordwise and 24 spanwise vortices per surface half, cosine spacing both
#: ways (Cspace = Sspace = 1). Single wings: within 0.2 % of the 16 × 48 lattice on CL_α, x_np,
#: Cl_p, Cm_q. Wing + tail (tests/aero_canonical
#: ``conventional``, α = 2°, V = 30 m/s): x_np 0.817 m against 0.849 m in the lattice-independent
#: limit (−0.032 m, −2.4 % c̄), CL_α −0.9 %, Cm_q −0.9 %. The cause is AVL's finite vortex core
#: between components (radius VRCOREW = 2 × the strip width of the influencing vortex, aic.f,
#: avl.f defaults), not the resolution of the loading: with a 1e-4 core x_np stays within
#: 0.8489–0.8492 m from the 6 × 12 to the 16 × 48 and 8 × 96 lattices, while the default core
#: gives 0.797 → 0.845 m over the same refinement. Every run therefore carries a lattice-refinement error indicator
#: (:data:`CONVERGENCE_DEFAULTS`). ``vortex_core`` = (VRCOREC, VRCOREW) overrides AVL's core
#: scale factors (``CORE`` keyword); ``None`` keeps AVL's defaults (0, 2).
#: ``allow_uncored_overlap``: accept a result for two surfaces that overlap
#: inside the un-cored band (:data:`UNCORED_REL`) with lattices that do not coincide; such a
#: result carries :data:`FLAG_UNCORED_OVERLAP` (status ``unverified``). Default: rejected.
DEFAULT_OPTIONS: dict[str, Any] = {
    "nchord": 12,
    "cspace": 1.0,
    "nspan": 24,
    "sspace": 1.0,
    "nspan_by_surface": {},
    "vortex_core": None,
    "allow_uncored_overlap": False,
}

#: Experimental assumptions are separate from the mesh settings that an
#: AeroSandbox adapter can drop with a warning when switching solvers.
CORRECTION_DEFAULTS: dict[str, Any] = {
    "claf_by_airfoil": {},
    "sealed_plain_flaps": False,
    "slender_body_pitch": False,
    "join_partial_tails": False,
    "trailing_leg_forces": False,
}


def _resolved_options(options: Mapping[str, Any] | None) -> dict[str, Any]:
    """Snapshot option values so editing a result cannot change the next deck."""
    if options is not None and not isinstance(options, Mapping):
        raise SolverInputError("AVL options must be a mapping")
    values = {**DEFAULT_OPTIONS, **CORRECTION_DEFAULTS}
    if options:
        unknown = sorted(str(k) for k in options if k not in values)
        if unknown:
            raise SolverInputError(f"AVL: unknown option(s) {unknown}")
        values.update(options)
    # Both keyed options map ids to scalars. The core pair can be a list.
    return {k: dict(v) if isinstance(v, Mapping) else copy(v) for k, v in values.items()}


#: What ``<q>_num_err`` is: an indicator of the discretisation error, not a
#: bound. Reported in ``settings["lattice_study"]["num_err_kind"]``. See
#: :func:`lattice_error_2d`.
NUM_ERR_KIND = "indicator"

#: Study lattices as (nchord divisor, nspan divisor) of the reported lattice: the coupled
#: sequence (/4, /2) of :func:`lattice_error`, then nchord alone and nspan alone halved
#: (:func:`lattice_error_2d`, #39).
STUDY_LEVELS: tuple[tuple[int, int], ...] = ((4, 4), (2, 2), (2, 1), (1, 2))

#: Lattice-refinement study run with every AVL case (numerical error estimate), unless
#: ``settings["convergence"] = False``. The case is also solved on the lattice halved once and
#: twice in both directions (``nchord``, ``nspan`` and every ``nspan_by_surface`` / 2 and / 4,
#: refinement ratio r = 2) and halved once in each direction alone (:data:`STUDY_LEVELS`), and
#: every scalar output gets a discretisation-error indicator of the reported (finest) value
#: (an indicator, not a bound: see :func:`lattice_error_2d`). Cost, measured with 7 conditions
#: and derivatives: Navion 16 × 32, 19.3 s without the study, 31.2 s with it; a single wing
#: 12 × 24, 0.63 s and 1.06 s. The two one-direction lattices (N/2 vortices each) are most
#: of it.
#: Tolerances, fixed before the first run: a quantity is *converged* when its indicator is at
#: most ``rel_tol`` × |value| (floor ``abs_floor``) or, for neutral points, ``xnp_tol_cbar`` ×
#: c̄. They are half of the tightest
#: AVL ↔ AeroSandbox model-form tolerances (2 % on CL_α, 2 % c̄ on x_np, tests/cross_aero.py),
#: so discretisation cannot consume more than half of a cross-validation tolerance.
CONVERGENCE_DEFAULTS: dict[str, Any] = {"rel_tol": 0.01, "abs_floor": 1e-4,
                                        "xnp_tol_cbar": 0.01}
#: The AVL ↔ AeroSandbox model-form tolerance on CL_α (2 %, ``STAB_TOL`` in tests/cross_aero.py)
#: that the study tolerances are half of; also sets :data:`NP_COND_MAX`.
MODEL_FORM_TOL_CLA = 0.02

#: Accepted range of the CORE scale factors (AVL's OPER option clamps: aoper.f CC 0-5, CW 0-10).
_CORE_RANGE = ((0.0, 5.0), (0.0, 10.0))


# ---------------------------------------------------------------------------------------------
# geometry model
# ---------------------------------------------------------------------------------------------
@dataclass
class AvlControl:
    """One ``CONTROL`` line: name, gain [deg/var], x/c hinge, hinge vector, SgnDup."""

    name: str
    gain: float
    xhinge: float
    hvec: tuple[float, float, float] = (0.0, 0.0, 0.0)
    sgn_dup: float = 1.0


@dataclass
class AvlSection:
    le: tuple[float, float, float]
    chord: float
    ainc_deg: float
    airfoil: tuple[str, str]  # ("naca", "2412") or ("afile", "<file name>")
    controls: list[AvlControl] = field(default_factory=list)
    #: Written by :func:`aircraft_to_avl` only to make AVL's spanwise interpolation follow the
    #: model (:data:`SECTION_INTERP_TOL_DEG`); not a model section or a control break.
    inserted: bool = False
    claf: float = 1.0  # section lift slope / (2π per radian)


@dataclass
class AvlSurface:
    name: str
    sections: list[AvlSection]
    duplicate: bool  # YDUPLICATE 0.0
    nchord: int
    cspace: float
    nspan: int
    sspace: float
    component: int


@dataclass
class AvlGeometry:
    """Neutral representation of an ``.avl`` file plus airfoil coordinate files."""

    title: str
    mach: float
    reference: Reference
    surfaces: list[AvlSurface]
    airfoil_files: dict[str, np.ndarray] = field(default_factory=dict)
    #: AVL control-variable names in declaration order (AVL's D1, D2, …).
    control_names: list[str] = field(default_factory=list)
    #: AVL control-variable name → canonical role (kind).
    control_roles: dict[str, str] = field(default_factory=dict)
    #: Signed AVL gains, including the optional plain-flap effectiveness ratio.
    control_gain_sign: dict[str, float] = field(default_factory=dict)
    #: AVL control-variable name → canonical control key: surface id, or ``<id>:<channel>``
    #: for the channels of an elevon / ruddervator (same keys as the AeroSandbox adapters).
    control_ids: dict[str, str] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    #: Structured caveats of the translation (e.g. :data:`FLAG_IN_PLANE_MIRROR`), copied to the
    #: result flags whether or not the lattice study runs.
    flags: list[ResultFlag] = field(default_factory=list)
    #: (VRCOREC, VRCOREW) written as AVL ``CORE`` (SRCORE 1.0 = avl.f default); None = defaults.
    vortex_core: tuple[float, float] | None = None
    #: Pairs of surfaces overlapping inside the un-cored band: ``a``, ``b``,
    #: ``distance`` [m], ``coincide`` (lattices coincide in projection), ``mismatch`` and ``tol``
    #: [m] (:func:`lattices_coincide`). Checked by the adapter after the run.
    uncored_overlaps: list[dict[str, Any]] = field(default_factory=list)
    #: Identity of the program that generated airfoil ordinates (XFOIL for NACA 5-digit
    #: sections), or None.
    ordinate_generator: dict[str, Any] | None = None
    #: Bodies of the model the deck leaves out (AVL models lifting surfaces only).
    ignored_bodies: list[str] = field(default_factory=list)
    #: External, isolated fuselage contribution to Cm_alpha [1/rad], if requested.
    body_cm_alpha: float | None = None
    #: Per surface: sections inserted for AVL's spanwise interpolation and the largest
    #: remaining deviation from the model (:func:`interpolation_deviation`), see
    #: :data:`SECTION_INTERP_TOL_DEG`.
    section_interp: dict[str, dict[str, Any]] = field(default_factory=dict)

    @property
    def n_vortex(self) -> int:
        """Horseshoe-vortex count AVL will build (both halves of duplicated surfaces)."""
        return sum(s.nchord * s.nspan * (2 if s.duplicate else 1) for s in self.surfaces)

    def to_avl_text(self) -> str:
        """AVL input file text (format per ``avl_doc``; free-format numbers)."""
        r = self.reference
        xr, yr, zr = r.moment_ref_struct
        lines = [
            self.title.replace("|", "/")[:60] or "aeroforge",
            f"{self.mach:.8g}                 | Mach",
            "0 0 0.0                 | iYsym iZsym Zsym",
            f"{r.S:.12g} {r.cbar:.12g} {r.b:.12g}  | Sref Cref Bref",
            f"{xr:.12g} {yr:.12g} {zr:.12g}  | Xref Yref Zref",
        ]
        if self.vortex_core is not None:
            vc, vw = self.vortex_core
            lines += ["CORE", f"{vc:.8g} {vw:.8g} 1.0   | VRCOREC VRCOREW SRCORE"]
        for s in self.surfaces:
            lines += ["#", "SURFACE", s.name,
                      f"{s.nchord} {s.cspace:.6g} {s.nspan} {s.sspace:.6g}",
                      "COMPONENT", str(s.component)]
            if s.duplicate:
                lines += ["YDUPLICATE", "0.0"]
            for sec in s.sections:
                x, y, z = sec.le
                lines += ["SECTION",
                          f"{x:.12g} {y:.12g} {z:.12g} {sec.chord:.12g} {sec.ainc_deg:.12g}"]
                kind, val = sec.airfoil
                lines += (["NACA", val] if kind == "naca" else ["AFILE", val])
                if sec.claf != 1.0:
                    lines += ["CLAF", f"{sec.claf:.12g}"]
                for c in sec.controls:
                    hx, hy, hz = c.hvec
                    lines += ["CONTROL",
                              f"{c.name} {c.gain:.6g} {c.xhinge:.12g} {hx:.6g} {hy:.6g} {hz:.6g}"
                              f" {c.sgn_dup:.6g}"]
        return "\n".join(lines) + "\n"

    def write(self, workdir: Path, name: str = "model.avl") -> Path:
        for fname, xy in self.airfoil_files.items():
            with open(workdir / fname, "w") as f:
                f.write(fname + "\n")
                for x, y in xy:
                    f.write(f"{x:.10f} {y:.10f}\n")
        p = workdir / name
        p.write_text(self.to_avl_text())
        return p


#: Points AVL reads from one airfoil file (ainput.f ``IBX``); beyond it airutil.f READBL
#: stops the program ("READBL: Too many airfoil points. Increase IBX").
AVL_AFILE_MAX_POINTS = 300

#: Camber stations of AVL's GETCAM (airutil.f, ``NIN = 50`` in ainput.f).
_GETCAM_N = 50


def _avl_spline(x: np.ndarray, s: np.ndarray) -> np.ndarray:
    """spline.f SEGSPL: dX/dS of a cubic spline with zero third derivative at both ends of
    every segment (segments split at repeated S, SPLIND with XS1 = XS2 = −999)."""
    xs = np.empty_like(x)
    breaks = [0, *(i + 1 for i in range(1, len(s) - 2) if s[i] == s[i + 1]), len(s)]
    for i0, i1 in itertools.pairwise(breaks):
        xx, ss = x[i0:i1], s[i0:i1]
        n = len(xx)
        a, b, c, d = np.zeros(n), np.zeros(n), np.zeros(n), np.zeros(n)
        dsm, dsp = ss[1:-1] - ss[:-2], ss[2:] - ss[1:-1]
        b[1:-1], a[1:-1], c[1:-1] = dsp, 2.0 * (dsm + dsp), dsm
        d[1:-1] = 3.0 * ((xx[2:] - xx[1:-1]) * dsm / dsp + (xx[1:-1] - xx[:-2]) * dsp / dsm)
        a[0], c[0], d[0] = 1.0, 1.0, 2.0 * (xx[1] - xx[0]) / (ss[1] - ss[0])
        b[-1], a[-1], d[-1] = 1.0, 1.0, 2.0 * (xx[-1] - xx[-2]) / (ss[-1] - ss[-2])
        if n == 2:
            a[-1], d[-1] = 2.0, 3.0 * (xx[-1] - xx[-2]) / (ss[-1] - ss[-2])
        for k in range(1, n):  # TRISOL
            c[k - 1] /= a[k - 1]
            d[k - 1] /= a[k - 1]
            a[k] -= b[k] * c[k - 1]
            d[k] -= b[k] * d[k - 1]
        d[-1] /= a[-1]
        for k in range(n - 2, -1, -1):
            d[k] -= c[k] * d[k + 1]
        xs[i0:i1] = d
    return xs


def _avl_spline_eval(ss: float, x: np.ndarray, xs: np.ndarray, s: np.ndarray
                     ) -> tuple[float, float, float]:
    """spline.f SEVAL, DEVAL, D2VAL at ``ss``: (X, dX/dS, d²X/dS²)."""
    i = min(max(int(s.searchsorted(ss, side="right")), 1), len(s) - 1)
    ds = s[i] - s[i - 1]
    t = (ss - s[i - 1]) / ds
    cx1 = ds * xs[i - 1] - x[i] + x[i - 1]
    cx2 = ds * xs[i] - x[i] + x[i - 1]
    val = t * x[i] + (1.0 - t) * x[i - 1] + (t - t * t) * ((1.0 - t) * cx1 - t * cx2)
    der = (x[i] - x[i - 1] + (1.0 - 4.0 * t + 3.0 * t * t) * cx1 + t * (3.0 * t - 2.0) * cx2) / ds
    dd = ((6.0 * t - 4.0) * cx1 + (6.0 * t - 2.0) * cx2) / ds**2
    return float(val), float(der), float(dd)


def avl_camber(xy: np.ndarray, nc: int = _GETCAM_N) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """The camber line AVL 3.52 takes from airfoil coordinates (airutil.f GETCAM with NORMIT).

    ``xy``: (N, 2) coordinates in the file's order (TE → upper → LE → lower → TE). The contour
    is splined in arc length, the leading edge is the spline's leftmost point (LEFIND), the
    shape is scaled to unit chord from that point to the trailing-edge midpoint without
    rotation (NORMIT), and the camber is the mean of the upper and lower surfaces at ``nc``
    cosine-spaced x (SINVRT, each station started from the previous one). Returns (x, camber,
    thickness) in chord units, x from 0 to 1. The blended sections of :func:`aircraft_to_avl`
    are formed from this, so that a deck blends the camber AVL actually reads.
    """
    x, y = (np.asarray(xy, dtype=float)[:, k].copy() for k in (0, 1))
    s = np.concatenate([[0.0], np.cumsum(np.hypot(np.diff(x), np.diff(y)))])
    xp, yp = _avl_spline(x, s), _avl_spline(y, s)
    i0 = next((i for i in range(1, len(x)) if x[i] > x[i - 1]), len(x))
    sle, sref = s[i0 - 1], s[-1] - s[0]
    for _ in range(20):  # LEFIND: dX/dS = 0
        _, d1, d2 = _avl_spline_eval(sle, x, xp, s)
        dsle = -d1 / d2
        sle += dsle
        if abs(dsle) / sref < 1e-5:
            break
    else:
        sle = s[i0 - 1]
    xle = _avl_spline_eval(sle, x, xp, s)[0]
    dn = 1.0 / (0.5 * (x[0] + x[-1]) - xle)
    x, y, s, sle = (x - xle) * dn, y * dn, s * dn, sle * dn
    xle, yle = _avl_spline_eval(sle, x, xp, s)[0], _avl_spline_eval(sle, y, yp, s)[0]
    xte = 0.5 * (x[0] + x[-1])
    xc, yc, tc = np.empty(nc), np.empty(nc), np.empty(nc)
    xc[0], yc[0], tc[0] = xle, yle, 0.0
    su, sl = sle - 0.01, sle + 0.01
    sref = s[-1] - s[0]

    def sinvrt(si: float, xi: float) -> float:
        for _ in range(10):
            v, d1, _ = _avl_spline_eval(si, x, xp, s)
            dsi = -(v - xi) / d1
            si += dsi
            if abs(dsi / sref) < 1e-5:
                break
        return si

    for i in range(1, nc):
        xout = xle + (xte - xle) * 0.5 * (1.0 - math.cos(math.pi * i / (nc - 1)))
        su, sl = sinvrt(su, xout), sinvrt(sl, xout)
        yu, yl = _avl_spline_eval(su, y, yp, s)[0], _avl_spline_eval(sl, y, yp, s)[0]
        xc[i], yc[i], tc[i] = xout, 0.5 * (yu + yl), yu - yl
    return xc, yc, tc


#: Largest deviation [deg] allowed between AVL's spanwise interpolation of a deck and the
#: model's (issues #176, #204).
#:
#: The model interpolates incidence (twist) and the mean line linearly in the y–z arc length
#: η between its sections (docs/modules/geometry.md, "Lofting"). Between two deck sections
#: L, R AVL interpolates chord-weighted (amake.f 3.52): a strip at fraction F gets incidence
#: atan2((1−F) c_L sin a_L + F c_R sin a_R, (1−F) c_L cos a_L + F c_R cos a_R) and camber-line
#: slope ((1−F) c_L s_L + F c_R s_R)/c(F), with c(F) linear. Against linear interpolation the
#: slope differs by exactly F(1−F)(c_L − c_R)(s_L − s_R)/c(F), and for small angles the
#: incidence by the same expression in a_L − a_R. Splitting an interval into n reduces both
#: by 1/n² (each factor (c_L − c_R) and (a_L − a_R) by 1/n).
#: :func:`aircraft_to_avl` therefore inserts sections carrying the model's values wherever
#: :func:`interpolation_deviation` (|incidence difference| + max over x/c of |slope
#: difference|, exact for the incidence) exceeds this tolerance.
#:
#: Basis of 0.01°: a local change δ of incidence shifts the zero-lift angle by a
#: positively weighted average of δ (lifting-line theory), and a camber-slope change of at most
#: δ everywhere shifts the thin-airfoil zero-lift angle by at most δ (α₀ = −(1/π)∫ z′(cos θ − 1)
#: dθ, with ∫₀^π (1 − cos θ) dθ = π) and c_m,c/4 by at most 1.3 δ (½∫₀^π |cos 2θ − cos θ| dθ
#: = 3√3/4). Within this tolerance the deck's α_L0 is within 0.01° of the model's, 2 % of the
#: 0.5° benchmark acceptance tolerance on α_L0 (docs/modules/benchmarks.md).
SECTION_INTERP_TOL_DEG = 0.01

#: Structured warning: the reported lattice has too few spanwise vortices between two deck
#: sections to bring AVL's interpolation within :data:`SECTION_INTERP_TOL_DEG` of the model.
FLAG_SECTION_INTERP = "avl.section_interpolation_above_tolerance"

# Local slope error from deck interpolation alone should not exceed the
# adapter's default relative tolerance on the lift derivative.
CLAF_INTERP_TOL = CONVERGENCE_DEFAULTS["rel_tol"]


def _claf_deviation(a: AvlSection, b: AvlSection) -> float:
    """Exact maximum relative deviation from span-linear section CLAF."""
    if a.claf == b.claf or a.chord == b.chord:
        return 0.0
    # With u = t/(1-t) for span fraction t, the relative error is
    # |Δc Δf| / (c0 f0/u + c0 f1 + c1 f0 + u c1 f1). The denominator
    # is minimal where the first and last terms are equal. Normalize
    # chords to prevent overflow and make the length scale immaterial.
    scale = max(a.chord, b.chord)
    c0, c1 = a.chord / scale, b.chord / scale
    denom = (math.sqrt(c0 * b.claf) + math.sqrt(c1 * a.claf)) ** 2
    return abs((c0 - c1) * (a.claf - b.claf)) / denom


def interpolation_deviation(c0: float, c1: float, a0: float, a1: float, slope_gap: float,
                            n: int = 257) -> float:
    """Largest deviation [rad] over a section interval between AVL's chord-weighted
    interpolation (amake.f) and the model's linear one.

    ``c0``, ``c1`` chords and ``a0``, ``a1`` incidences [rad] of the two sections; ``slope_gap``
    = max over x/c of |s_0 − s_1|, the difference of their camber-line slopes. Returns the
    maximum over the interval of |incidence difference| + |slope difference| (both in radians;
    see :data:`SECTION_INTERP_TOL_DEG`).
    """
    f = np.linspace(0.0, 1.0, n)
    c = (1.0 - f) * c0 + f * c1
    inc = np.arctan2((1.0 - f) * c0 * math.sin(a0) + f * c1 * math.sin(a1),
                     (1.0 - f) * c0 * math.cos(a0) + f * c1 * math.cos(a1))
    lin = (1.0 - f) * a0 + f * a1
    cam = np.abs(f * (1.0 - f) * (c0 - c1) / c) * slope_gap
    return float(np.max(np.abs(inc - lin) + cam))


def _safe_name(s: str) -> str:
    """AVL names are single tokens (control names are read with free-format input)."""
    out = re.sub(r"[^A-Za-z0-9_]", "_", s)
    if not out:
        raise SolverInputError(f"empty AVL name from {s!r}")
    return out[:16]


def _arc_eta(les: np.ndarray) -> np.ndarray:
    seg = np.hypot(np.diff(les[:, 1]), np.diff(les[:, 2]))
    s = np.concatenate([[0.0], np.cumsum(seg)])
    return s / s[-1]


def _te_motion(h: np.ndarray) -> np.ndarray:
    """Trailing-edge direction for a positive right-hand rotation about unit hinge vector ``h``
    of a chord pointing along +x (aft): ``h × x̂``."""
    return np.cross(h, np.array([1.0, 0.0, 0.0]))


def _required_te(kind: str, side: float) -> np.ndarray:
    """TE direction of a positive AeroForge command on a panel of the given side, for
    every surface orientation:
    elevator/flap −z, rudder −y, aileron −z on a right-hand panel and +z on a left-hand one."""
    if kind in ("elevator", "flap"):
        return np.array([0.0, 0.0, -1.0])
    if kind == "aileron":
        return np.array([0.0, 0.0, -side])
    if kind == "rudder":
        return np.array([0.0, -1.0, 0.0])
    raise SolverInputError(f"no AeroForge sign convention for control kind {kind!r}")


def _panel_side(y0: float, y1: float) -> float:
    """+1 right, −1 left, 0 if the panel (y0 → y1) touches or crosses the x–z plane."""
    if y0 >= 0 and y1 >= 0 and (y0 > 0 or y1 > 0):
        return 1.0
    if y0 <= 0 and y1 <= 0 and (y0 < 0 or y1 < 0):
        return -1.0
    return 0.0


#: Smallest-|cos| for which a channel's sign is considered defined: sin 15°. Below it
#: the TE moves within 15° of perpendicular to the direction the channel acts along, and the
#: channel is rejected as ambiguous.
SIGN_DEFINITE_MIN = math.sin(math.radians(15.0))

#: Parity each control channel needs on a mirrored surface, fixed by the channel
#: (docs/conventions.md "Mirrored control surfaces"): True = the port half is the mirror
#: image (AVL SgnDup +1), False = the negated mirror image (SgnDup −1). Same table as the
#: AeroSandbox translation.
CHANNEL_SYMMETRIC = {"elevator": True, "flap": True, "aileron": False, "rudder": False}

#: Control channels per canonical control kind: mixed kinds are two channels, each with its
#: own parity.
KIND_CHANNELS = {"elevator": ("elevator",), "aileron": ("aileron",), "rudder": ("rudder",),
                 "flap": ("flap",), "ruddervator": ("elevator", "rudder"),
                 "elevon": ("elevator", "aileron")}


def _channel_parity(wid: str, cid: str, cs: Any, channel: str, n_channels: int,
                    mirrored: bool, warnings: list[str]) -> float:
    """AVL ``SgnDup`` for one channel (the channel fixes the parity).

    Explicit contradictions of a single-channel surface raise (elevator/flap
    ``antisymmetric``, aileron ``symmetric``). A rudder's ``symmetric`` is the schema-v1 default
    fill, indistinguishable from an omission, so it is translated as antisymmetric with a
    warning. Mixed kinds ignore ``mirror``. On a non-mirrored surface SgnDup is unused (+1).
    """
    want_sym = CHANNEL_SYMMETRIC[channel]
    if not mirrored:  # each panel is its own half; the per-panel TE rule sets the sign
        return 1.0
    if n_channels == 1:
        stated_sym = cs.mirror != "antisymmetric"
        if channel == "rudder" and stated_sym:
            warnings.append(
                f"{wid}.{cid}: rudder on a mirrored surface translated with antisymmetric "
                "parity (both trailing edges move left for +δr); mirror='symmetric' is the "
                "schema-v1 default for rudders and would cancel the yaw moment "
                "(the channel fixes the parity; docs/conventions.md 'Mirrored control surfaces')")
        elif stated_sym != want_sym:
            if channel == "aileron":
                raise SolverInputError(f"aileron {cid!r} must be antisymmetric on a mirrored "
                                       "wing")
            raise SolverInputError(f"{channel} {cid!r} must be symmetric")
    return 1.0 if want_sym else -1.0


def section_orientation(les: np.ndarray) -> float:
    """σ of the canonical section up vector ``û₀ = σ (x̂ × ŝ)`` (docs/modules/geometry.md):
    sign of ``ŝ_y`` of the first panel with ``|ŝ_y| > 1e-12``; for all-vertical surfaces the
    sign of ``ŝ_z``. ``les``: (n, 3) section leading edges in canonical order."""
    dirs = []
    for a, b in itertools.pairwise(np.asarray(les, dtype=float)):
        d = np.array([0.0, b[1] - a[1], b[2] - a[2]])
        dirs.append(d / np.linalg.norm(d))
    for d in dirs:
        if abs(d[1]) > 1e-12:
            return 1.0 if d[1] > 0.0 else -1.0
    return 1.0 if dirs[0][2] > 0.0 else -1.0


def _point_triangle_distance(p: np.ndarray, a: np.ndarray, b: np.ndarray, c: np.ndarray
                             ) -> float:
    """Euclidean distance from point ``p`` to triangle ``abc`` (Ericson, *Real-Time Collision
    Detection*, 2005, §5.1.5: closest point by Voronoi regions)."""
    ab, ac, ap = b - a, c - a, p - a
    d1, d2 = ab @ ap, ac @ ap
    if d1 <= 0 and d2 <= 0:
        return float(np.linalg.norm(ap))
    bp = p - b
    d3, d4 = ab @ bp, ac @ bp
    if d3 >= 0 and d4 <= d3:
        return float(np.linalg.norm(bp))
    vc = d1 * d4 - d3 * d2
    if vc <= 0 and d1 >= 0 and d3 <= 0:
        return float(np.linalg.norm(p - (a + d1 / (d1 - d3) * ab)))
    cp = p - c
    d5, d6 = ab @ cp, ac @ cp
    if d6 >= 0 and d5 <= d6:
        return float(np.linalg.norm(cp))
    vb = d5 * d2 - d1 * d6
    if vb <= 0 and d2 >= 0 and d6 <= 0:
        return float(np.linalg.norm(p - (a + d2 / (d2 - d6) * ac)))
    va = d3 * d6 - d5 * d4
    if va <= 0 and (d4 - d3) >= 0 and (d5 - d6) >= 0:
        w = (d4 - d3) / ((d4 - d3) + (d5 - d6))
        return float(np.linalg.norm(p - (b + w * (c - b))))
    denom = 1.0 / (va + vb + vc)
    v, w = vb * denom, vc * denom
    return float(np.linalg.norm(p - (a + ab * v + ac * w)))


def _chord_points(sec: Any, y_sign: float = 1.0) -> np.ndarray:
    """LE, mid-chord and TE of a section as AVL lays it out (chord along +x; incidence only
    tilts the panel normals)."""
    le = np.array(sec.leading_edge, dtype=float) * np.array([1.0, y_sign, 1.0])
    te = le + np.array([float(sec.chord), 0.0, 0.0])
    return np.array([le, 0.5 * (le + te), te])


def junction_components(wings: Mapping[str, Any], rel_tol: float = 1e-3,
                        mirrored: Mapping[str, bool] | None = None, *,
                        join_partial_tails: bool = False) -> dict[str, int]:
    """AVL COMPONENT index per wing: surfaces that join are grouped.

    avl_doc (COMPONENT keyword): surfaces of one physical component — "a wing SURFACE and a
    winglet SURFACE", "a T-tail component made up of horizontal and vertical tail SURFACEs" —
    should share an index, otherwise AVL applies its finite vortex-core model between them
    (core ∝ strip width), which makes the result depend on the lattice near the junction. Two
    wings are joined when the root or tip chord line of one (LE, mid-chord and TE points, both
    halves of mirrored wings) lies within ``rel_tol`` × that chord of the other's surface
    (planar panels between consecutive sections, both halves). ``mirrored`` overrides
    ``wing.symmetric`` per wing id (the translation's :func:`mirroring` decision).
    With ``join_partial_tails``, perpendicular horizontal and vertical tail ends
    sharing a positive-length segment of their chords also form one component.
    """
    ids = list(wings)
    mir = {w: bool(wings[w].symmetric) for w in ids}
    mir.update(dict(mirrored or {}))
    parent = {w: w for w in ids}

    def find(w: str) -> str:
        while parent[w] != w:
            parent[w] = parent[parent[w]]
            w = parent[w]
        return w

    def quads(w: str) -> list[np.ndarray]:
        wing = wings[w]
        out = []
        for sgn in ((1.0, -1.0) if mir[w] else (1.0,)):
            pts = [_chord_points(s, sgn) for s in wing.sections]
            for p0, p1 in itertools.pairwise(pts):
                out.append(np.array([p0[0], p0[2], p1[2], p1[0]]))
        return out

    def ends(w: str) -> list[tuple[np.ndarray, float]]:
        wing = wings[w]
        out = []
        for sec in (wing.sections[0], wing.sections[-1]):
            for sgn in ((1.0, -1.0) if mir[w] else (1.0,)):
                out.append((_chord_points(sec, sgn), float(sec.chord)))
        return out

    def shared_tail_edge(a: str, b: str) -> bool:
        # Conservative extra rule for an orthogonal junction. Only exact
        # common edges count. Never switch off the core across a gap or for
        # coplanar surfaces touching at a corner.
        if {wings[a].role, wings[b].role} != {"horizontal_tail", "vertical_tail"}:
            return False
        h, v = (a, b) if wings[a].role == "horizontal_tail" else (b, a)
        if (len({s.leading_edge[2] for s in wings[h].sections}) != 1
                or len({s.leading_edge[1] for s in wings[v].sections}) != 1):
            return False
        for he, _ in ends(h):
            for ve, _ in ends(v):
                if (np.array_equal(he[0, 1:], ve[0, 1:])
                        and max(he[0, 0], ve[0, 0]) < min(he[2, 0], ve[2, 0])):
                    return True
        return False

    for i, a in enumerate(ids):
        for b in ids[i + 1:]:
            joined = False
            for (x, y) in ((a, b), (b, a)):
                qs = quads(y)
                for pts, chord in ends(x):
                    tol = rel_tol * chord
                    if all(min(min(_point_triangle_distance(p, q[0], q[1], q[2]),
                                   _point_triangle_distance(p, q[0], q[2], q[3])) for q in qs)
                           <= tol for p in pts):
                        joined = True
                        break
                if joined:
                    break
            if joined or (join_partial_tails and shared_tail_edge(a, b)):
                parent[find(a)] = find(b)
    roots: dict[str, int] = {}
    return {w: roots.setdefault(find(w), len(roots) + 1) for w in ids}


# Mirroring rule. AVL uses the
# canonical model's single rule, ``translate.mirroring`` (owned by #20, copied verbatim from
# feat/adapters-aero 66e3572; at the merge #20's translate.py replaces it, and any new #20
# criterion applies to both adapters). For ``symmetric = True``:
#
# * every panel in the plane (|y_LE| ≤ IN_PLANE_TOL_REL · max chord at both ends) → written once,
#   without YDUPLICATE, with a warning and the flag FLAG_IN_PLANE_MIRROR (AVL would otherwise
#   solve a singular system: CL −6.9e26 or NaN totals);
# * some panels in the plane, or a leading edge at y < −tol → SolverInputError;
# * the whole leading-edge trace within NEAR_PLANE_REL · max chord of y = 0 (but not in it) →
#   SolverInputError. Earlier versions of AVL's adapter mirrored such a surface with a "warning" flag; the
#   surface and its image are two nearly coincident sheets whose CL and Cm are meaningless
#   below about 1e-3 c (CL 603 / 110 / 2.92 at 1e-6 / 1e-4 / 1e-3 c,
#   against 0.0005 for the single fin), and #20 rejects the same model;
# * otherwise YDUPLICATE 0.0.
# ``mirroring`` is imported above. The rule's constants (IN_PLANE_TOL_REL, NEAR_PLANE_REL,
# FLAG_IN_PLANE_MIRROR) are re-exported from ``translate`` on access (module ``__getattr__``
# below), not imported: nothing in this module computes with them, so a rename or removal by
# #20 (which may change the near-plane criterion) cannot break this module's
# import at the merge; only code that asks ``avl`` for the old name fails, with an
# AttributeError naming it.
_SHARED_RULE_NAMES = ("IN_PLANE_TOL_REL", "NEAR_PLANE_REL", "FLAG_IN_PLANE_MIRROR")


def __getattr__(name: str) -> Any:
    if name in _SHARED_RULE_NAMES:
        return getattr(_translate, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

#: Former structured warning for a mirrored surface within NEAR_PLANE_REL of y = 0. No longer
#: emitted (such a surface is now rejected); kept so that consumers and tests that
#: look for the code still import it.
FLAG_NEAR_PLANE_MIRROR = "avl.near_plane_mirror"


#: Two separate surfaces *coincide* when they lie on each other over an
#: area: the largest separation of the two sheets over their common area (see
#: :func:`surface_overlaps`) is at most this × the larger of their largest chords. That is the
#: same coordinates entered twice (a duplicated surface, a component imported twice, a strake
#: entered on a wing), identical up to floating-point round-off. Coordinates in metres carry
#: ~1e-16 relative round-off, a few ulp more through interpolation and the distance
#: computation; 1e-13 leaves a factor of ~1000. Such a model is rejected with
#: ``SolverInputError``.
COINCIDENT_TOL_REL = 1e-13
#: Two separate, nearly parallel surfaces (normals within :data:`PARALLEL_MAX_DEG`) that lie over
#: each other with a largest separation below this × chord over their common area are
#: *near-coincident*: flagged :data:`FLAG_NEAR_COINCIDENT`. 0.1 c is the sheet separation of the
#: mirrored near-plane band (a surface within 0.05 c of y = 0 is 0.1 c from its image), which
#: the shared mirroring rule rejects. Measured in it: two
#: coincident sheets give NaN (→ ``SolverError``), the single-sheet result, or garbage (CL 546,
#: CY 1.3e11, or CY of the wrong sign at 1e-4 m), and AVL's COMPONENT grouping at 1e-3 c changes
#: CY by 17 % across that distance.
NEAR_COINCIDENT_REL = 0.1
#: The *un-cored band*: a near-coincident pair closer than this × chord is
#: usually one AVL COMPONENT (:func:`junction_components` groups two surfaces when a root or tip
#: chord line of one lies within the same distance of the other), so AVL applies no vortex core
#: between the two sheets. A control point of one sheet then sits at ≪ panel size from the
#: other sheet's vortices, and the result is meaningful only when the two lattices coincide in
#: projection (e.g. CY +37.9, +0.284, −0.245 against −0.100 for misaligned lattices;
#: −0.1003 when aligned). A near-coincident pair that :func:`junction_components` put in one
#: COMPONENT through other surfaces is in the band too. Two surfaces this close whose root and
#: tip chord lines do not lie on each other (an X planform) stay separate COMPONENTs; AVL then
#: applies its core between them, with a radius far larger than their distance.
#: No evidence shows that model right either, so they are in the band as well; the
#: warning text says which case applies.
UNCORED_REL = 1e-3
#: Near-area rule, for a surface over itself only. Where a surface folds
#: back on itself (a hairpin: two panels on the same side of their shared section), the two
#: sheets meet at the shared section; the largest separation over the common area then says
#: nothing about the part near the joint, where they touch. Such a surface is also flagged when
#: its *near area* W (the area over which the sheets are closer than
#: :data:`NEAR_COINCIDENT_REL` · c) is at least this × c². Calibrated on 128 AVL cases: every AVL-broken hairpin had W ≥ 0.287 c², every
#: converged one-surface joined wing W ≤ 0.184 c²; 0.23 is the midpoint of that gap, rounded
#: down. The rule adds to the largest-separation rule and replaces none of it: the
#: pre-registered version also exempted sheets that meet at an angle (to pass converging
#: joined wings, FP-J) and missed four AVL-broken folds of the calibration sets that the
#: largest-separation rule catches, so joined wings stay flagged
#: conservatively. Two surfaces of one COMPONENT keep the largest-separation rule alone (the
#: area term there flagged converging joined wings and C-wing extensions written as their own
#: surface).
FOLD_NEAR_AREA_REL = 0.23
#: Largest angle between the two sheets' normals for the overlap tests. A surface crossing
#: another steeply (a fin through a wing) meets it on a line, not over an area.
PARALLEL_MAX_DEG = 30.0
#: Two panels overlap only where a point lies inside both by more than this × the respective
#: panel's largest edge (both inset, then clipped): panels that abut
#: (a cranked wing entered as two surfaces, a winglet on a wing tip, consecutive panels of one
#: surface) share an edge and do not overlap. 1 µm on 1 m: ~1e10 × the round-off of
#: coordinates in metres, ≪ any real overlap. A literal, deliberately not tied to the mirroring
#: rule's in-plane tolerance (same value today, owned by #20).
EDGE_TOL_REL = 1e-6
#: Structured warning: two separate surfaces nearly coincide, or a surface lies over itself
#: (see :func:`surface_overlaps`). The message depends on the distance.
#: In the un-cored band (one AVL COMPONENT) the result can be singular or meaningless. For
#: separate COMPONENTs AVL applies its vortex core between the sheets, and the result is
#: regular but can converge slowly, e.g. on a
#: slotted flap 0.02 c below the main wing: the drift is spanwise (Cm 16.8 / 6.9 / 2.4 % per
#: doubling of nspan from 24 strips; < 0.01 % per chordwise doubling). It comes from the
#: inter-component core, whose radius scales with the strip width: with the core off
#: (``vortex_core = (0, 0)``) Cm converges at once. ``avl.lattice_unconverged`` flags it with
#: default settings, with or without the lap.
FLAG_NEAR_COINCIDENT = "avl.near_coincident_surfaces"
#: Structured caveat (status ``unverified``): two surfaces overlap inside the un-cored band with
#: lattices that do not coincide, and the user accepted the result
#: (``options["allow_uncored_overlap"]``). AeroForge has no evidence that such a result is right.
FLAG_UNCORED_OVERLAP = "avl.uncored_overlap_unverified"
#: Vortex lattices of two surfaces *coincide in projection* when every vortex endpoint and
#: control point of the overlapping part of one has a counterpart in the other within this ×
#: the smallest element dimension (chordwise element length or strip width) of the two. A
#: displacement δ of a control point changes its distance to every vortex of the other sheet
#: by at most δ; with the nearest vortex at ≥ 1/4 of an element away (AVL puts the bound vortex
#: at 1/4 and the control point at 3/4 of each element, trailing legs at the strip edges), the
#: induced velocities change by ≲ 4 × 1e-6 relative, far below the lattice error (≥ 1e-4).
#: Round-off of the file format (12 significant digits) is ≲ 1e-10 of an element on any model
#: in metres up to 100 m with elements ≥ 1 mm.
ALIGN_TOL_REL = 1e-6
def _lattice_quads(srf: AvlSurface) -> np.ndarray:
    """(n, 4, 3) panels LE_i, TE_i, TE_i+1, LE_i+1 of an AVL surface as AVL lays them out
    (chord along +x), both halves of a YDUPLICATE surface."""
    les = np.array([sec.le for sec in srf.sections], dtype=float)
    tes = les + np.outer([sec.chord for sec in srf.sections], [1.0, 0.0, 0.0])
    out = []
    for sgn in ((1.0, -1.0) if srf.duplicate else (1.0,)):
        m = np.array([1.0, sgn, 1.0])
        for i in range(len(les) - 1):
            out.append(np.array([les[i], tes[i], tes[i + 1], les[i + 1]]) * m)
    return np.asarray(out).reshape(-1, 4, 3)


class _Panel:
    """A planar, convex section-to-section panel (trapezoid; chords are parallel to x)."""

    def __init__(self, q: np.ndarray):
        self.v = q
        n = np.cross(q[2] - q[0], q[3] - q[1])  # diagonals: robust for trapezoids
        nn = float(np.linalg.norm(n))
        self.ok = nn > 1e-300
        self.n = n / nn if self.ok else n
        c = q.mean(axis=0)
        self.lo, self.hi = q.min(axis=0), q.max(axis=0)  # bounding box
        self.size = float(max(np.linalg.norm(np.roll(q, -1, axis=0) - q, axis=1)))
        self.inward = []  # (vertex, unit inward in-plane normal) per non-degenerate edge
        for k in range(4):
            e = q[(k + 1) % 4] - q[k]
            if np.linalg.norm(e) <= 1e-12 * max(self.size, 1e-300):
                continue
            m = np.cross(self.n, e)
            m = m / np.linalg.norm(m)
            if m @ (c - q[k]) < 0:
                m = -m
            self.inward.append((q[k], m))

    def strictly_inside(self, p: np.ndarray) -> np.ndarray:
        """Mask of points whose projection on the panel plane lies inside by more than
        :data:`EDGE_TOL_REL` × the panel's largest edge."""
        tol = EDGE_TOL_REL * self.size
        inside = np.ones(len(p), dtype=bool)
        for v, m in self.inward:
            inside &= (p - v) @ m > tol
        return inside

    def basis(self) -> tuple[np.ndarray, np.ndarray]:
        u = self.v[1] - self.v[0]
        u = u / np.linalg.norm(u)
        return u, np.cross(self.n, u)


def _clip(subject: list[np.ndarray], clipper: list[np.ndarray],
          inset: float = 0.0) -> list[np.ndarray]:
    """Sutherland–Hodgman: ``subject`` (2-D polygon) clipped by the convex CCW ``clipper``,
    whose edges are first moved inward by ``inset`` (≥ 0)."""
    out = subject
    for i in range(len(clipper)):
        a, b = clipper[i], clipper[(i + 1) % len(clipper)]
        e = b - a
        off = inset * float(np.hypot(e[0], e[1]))

        def side(p, a=a, e=e, off=off):
            return e[0] * (p[1] - a[1]) - e[1] * (p[0] - a[0]) - off

        inp, out = out, []
        if not inp:
            break
        for j in range(len(inp)):
            p, q = inp[j], inp[(j + 1) % len(inp)]
            sp, sq = side(p), side(q)
            if sp >= 0:
                out.append(p)
            if (sp >= 0) != (sq >= 0):
                out.append(p + (q - p) * (sp / (sp - sq)))
    return out


def _area2(poly: Sequence[np.ndarray]) -> float:
    return 0.5 * sum(p[0] * q[1] - q[0] * p[1]
                     for p, q in zip(poly, list(poly[1:]) + list(poly[:1]), strict=True))


def _pair_geometry(pa: _Panel, pb: _Panel):
    """Common polygon of ``pb`` projected on ``pa`` (2-D, in ``pa``'s plane), the signed
    distance to ``pb``'s plane as an affine function (g0, gu, gw) of the 2-D point, and whether
    the overlap is strict (:func:`_pair_separation`); None when there is no common area."""
    u, w = pa.basis()
    o = pa.v[0]

    def to2(p):
        d = p - o
        return np.array([d @ u, d @ w])

    ca = [to2(p) for p in pa.v]
    if _area2(ca) < 0:
        ca = ca[::-1]
    cb = [to2(p) for p in pb.v]
    if _area2(cb) < 0:
        cb = cb[::-1]
    poly = _clip(cb, ca)
    if len(poly) < 3 or abs(_area2(poly)) <= 0.0:
        return None
    sig = (float(pb.n @ (o - pb.v[0])), float(pb.n @ u), float(pb.n @ w))
    core = _clip(_clip(cb, ca, EDGE_TOL_REL * pa.size), cb, EDGE_TOL_REL * pb.size)
    strict = len(core) >= 3 and abs(_area2(core)) > 0.0
    return poly, sig, strict


def _pair_separation(pa: _Panel, pb: _Panel) -> tuple[float, float, bool]:
    """(largest separation [m] of the two sheets over their common area, that area [m²],
    whether they overlap *strictly*).

    ``pb`` is projected on the plane of ``pa`` and clipped by ``pa``; the separation (distance
    to the plane of ``pb``) is linear over the common polygon, so its largest value is at a
    vertex. Exact for the panels, independent of sample placement (a line
    contact has a large largest separation). The overlap is *strict* when some point lies
    inside both projections by more than :data:`EDGE_TOL_REL` × the respective panel's largest
    edge (both polygons inset, then clipped): exact detection of any overlap, however narrow,
    while panels that only share an edge (junctions, abutting surfaces) do not overlap."""
    g = _pair_geometry(pa, pb)
    if g is None:
        return math.inf, 0.0, False
    poly, (g0, gu, gw), strict = g
    sep = max(abs(float(g0 + gu * p[0] + gw * p[1])) for p in poly)
    return sep, abs(float(_area2(poly))), bool(strict)


def _band_area(poly: list[np.ndarray], sig: tuple[float, float, float], t: float) -> float:
    """Area of the part of ``poly`` where the separation |g0 + gu x + gw y| is below ``t``:
    two exact half-plane clips (the separation is affine on the polygon)."""
    g0, gu, gw = sig

    def keep(P, a0, ax, ay):  # a0 + ax x + ay y ≥ 0
        out = []
        for k in range(len(P)):
            p, q = P[k], P[(k + 1) % len(P)]
            sp, sq = a0 + ax * p[0] + ay * p[1], a0 + ax * q[0] + ay * q[1]
            if sp >= 0:
                out.append(p)
            if (sp >= 0) != (sq >= 0):
                out.append(p + (q - p) * (sp / (sp - sq)))
        return out

    P = keep(list(poly), t - g0, -gu, -gw)
    if len(P) >= 3:
        P = keep(P, t + g0, gu, gw)
    return abs(_area2(P)) if len(P) >= 3 else 0.0


@dataclass(frozen=True)
class SurfaceOverlap:
    """Two separate surfaces, or one surface and itself (``a == b``), that
    lie over each other (see :func:`surface_overlaps`)."""

    a: str
    b: str
    #: smallest, over overlapping panel pairs, of the largest separation over the common area [m]
    distance: float
    #: total common area of the overlapping panel pairs [m²] (projected on the first surface)
    area: float
    #: larger of the two surfaces' largest chords [m]
    chord: float
    #: True when the pair is inside the un-cored band (:data:`UNCORED_REL`); always True for a
    #: surface over itself (one AVL COMPONENT)
    uncored: bool


#: Rows of panel pairs prefiltered at once by :func:`_candidate_pairs` (memory ∝ rows × panels).
_PREFILTER_ROWS = 256


def _candidate_pairs(pas: Sequence[_Panel], pbs: Sequence[_Panel], c: float, same: bool
                     ) -> list[tuple[int, int]]:
    """Index pairs (i, j) of ``pas`` × ``pbs`` (``same``: one list, i < j) that pass the
    prefilter of :func:`surface_overlaps`: both panels non-degenerate, normals within
    :data:`PARALLEL_MAX_DEG`, bounding boxes closer than :data:`NEAR_COINCIDENT_REL` · c /
    cos(:data:`PARALLEL_MAX_DEG`). Exactly the conditions of the former per-pair loop, evaluated
    with numpy in blocks of rows (the loop was O(n²) in Python, 3.2 s
    at 2 400 panels), in the same row-major order."""
    if not pas or not pbs:
        return []
    cos_par = math.cos(math.radians(PARALLEL_MAX_DEG))
    gap_max = NEAR_COINCIDENT_REL * c / cos_par
    na, nb = np.array([p.n for p in pas]), np.array([p.n for p in pbs])
    loa, hia = np.array([p.lo for p in pas]), np.array([p.hi for p in pas])
    lob, hib = np.array([p.lo for p in pbs]), np.array([p.hi for p in pbs])
    oka, okb = np.array([p.ok for p in pas]), np.array([p.ok for p in pbs])
    out: list[tuple[int, int]] = []
    for r0 in range(0, len(pas), _PREFILTER_ROWS):
        r1 = min(r0 + _PREFILTER_ROWS, len(pas))
        keep = oka[r0:r1, None] & okb[None, :]
        keep &= np.abs(na[r0:r1] @ nb.T) >= cos_par
        gap = np.maximum(0.0, np.maximum(lob[None, :, :] - hia[r0:r1, None, :],
                                         loa[r0:r1, None, :] - hib[None, :, :]))
        keep &= np.linalg.norm(gap, axis=2) < gap_max
        if same:
            keep &= np.arange(r0, r1)[:, None] < np.arange(len(pbs))[None, :]
        ii, jj = np.nonzero(keep)
        out.extend(zip((ii + r0).tolist(), jj.tolist(), strict=True))
    return out


@dataclass
class _Sheets:
    """Overlap of two sheets (two surfaces, or a surface with itself) over all their strictly
    overlapping near-parallel panel pairs (:func:`surface_overlaps`)."""

    d: float = math.inf  # smallest, over pairs, of the largest separation over the common area
    area: float = 0.0  # total common area
    at: tuple[_Panel, _Panel] | None = None  # the pair attaining d
    near_area: float = 0.0  # W: area over which the sheets are closer than NEAR_COINCIDENT_REL·c


def _sheet_distance(pas: Sequence[_Panel], pbs: Sequence[_Panel], c: float, same: bool = False
                    ) -> _Sheets:
    """:class:`_Sheets` over the pairs that pass :func:`_candidate_pairs`."""
    out = _Sheets()
    t = NEAR_COINCIDENT_REL * c
    for i, j in _candidate_pairs(pas, pbs, c, same):
        pa, pb = pas[i], pbs[j]
        g = _pair_geometry(pa, pb)
        if g is None or not g[2]:
            continue
        poly, (g0, gu, gw), _ = g
        seps = [abs(float(g0 + gu * p[0] + gw * p[1])) for p in poly]
        dmax, smin, ar = max(seps), min(seps), abs(float(_area2(poly)))
        out.area += ar
        if dmax < out.d:
            out.d, out.at = dmax, (pa, pb)
        # W, exact: the whole area when the pair lies within t, none when it is beyond t
        # everywhere. A gap uniform to within the separation resolution (COINCIDENT_TOL_REL · c)
        # takes the largest-separation decision too: clipping a plane of near-zero slope at t
        # would let round-off decide all or nothing (a gap of exactly t).
        if dmax < t:
            out.near_area += ar
        elif smin < t and dmax - smin > COINCIDENT_TOL_REL * c:
            out.near_area += _band_area(poly, (g0, gu, gw), t)
    return out


def _fold_near(sh: _Sheets, c: float) -> bool:
    """A surface over itself is near-coincident."""
    return sh.d < NEAR_COINCIDENT_REL * c or sh.near_area >= FOLD_NEAR_AREA_REL * c * c


def _near_area_text(sh: _Sheets, c: float) -> str:
    """Message fragment when the near-area rule decided."""
    if sh.d < NEAR_COINCIDENT_REL * c:
        return ""
    return (f"; where the sheets meet they are closer than {NEAR_COINCIDENT_REL:g} of the "
            f"chord over {sh.near_area:.3g} m² ≥ {FOLD_NEAR_AREA_REL:g} × chord²")


def _span_text(p: _Panel) -> str:
    """The panel's span as its two leading-edge points (y, z) [m]."""
    return (f"(y, z) = ({p.v[0][1]:.4g}, {p.v[0][2]:.4g}) → "
            f"({p.v[3][1]:.4g}, {p.v[3][2]:.4g}) m")


#: Consequence stated in the AVL path's warning for a surface over itself.
FOLD_AVL_NOTE = ("Within one surface AVL applies no vortex "
                 "core, so the result can be the single-sheet one, NaN or meaningless "
                 "(e.g. CL 0.225, CD −0.0017 against 0.400, 0.0066 for the "
                 "same planform in order)")


def _section_quads(sections: Sequence[tuple[Sequence[float], float]]) -> np.ndarray:
    """(n, 4, 3) panels LE_i, TE_i, TE_i+1, LE_i+1 of the written half of a surface given as
    (leading edge [m], chord [m]) per section, chord along +x: the first half of
    :func:`_lattice_quads`, to the bit."""
    les = np.array([le for le, _ in sections], dtype=float).reshape(-1, 3)
    tes = les + np.outer([float(c) for _, c in sections], [1.0, 0.0, 0.0])
    m = np.array([1.0, 1.0, 1.0])
    out = [np.array([les[i], tes[i], tes[i + 1], les[i + 1]]) * m for i in range(len(les) - 1)]
    return np.asarray(out).reshape(-1, 4, 3)


def surface_self_overlap(wid: str, sections: Sequence[tuple[Sequence[float], float]],
                         warnings: list[str], flags: list[ResultFlag], *,
                         code: str = FLAG_NEAR_COINCIDENT, consequence: str = FOLD_AVL_NOTE
                         ) -> SurfaceOverlap | None:
    """A surface over itself (the separation and near-area rules), solver-neutral (#46).

    ``sections`` are (leading edge, chord) in the order entered, chords along +x (AVL's
    layout; the check is on the chord-line sheet, untwisted). Every pair of the surface's
    panels is tested exactly as in :func:`surface_overlaps` (consecutive panels share a section
    and lie on opposite sides of it, so they never overlap):

    * largest separation d ≤ :data:`COINCIDENT_TOL_REL` · c → ``SolverInputError``;
    * d < :data:`NEAR_COINCIDENT_REL` · c, or near area ≥ :data:`FOLD_NEAR_AREA_REL` · c²
      (:func:`_fold_near`) → warning, a :class:`ResultFlag` ``code`` (status ``warning``) and
      the returned :class:`SurfaceOverlap` (``uncored``: one sheet, no core between its
      parts); the caller decides on the opt-in (``allow_uncored_overlap``).

    ``consequence`` is the solver-specific sentence ending the warning. Used by the AVL
    translation and by :func:`aeroforge.solvers.aero.translate.aircraft_to_asb`, so that every
    aero solver path applies the same thresholds."""
    if len(sections) < 3:
        return None
    half = [_Panel(q) for q in _section_quads(sections)]
    c = max(float(ch) for _, ch in sections)
    sh = _sheet_distance(half, half, c, same=True)
    if not math.isfinite(sh.d) or sh.at is None:
        return None
    d, area, at = sh.d, sh.area, sh.at
    where = (f"its panels {_span_text(at[0])} and {_span_text(at[1])} lie over each other"
             f" over {area:.3g} m²")
    why = ("its leading-edge trace folds back over itself (sections entered out of "
           "spanwise order, e.g. root, tip, mid?)")
    if d <= COINCIDENT_TOL_REL * c:
        raise SolverInputError(
            f"surface {wid!r} lies on itself: {where} (largest separation {d:.3g} m ≤ "
            f"{COINCIDENT_TOL_REL:g} × chord); {why}. Two vortex sheets in the same place "
            "make the lattice system singular (AVL; AeroSandbox divides by zero). Enter the "
            "sections in order along the span")
    if not _fold_near(sh, c):
        return None
    msg = (f"{wid}: the surface lies over itself ({d:.3g} m apart, {d / c:.3g} of its "
           f"largest chord{_near_area_text(sh, c)}): {where}; {why}. {consequence}")
    warnings.append(msg)
    flags.append(ResultFlag(code, msg, (), status="warning"))
    return SurfaceOverlap(wid, wid, d, area, c, True)


def surface_overlaps(surfaces: Sequence[tuple[str, AvlSurface]], warnings: list[str],
                     flags: list[ResultFlag],
                     components: Mapping[str, int] | None = None) -> list[SurfaceOverlap]:
    """Find surfaces that lie over each other or over themselves.

    *Detection* (exact): every pair of surfaces (both halves of mirrored
    ones), and every pair of section-to-section panels whose normals are within
    :data:`PARALLEL_MAX_DEG`, is tested. A bounding-box prefilter skips panel pairs farther
    apart than :data:`NEAR_COINCIDENT_REL` · c / cos(:data:`PARALLEL_MAX_DEG`): their
    separation over any common area is then at least :data:`NEAR_COINCIDENT_REL` · c, so no
    decision depends on them. The remaining pairs are projected on a common plane and clipped
    against each other, each inset by :data:`EDGE_TOL_REL` × its largest edge
    (:func:`_pair_separation`). They overlap when that strict common polygon has an area. An
    overlap of any width or position is therefore found, while panels that only share an edge
    (junctions, cranked wings as two surfaces, winglets) do not overlap.

    *Within one surface*: the same test runs on every pair of panels of
    each surface's written half, adjacent pairs included. Consecutive panels share a section
    and lie on opposite sides of it, so they do not overlap; a surface whose leading-edge trace
    folds back (sections entered out of order: root, tip, mid) has two panels on the same side,
    and those overlap. The pairs between a mirrored surface and its YDUPLICATE image are left to
    the shared mirroring rule (:func:`mirroring`, #20), which decides that band for every
    adapter.

    *Classification* (exact): for each overlapping panel pair, the largest separation of the
    two sheets over their common area (:func:`_pair_separation`); d is the smallest of these
    over the panel pairs, c the larger of the two largest chords (for a surface over itself, its
    own).

    * d ≤ :data:`COINCIDENT_TOL_REL` · c → ``SolverInputError`` naming the surface(s);
    * d < :data:`NEAR_COINCIDENT_REL` · c → warning and :data:`FLAG_NEAR_COINCIDENT`; for a
      surface over itself also when its near area W (where the sheets are closer than
      :data:`NEAR_COINCIDENT_REL` · c, exact, :func:`_band_area`) is at least
      :data:`FOLD_NEAR_AREA_REL` · c²;
    * d ≤ :data:`UNCORED_REL` · c, or near-coincident within one AVL COMPONENT
      (``components``; always so for a surface over itself, amake.f SDUPL/aic.f VVOR) →
      returned as ``uncored``; the caller checks the lattices (:func:`lattices_coincide`, not
      available for a surface over itself, which is therefore treated as not coinciding).

    A surface crossing another along a line has a large largest separation and is not
    near-coincident. Returns the near-coincident pairs.
    """
    panels = {wid: [_Panel(q) for q in _lattice_quads(srf)] for wid, srf in surfaces}
    cmax = {wid: max(sec.chord for sec in srf.sections) for wid, srf in surfaces}
    out: list[SurfaceOverlap] = []
    for wid, srf in surfaces:  # a surface over itself (written half; the image mirrors it)
        ov = surface_self_overlap(wid, [(sec.le, sec.chord) for sec in srf.sections],
                                  warnings, flags)
        if ov is not None:
            out.append(ov)
    for (wa, _), (wb, _) in itertools.combinations(surfaces, 2):
        c = max(cmax[wa], cmax[wb])
        sh = _sheet_distance(panels[wa], panels[wb], c)
        d, area = sh.d, sh.area
        if not math.isfinite(d):
            continue
        if d <= COINCIDENT_TOL_REL * c:
            raise SolverInputError(
                f"surfaces {wa!r} and {wb!r} coincide: they lie on each other over "
                f"{area:.3g} m² (largest separation {d:.3g} m ≤ {COINCIDENT_TOL_REL:g} × chord). "
                "Two vortex sheets in the same place make AVL's system singular. Remove the "
                "duplicate, or merge the surfaces into one")
        same_comp = components is not None and components.get(wa) == components.get(wb)
        near = d < NEAR_COINCIDENT_REL * c
        uncored = d <= UNCORED_REL * c or (near and same_comp)
        if not near:
            continue
        head = (f"{wa}, {wb}: separate surfaces nearly coincide ({d:.3g} m apart, "
                f"{d / c:.3g} of the larger chord, over {area:.3g} m²). ")
        if uncored and same_comp:
            msg = head + (
                "They are one AVL COMPONENT, so AVL applies no vortex core between the two "
                "sheets: the result can be the single-sheet one, NaN or meaningless (checked "
                "against a coefficient bound), and it changes discontinuously where AVL's "
                f"COMPONENT grouping ({UNCORED_REL:g} chord) switches. Check that both surfaces "
                "are intended")
        elif uncored:  # closer than UNCORED_REL, separate COMPONENTs
            msg = head + (
                f"They are closer than {UNCORED_REL:g} chord but are written as separate AVL "
                "COMPONENTs (no root or tip chord line of one lies on the other, e.g. surfaces "
                "crossing in planform), so AVL applies its vortex core between them with a "
                "radius far larger than their distance: the result depends on the core model "
                "and can be the single-sheet one or meaningless. Check that both surfaces are "
                "intended")
        else:
            msg = head + (
                "They are separate AVL COMPONENTs, so AVL applies its vortex core between them "
                "(scaled with the strip width): the result is regular, but where the gap is "
                "small against the strips it can converge slowly with the spanwise lattice and "
                "depend on the core model (e.g. a flap 0.02 c below the main "
                "wing changes Cm by 17 % per doubling of nspan at 24 strips; with the core off "
                "it converges at once). Check the lattice study (avl.lattice_unconverged), "
                "raise nspan, and check that both surfaces are intended")
        warnings.append(msg)
        flags.append(ResultFlag(FLAG_NEAR_COINCIDENT, msg, (), status="warning"))
        out.append(SurfaceOverlap(wa, wb, d, area, c, uncored))
    return out


# ---------------------------------------------------------------------------------------------
# AVL's vortex lattice, reproduced (amake.f MAKESURF/SDUPL, sgutil.f SPACER/CSPACER, AVL 3.52)
# ---------------------------------------------------------------------------------------------
#: AVL's SPACER uses a truncated π (sgutil.f: ``DATA PI / 3.1415926535 /``); kept so that the
#: reproduced strip edges equal AVL's to round-off.
_SPACER_PI = 3.1415926535


def _avl_spacer(n: int, pspace: float) -> np.ndarray:
    """sgutil.f SPACER: normalised spacing array of ``n`` points."""
    pabs = abs(pspace)
    nabs = int(pabs) + 1
    if nabs == 2:
        pequ, pcos, psin = 0.0, 2.0 - pabs, pabs - 1.0
    elif nabs in (3, 4):
        pequ, pcos, psin = pabs - 2.0, 0.0, 3.0 - pabs
    else:  # 1, and (computed GO TO falling through) anything beyond its list
        pequ, pcos, psin = 1.0 - pabs, pabs, 0.0
    frac = np.arange(n, dtype=float) / float(n - 1)
    th = frac * _SPACER_PI
    x = pequ * frac + pcos * (1.0 - np.cos(th)) / 2.0
    if pspace >= 0.0:
        return x + psin * (1.0 - np.cos(th / 2.0))
    return x + psin * np.sin(th / 2.0)


def _avl_cspacer(nvc: int, cspace: float, claf: float
                 ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """sgutil.f CSPACER: chordwise (node, vortex, control-point) fractions."""
    acsp = abs(cspace)
    ncsp = int(acsp)
    if ncsp == 0:
        f0, f1, f2 = 1.0 - acsp, acsp, 0.0
    elif ncsp == 1:
        f0, f1, f2 = 0.0, 2.0 - acsp, acsp - 1.0
    else:
        f0, f1, f2 = acsp - 2.0, 0.0, 3.0 - acsp
    pi = 4.0 * math.atan(1.0)
    dth1 = pi / float(4 * nvc + 2)
    dth2 = 0.5 * pi / float(4 * nvc + 1)
    dxc0 = 1.0 / float(4 * nvc)
    ivc = np.arange(1, nvc + 1)
    xc0 = (4 * ivc - 4) * dxc0
    xpt0, xvr0, xcp0 = xc0, xc0 + dxc0, xc0 + dxc0 + 2.0 * dxc0 * claf
    th1 = (4 * ivc - 3) * dth1
    xpt1 = 0.5 * (1.0 - np.cos(th1))
    xvr1 = 0.5 * (1.0 - np.cos(th1 + dth1))
    xcp1 = 0.5 * (1.0 - np.cos(th1 + dth1 + 2.0 * dth1 * claf))
    if cspace > 0.0:
        th2 = (4 * ivc - 3) * dth2
        xpt2, xvr2 = 1.0 - np.cos(th2), 1.0 - np.cos(th2 + dth2)
        xcp2 = 1.0 - np.cos(th2 + dth2 + 2.0 * dth2 * claf)
    else:
        th2 = (4 * ivc - 4) * dth2
        xpt2, xvr2 = np.sin(th2), np.sin(th2 + dth2)
        xcp2 = np.sin(th2 + dth2 + 2.0 * dth2 * claf)
    xpt = np.append(f0 * xpt0 + f1 * xpt1 + f2 * xpt2, 1.0)
    xpt[0] = 0.0
    return xpt, f0 * xvr0 + f1 * xvr1 + f2 * xvr2, f0 * xcp0 + f1 * xcp1 + f2 * xcp2


@dataclass
class AvlLattice:
    """AVL's vortex lattice of one surface (both halves of a YDUPLICATE surface), as AVL 3.52
    builds it from the ``.avl`` file (coordinates rounded as written, 12 significant digits).

    Element arrays (n, 3): bound-vortex endpoints ``rv1``/``rv2`` and control points ``rc``;
    ``dx`` (n,) element chord, ``w`` (n,) strip width. Strip arrays in AVL's strip order:
    ``strip_le`` (centre-line LE), ``strip_chord``, ``strip_width``."""

    rv1: np.ndarray
    rv2: np.ndarray
    rc: np.ndarray
    dx: np.ndarray
    w: np.ndarray
    strip_le: np.ndarray
    strip_chord: np.ndarray
    strip_width: np.ndarray


def _as_written(v: float) -> float:
    return float(f"{v:.12g}")


def avl_lattice(srf: AvlSurface) -> AvlLattice:
    """Reproduce AVL's lattice for ``srf`` (surface-level Nspan/Sspace, as the writer emits).

    Raises :class:`SolverInputError` where AVL itself stops ("Cannot adjust spanwise spacing at
    section …: insufficient number of spanwise vortices")."""
    les = np.array([[_as_written(c) for c in sec.le] for sec in srf.sections])
    chords = np.array([_as_written(sec.chord) for sec in srf.sections])
    nsec, nvs, nvc = len(les), int(srf.nspan), int(srf.nchord)
    sspace, cspace = float(f"{srf.sspace:.6g}"), float(f"{srf.cspace:.6g}")
    yz = np.zeros(nsec)
    for i in range(1, nsec):
        dy, dz = les[i, 1] - les[i - 1, 1], les[i, 2] - les[i - 1, 2]
        yz[i] = yz[i - 1] + math.sqrt(dy * dy + dz * dz)
    fs = _avl_spacer(2 * nvs + 1, sspace)
    span = yz[-1] - yz[0]
    ypt = np.empty(nvs + 1)
    ycp = np.empty(nvs)
    ypt[0] = yz[0]
    for ivs in range(1, nvs + 1):
        ycp[ivs - 1] = yz[0] + span * fs[2 * ivs - 1]
        ypt[ivs] = yz[0] + span * fs[2 * ivs]
    npt = nvs + 1
    iptloc = [0] * nsec
    for isec in range(1, nsec - 1):
        iptloc[isec] = int(np.argmin(np.abs(yz[isec] - ypt)))
    iptloc[-1] = npt - 1

    def stuck(isec):
        return SolverInputError(
            f"AVL cannot place section {isec + 1} of surface {srf.name!r} on its spanwise "
            f"lattice ({nvs} strips): increase nspan (AVL: 'Cannot adjust spanwise spacing')")

    for isec in range(1, nsec - 1):
        i1, i2 = iptloc[isec - 1], iptloc[isec]
        if i1 == i2:
            raise stuck(isec)
        y1 = ypt[i1]
        sc = (yz[isec] - yz[isec - 1]) / (ypt[i2] - ypt[i1])
        ypt[i1:i2] = yz[isec - 1] + sc * (ypt[i1:i2] - y1)
        ycp[i1:i2] = yz[isec - 1] + sc * (ycp[i1:i2] - y1)
        i1, i2 = iptloc[isec], iptloc[isec + 1]
        if i1 == i2:
            raise stuck(isec)
        y1 = ypt[i1]
        sc = (ypt[i2] - yz[isec]) / (ypt[i2] - ypt[i1])
        ypt[i1:i2] = yz[isec] + sc * (ypt[i1:i2] - y1)
        ycp[i1:i2] = yz[isec] + sc * (ycp[i1:i2] - y1)
    rv1, rv2, rc, dx, wv, s_le, s_ch, s_w = [], [], [], [], [], [], [], []
    for isec in range(nsec - 1):
        lel, ler, chl, chr_ = les[isec], les[isec + 1], chords[isec], chords[isec + 1]
        width = math.sqrt((ler[1] - lel[1]) ** 2 + (ler[2] - lel[2]) ** 2)
        il, ir = iptloc[isec], iptloc[isec + 1]
        den = ypt[ir] - ypt[il]
        for ispan in range(1, ir - il + 1):
            f1 = (ypt[il + ispan - 1] - ypt[il]) / den
            f2 = (ypt[il + ispan] - ypt[il]) / den
            fc = (ycp[il + ispan - 1] - ypt[il]) / den
            rle1, rle2, rle = ((1.0 - f) * lel + f * ler for f in (f1, f2, fc))
            ch1, ch2, chc = ((1.0 - f) * chl + f * chr_ for f in (f1, f2, fc))
            wstrip = abs(f2 - f1) * width
            # amake.f MAKESURF: the same chord weighting as incidence.
            claf = ((1.0 - fc) * (chl / chc) * _as_written(srf.sections[isec].claf)
                    + fc * (chr_ / chc) * _as_written(srf.sections[isec + 1].claf))
            xpt, xvr, xcp = _avl_cspacer(nvc, cspace, claf)
            ex = np.array([1.0, 0.0, 0.0])
            rv1.append(rle1 + np.outer(xvr * ch1, ex))
            rv2.append(rle2 + np.outer(xvr * ch2, ex))
            rc.append(rle + np.outer(xcp * chc, ex))
            dx.append(np.diff(xpt) * chc)
            wv.append(np.full(nvc, wstrip))
            s_le.append(rle)
            s_ch.append(chc)
            s_w.append(wstrip)
    lat = AvlLattice(np.vstack(rv1), np.vstack(rv2), np.vstack(rc), np.concatenate(dx),
                     np.concatenate(wv), np.array(s_le), np.array(s_ch), np.array(s_w))
    if srf.duplicate:  # SDUPL about y = 0: edges 1 and 2 swap, y mirrored
        m = np.array([1.0, -1.0, 1.0])
        lat = AvlLattice(np.vstack([lat.rv1, lat.rv2 * m]), np.vstack([lat.rv2, lat.rv1 * m]),
                         np.vstack([lat.rc, lat.rc * m]), np.tile(lat.dx, 2), np.tile(lat.w, 2),
                         np.vstack([lat.strip_le, lat.strip_le * m]),
                         np.tile(lat.strip_chord, 2), np.tile(lat.strip_width, 2))
    return lat


def lattices_coincide(sa: AvlSurface, sb: AvlSurface) -> tuple[bool, float, float]:
    """Do the vortex lattices of two overlapping surfaces coincide in projection?

    Every element of one surface whose control point lies over the other surface (projected
    on its panels, :data:`EDGE_TOL_REL` inside) must have a counterpart in the other surface's
    lattice: control point and both bound-vortex endpoints equal within :data:`ALIGN_TOL_REL`
    × the smallest element dimension, after projection on the panel plane (the separation of
    the sheets is removed). Returns (coincide, largest mismatch [m], tolerance [m]).
    """
    la, lb = avl_lattice(sa), avl_lattice(sb)
    h = min(float(la.dx.min()), float(la.w.min()), float(lb.dx.min()), float(lb.w.min()))
    tol = ALIGN_TOL_REL * h
    worst = 0.0
    for lx, ly, sy in ((lb, la, sa), (la, lb, sb)):
        for q in _lattice_quads(sy):
            p = _Panel(q)
            if not p.ok:
                continue
            over = p.strictly_inside(lx.rc)
            if not over.any():
                continue

            def proj(x, p=p):
                return x - np.outer((x - p.v[0]) @ p.n, p.n)

            rc, r1, r2 = proj(lx.rc[over]), proj(lx.rv1[over]), proj(lx.rv2[over])
            # counterpart: nearest control point of the other lattice
            dist = np.linalg.norm(rc[:, None, :] - ly.rc[None, :, :], axis=2)
            j = dist.argmin(axis=1)
            e_rc = dist[np.arange(len(j)), j]
            o1, o2 = ly.rv1[j], ly.rv2[j]
            e_v = np.minimum(
                np.maximum(np.linalg.norm(r1 - o1, axis=1), np.linalg.norm(r2 - o2, axis=1)),
                np.maximum(np.linalg.norm(r1 - o2, axis=1), np.linalg.norm(r2 - o1, axis=1)))
            worst = max(worst, float(np.max(np.maximum(e_rc, e_v))))
    return worst <= tol, worst, tol


def aircraft_to_avl(
    aircraft: Any,
    moment_ref_struct: Sequence[float] | None = None,
    options: Mapping[str, Any] | None = None,
    *,
    mach: float = 0.0,
    xfoil_naca5: Any = None,
    _camber_cache: dict[bytes, tuple[np.ndarray, np.ndarray]] | None = None,
) -> AvlGeometry:
    """Translate a canonical :class:`aeroforge.model.Aircraft` to :class:`AvlGeometry`.

    Parameters
    ----------
    aircraft : aeroforge.model.Aircraft
    moment_ref_struct : 3 floats, optional
        Moment reference [m], structural frame. Default: ``geometry.reference`` or the
        main-wing MAC quarter chord (warning).
    options : mapping, optional
        Lattice: ``nchord``, ``cspace``, ``nspan`` (strips per surface half), ``sspace``,
        ``nspan_by_surface`` ({wing id: nspan}). Experimental corrections:
        ``claf_by_airfoil`` (id → slope / 2π or "smooth_naca"), ``sealed_plain_flaps``
        (R721 control gains: True for incidence, "section_force" for the continuum
        force response or "lattice_section_force" for the discrete response),
        ``slender_body_pitch`` (R184 fuselage moment) and ``join_partial_tails`` (common edges of orthogonal tails).
    mach : float
        Mach written to the file header (run cases set it again).
    xfoil_naca5 : callable, optional
        ``f(designation) -> (N, 2) coordinates``; used for NACA 5-digit sections, which AVL's
        ``NACA`` keyword does not support (4-digit only, ``avl_doc``).

    Raises
    ------
    SolverInputError
        No wings, no reference, NACA 5-digit without a coordinate generator, or a control
        surface whose sign cannot be inferred.
    """
    from aeroforge.geometry.airfoil import (
        AirfoilError,
        naca4_camber,
        naca_thickness,
    )
    from aeroforge.model import derived
    from aeroforge.solvers.aero.avl_corrections import (
        flap_force_ratio,
        fuselage_pitch_slope,
        lattice_flap_gain,
        plain_flap_gain,
        section_factors,
    )

    opts = _resolved_options(options)
    flap_model = opts["sealed_plain_flaps"]
    if not isinstance(flap_model, bool) and not (
        isinstance(flap_model, str) and flap_model in ("section_force", "lattice_section_force")
    ):
        raise SolverInputError("sealed_plain_flaps must be a boolean, 'section_force' "
                               "or 'lattice_section_force'")
    for name in ("slender_body_pitch", "join_partial_tails", "trailing_leg_forces"):
        if not isinstance(opts[name], bool):
            raise SolverInputError(f"{name} must be a boolean")
    factors = section_factors(aircraft, opts["claf_by_airfoil"])
    geo = aircraft.geometry
    warnings: list[str] = []
    flags: list[ResultFlag] = []
    if not geo.wings:
        raise SolverInputError("aircraft has no lifting surfaces (geometry.wings is empty)")
    if factors or flap_model == "lattice_section_force":
        # Check the factors after deck rounding, at the configured panel spacing.
        # The spanwise interpolation is a convex combination, so its extrema
        # are bounded by the supplied values and AVL's default of one.
        try:
            nvc = int(opts["nchord"])
            cspace = float(f"{float(opts['cspace']):.6g}")
        except (TypeError, ValueError, OverflowError) as exc:
            raise SolverInputError("CLAF requires a valid nchord and finite cspace") from exc
        if not 1 <= nvc <= AVL_LIMITS["NVMAX"] or not math.isfinite(cspace):
            raise SolverInputError("CLAF requires a valid nchord and finite cspace")
    if factors:
        for factor in sorted({min(factors.values()), max(factors.values())}):
            claf = _as_written(factor)
            xpt, xvr, xcp = _avl_cspacer(nvc, cspace, claf)
            if claf >= 1.5 or not np.all((xvr < xcp) & (xcp < xpt[1:])):
                raise SolverInputError(
                    f"CLAF {factor!r} is too close to a panel limit at deck precision; "
                    "choose a factor farther inside (0, 1.5)")
        warnings.append("experimental section lift slopes (CLAF) resolved per airfoil; "
                        "fixed across Reynolds number, ideal model-form bounds do not apply")
    if opts["trailing_leg_forces"]:
        warnings.append("AVL trailing-leg forces enabled for sensitivity analysis, "
                        "affecting roll due to sideslip and potentially spiral stability")
    if flap_model == "lattice_section_force":
        warnings.append("experimental control gain normalised on the finite chord lattice "
                        "of a flat section with area-mean CLAF")
    if flap_model in ("section_force", "lattice_section_force"):
        warnings.append("R721 NACA 0009 control normal-force response applied to all "
                        "sealed controls, an approximation for other airfoils")
    if flap_model:
        warnings.append("experimental NACA R721 sealed plain-flap effectiveness, small angles; "
                        "hinge outputs are generalised loads for the scaled control, "
                        "not physical hinge loads")
    mains = [w for w in geo.wings.values() if w.role == "main_wing"]
    if geo.reference is not None:
        S, b, c = geo.reference.area, geo.reference.span, geo.reference.chord
        mref_default = tuple(geo.reference.moment_reference)
    elif mains:
        mw = mains[0]
        S, b, c = derived.planform_area(mw), derived.span(mw), derived.mean_aerodynamic_chord(mw)
        le = derived.mac_leading_edge(mw)
        mref_default = (le[0] + 0.25 * c, 0.0, le[2])
        if moment_ref_struct is None:
            warnings.append("moment reference defaulted to the main-wing MAC quarter chord "
                            f"{tuple(round(v, 6) for v in mref_default)} m (structural)")
    else:
        raise SolverInputError("need geometry.reference or a wing with role 'main_wing'")
    mref = tuple(float(v) for v in (moment_ref_struct if moment_ref_struct is not None
                                    else mref_default))
    ref = Reference(S=float(S), b=float(b), cbar=float(c), moment_ref_struct=mref)  # type: ignore[arg-type]

    afiles: dict[str, np.ndarray] = {}
    #: logical airfoil (("af", key) or ("blend", key_a, key_b, t)) -> AFILE name. Names are
    #: allocated uniquely: _safe_name truncates to 16 characters, so two keys can clean up to
    #: the same stem, and AVL would then read one airfoil for both (#208).
    afile_names: dict[tuple[Any, ...], str] = {}

    def afile_name(ident: tuple[Any, ...], stem: str) -> str:
        # unique up to case: macOS and Windows file systems are case-insensitive, so "Root"
        # and "root" would be one file there (#208)
        if ident not in afile_names:
            used = {n.casefold() for n in afile_names.values()}
            name, k = f"{stem}.dat", 1
            while name.casefold() in used:
                k += 1
                name = f"{stem}_{k}.dat"
            afile_names[ident] = name
        return afile_names[ident]

    gen_used: list[Any] = []

    def airfoil_of(key: str) -> tuple[str, str]:
        af = aircraft.airfoils.get(key)
        if af is None:  # pragma: no cover - model validates cross references
            raise SolverInputError(f"airfoil {key!r} not defined")
        if af.naca is not None and len(af.naca) == 4:
            return ("naca", af.naca)
        fname = afile_name(("af", key), f"af_{_safe_name(key)}")
        if fname not in afiles:
            if af.naca is not None:
                if xfoil_naca5 is None:
                    raise SolverInputError(
                        f"airfoil {key!r} is NACA {af.naca}: AVL's NACA keyword is 4-digit only; "
                        "give coordinates or make the XFOIL binary available (used to generate "
                        "the 5-digit ordinates)")
                afiles[fname] = np.asarray(xfoil_naca5(af.naca), dtype=float)
                gen_used.append(xfoil_naca5)
            else:
                afiles[fname] = np.asarray(af.coordinates, dtype=float)
        return ("afile", fname)

    # GETCAM's stations (unit chord, LE at 0): AVL's camber of every AFILE is defined there
    x_cam = 0.5 * (1.0 - np.cos(np.pi * np.arange(_GETCAM_N) / (_GETCAM_N - 1)))

    # Local names can refer to different blends at different resolutions.
    # Share only bit-identical (N, 2) float64 contours across this study.
    # Neither cache escapes the translation or contains mutable deck objects.
    contours = {} if _camber_cache is None else _camber_cache

    @cache
    def mean_line(ref: tuple[str, str]) -> tuple[np.ndarray, np.ndarray]:
        # The camber AVL uses for a deck airfoil at x_cam, and its thickness: the analytic mean
        # line for the NACA keyword (ainput.f), AVL's own GETCAM reading of an AFILE
        # (avl_camber). Returns (camber, thickness).
        kind, name = ref
        if kind == "naca":
            m, p, th = int(name[0]) / 100, int(name[1]) / 10, int(name[2:]) / 100
            if m > 0.0 and p == 0.0:
                raise AirfoilError(f"NACA {name}: camber without a camber position")
            return naca4_camber(x_cam, m, p)[0], 2.0 * naca_thickness(x_cam, th)
        coords = afiles[name]
        key = coords.tobytes()
        if key not in contours:
            _, yc, tc = avl_camber(coords)
            contours[key] = yc, tc
        return contours[key]

    def blended_airfoil(key_a: str, key_b: str, t: float) -> tuple[str, str]:
        # The neighbours' mean lines as AVL reads them (mean_line) are blended linearly at the
        # section's span fraction t (the loft's rule) and written at GETCAM's own stations with
        # the blended thickness added vertically, so that AVL's GETCAM of the AFILE returns the
        # blend at those stations.
        cam, thk = [], []
        for key in (key_a, key_b):
            c_, t_ = mean_line(airfoil_of(key))
            cam.append(c_)
            thk.append(t_)
        yc = (1 - t) * cam[0] + t * cam[1]
        yt = 0.5 * ((1 - t) * thk[0] + t * thk[1])
        up, lo = np.column_stack([x_cam, yc + yt]), np.column_stack([x_cam, yc - yt])
        fname = afile_name(("blend", key_a, key_b, float(t)),
                           f"af_{_safe_name(key_a)}__{_safe_name(key_b)}__{round(t * 1e6):07d}")
        afiles[fname] = np.vstack([up[::-1], lo[1:]])
        return ("afile", fname)

    slopes: dict[tuple[str, str], np.ndarray | None] = {}

    def slope_gap(r0: tuple[str, str], r1: tuple[str, str]) -> float:
        """max over x/c of |difference of the camber-line slopes AVL reads| (0 if unknown)."""
        if r0 == r1:
            return 0.0
        for r in (r0, r1):
            if r not in slopes:
                try:
                    slopes[r] = np.gradient(mean_line(r)[0], x_cam)
                except AirfoilError:
                    slopes[r] = None
        s0, s1 = slopes[r0], slopes[r1]
        return 0.0 if s0 is None or s1 is None else float(np.max(np.abs(s0 - s1)))

    def deviation(s0: AvlSection, s1: AvlSection) -> float:
        return interpolation_deviation(s0.chord, s1.chord, math.radians(s0.ainc_deg),
                                       math.radians(s1.ainc_deg),
                                       slope_gap(s0.airfoil, s1.airfoil))

    tol_rad = math.radians(SECTION_INTERP_TOL_DEG)
    interp: dict[str, dict[str, Any]] = {}
    surfaces: list[AvlSurface] = []
    control_names: list[str] = []
    control_roles: dict[str, str] = {}
    gain_sign: dict[str, float] = {}
    control_ids: dict[str, str] = {}
    by_surface = dict(opts.get("nspan_by_surface") or {})
    mirrored = {wid: mirroring(wid, wing, warnings, flags) for wid, wing in geo.wings.items()}
    comps = junction_components(geo.wings, mirrored=mirrored,
                                join_partial_tails=opts["join_partial_tails"])
    for wid, wing in geo.wings.items():
        comp = comps[wid]
        mir = mirrored[wid]
        secs = list(wing.sections)
        les = np.array([s.leading_edge for s in secs], dtype=float)
        eta = _arc_eta(les)
        cuts = set(np.round(eta, 15).tolist())
        for cs in wing.control_surfaces.values():
            cuts.update([float(cs.eta_start), float(cs.eta_end)])
        cuts_sorted = sorted(cuts)

        def section_at(e: float, secs=secs, eta=eta, wid=wid) -> AvlSection:
            """The deck section at span fraction e: LE, chord and twist linear in η between
            the model sections, the blended mean line between two different airfoils."""
            j = int(np.searchsorted(eta, e, side="right") - 1)
            j = min(max(j, 0), len(secs) - 2)
            e0, e1 = eta[j], eta[j + 1]
            t = 0.0 if e1 == e0 else min(max((e - e0) / (e1 - e0), 0.0), 1.0)
            a, bb = secs[j], secs[j + 1]
            le = (1 - t) * np.asarray(a.leading_edge) + t * np.asarray(bb.leading_edge)
            chord = (1 - t) * a.chord + t * bb.chord
            twist = (1 - t) * a.twist + t * bb.twist
            if t in (0.0, 1.0) or a.airfoil == bb.airfoil:
                af = airfoil_of(a.airfoil if t < 1.0 else bb.airfoil)
            else:
                try:
                    af = blended_airfoil(a.airfoil, bb.airfoil, t)
                except AirfoilError as exc:
                    near = a.airfoil if t <= 0.5 else bb.airfoil
                    af = airfoil_of(near)
                    warnings.append(f"{wid}: section inserted at eta={e:.4f} between "
                                    f"{a.airfoil!r} and {bb.airfoil!r} uses {near!r}: the "
                                    f"blended mean line could not be formed ({exc})")
            return AvlSection(le=tuple(float(v) for v in le), chord=float(chord),  # type: ignore[arg-type]
                              ainc_deg=math.degrees(twist), airfoil=af,
                              claf=(1 - t) * factors.get(a.airfoil, 1.0) + t * factors.get(bb.airfoil, 1.0))

        # Section order: AVL's strip
        # normal is x̂ × ŝ with ŝ from one section to the next (amake.f ENSY/ENSZ), and it
        # defines the camber side and the positive-incidence sense (avl_doc "SECTION": "the
        # section order sets the direction for positive incidence"). The canonical convention
        # (docs/modules/geometry.md) is û₀ = σ (x̂ × ŝ), σ = sign(ŝ_y) of the first non-vertical
        # panel, or sign(ŝ_z) for an all-vertical surface. For σ = −1 (single surfaces defined
        # toward −y, ventral fins, surfaces defined tip → root) the sections are written in
        # reverse order so that AVL's normal is û₀.
        sigma = section_orientation(les)
        base_eta = cuts_sorted[::-1] if sigma < 0 else cuts_sorted
        base = [section_at(e) for e in base_eta]
        # Sections inserted for AVL's interpolation (SECTION_INTERP_TOL_DEG), on the spanwise
        # vortex nodes of the deck without them. AVL (amake.f MAKESURF) puts each section on
        # its nearest SPACER node and then stretches the nodes linearly between consecutive
        # sections, so the base deck's node j lies at
        # u_k + (n_j − n_loc[k]) (u_k+1 − u_k) / (n_loc[k+1] − n_loc[k]). A section inserted
        # there whose nearest SPACER node is n_j leaves every strip of the base deck where it
        # was (the lattice is unchanged); otherwise (only near a strongly stretched end) it
        # goes on n_j itself, which AVL can always place. Positions u are arc fractions in
        # AVL's section order.
        nvs = int(by_surface.get(wid, opts["nspan"]))
        nodes = _avl_spacer(2 * nvs + 1, float(f"{float(opts['sspace']):.6g}"))[0::2]
        u = [e if sigma >= 0 else 1.0 - e for e in base_eta]
        loc = [0, *(int(np.argmin(np.abs(nodes - v))) for v in u[1:-1]), nvs]
        avl_secs: list[AvlSection] = []
        sec_eta: list[float] = []
        for k, s0 in enumerate(base):
            avl_secs.append(s0)
            sec_eta.append(base_eta[k])
            if k + 1 < len(base) and (
                deviation(s0, base[k + 1]) > tol_rad
                or _claf_deviation(s0, base[k + 1]) > CLAF_INTERP_TOL
            ):
                n0, n1 = float(nodes[loc[k]]), float(nodes[loc[k + 1]])
                for jn in range(loc[k] + 1, loc[k + 1]):
                    v = u[k] + (float(nodes[jn]) - n0) * (u[k + 1] - u[k]) / (n1 - n0)
                    if int(np.argmin(np.abs(nodes - v))) != jn:
                        v = float(nodes[jn])
                    e = v if sigma >= 0 else 1.0 - v
                    avl_secs.append(replace(section_at(e), inserted=True))
                    sec_eta.append(e)
        worst = max(deviation(a_, b_) for a_, b_ in itertools.pairwise(avl_secs))
        interp[wid] = {"inserted": sum(s.inserted for s in avl_secs), "nspan": nvs,
                       "max_deviation_deg": math.degrees(worst),
                       "tol_deg": SECTION_INTERP_TOL_DEG}
        if factors:
            gap = max(_claf_deviation(a_, b_) for a_, b_ in itertools.pairwise(avl_secs))
            interp[wid].update(max_claf_relative=gap, claf_relative_tol=CLAF_INTERP_TOL)
            if gap > CLAF_INTERP_TOL:
                msg = (f"{wid}: AVL chord weighting changes section CLAF by up to {gap:.3%}, "
                       f"above {CLAF_INTERP_TOL:.3%} at nspan {nvs}. Increase nspan.")
                warnings.append(msg)
                flags.append(ResultFlag(FLAG_SECTION_INTERP, msg, (), status="warning"))
        # controls: declared on every section whose eta lies in [eta_start, eta_end], one AVL
        # control variable per channel, each with its own parity (ruddervator = elevator +
        # rudder, elevon = elevator + aileron)
        for cid, cs in wing.control_surfaces.items():
            channels = KIND_CHANNELS.get(cs.kind)
            if channels is None:  # pragma: no cover - ControlKind is a closed Literal
                warnings.append(f"{wid}.{cid}: control kind {cs.kind!r} has no aero-table role "
                                "(contract roles: elevator, aileron, rudder, flap); not declared")
                continue
            idx = [i for i, e in enumerate(sec_eta)
                   if cs.eta_start - 1e-12 <= e <= cs.eta_end + 1e-12]
            if len(idx) < 2:  # pragma: no cover - cuts include both ends by construction
                raise SolverInputError(f"{wid}.{cid}: control spans fewer than two sections")
            xh = 1.0 - float(cs.chord_fraction)
            if flap_model == "lattice_section_force":
                physical = [avl_secs[i] for i in idx if not avl_secs[i].inserted]
                scale = lattice_flap_gain(physical, cs.chord_fraction, nvc, cspace)
            else:
                scale = plain_flap_gain(cs.chord_fraction) if flap_model else 1.0
                if flap_model == "section_force":
                    scale *= flap_force_ratio([avl_secs[i] for i in idx if not avl_secs[i].inserted])
            for ch in channels:
                sgn_dup = _channel_parity(wid, cid, cs, ch, len(channels), mir, warnings)
                signs = []
                for i0, i1 in itertools.pairwise(idx):
                    p0 = np.asarray(avl_secs[i0].le) + np.array([xh * avl_secs[i0].chord, 0, 0])
                    p1 = np.asarray(avl_secs[i1].le) + np.array([xh * avl_secs[i1].chord, 0, 0])
                    h = p1 - p0
                    h = h / np.linalg.norm(h)
                    side = _panel_side(p0[1], p1[1])
                    if ch == "aileron" and side == 0.0:
                        raise SolverInputError(
                            f"aileron channel of {wid}.{cid}: a panel touches or crosses the "
                            "x–z plane, so 'right' and 'left' aileron are undefined; split the "
                            "surface at y = 0")
                    want = _required_te(ch, side)
                    proj = float(_te_motion(h) @ want)
                    if abs(proj) < SIGN_DEFINITE_MIN:
                        raise SolverInputError(
                            f"cannot infer AVL sign of the {ch} channel of {wid}.{cid}: its TE "
                            f"moves along {_te_motion(h).round(3)}, nearly perpendicular to the "
                            f"direction {want} the {ch} channel acts along (|cos| = "
                            f"{abs(proj):.3f} < sin 15°)")
                    signs.append(math.copysign(1.0, proj))
                if len(set(signs)) != 1:
                    raise SolverInputError(f"{wid}.{cid}: hinge line changes orientation along "
                                           f"span ({ch} channel)")
                name = _safe_name(cid if len(channels) == 1 else f"{cid}_{ch[0].upper()}")
                if name in control_roles:
                    raise SolverInputError(f"duplicate AVL control name {name!r}")
                control_names.append(name)
                control_roles[name] = ch
                control_ids[name] = cid if len(channels) == 1 else f"{cid}:{ch}"
                gain_sign[name] = float(f"{signs[0] * scale:.6g}")  # as written to CONTROL
                for i in idx:
                    avl_secs[i].controls.append(AvlControl(name=name, gain=gain_sign[name], xhinge=xh,
                                                            sgn_dup=sgn_dup))
        if not mir:
            for cid, cs in wing.control_surfaces.items():
                if cs.mirror == "antisymmetric" and cs.kind not in ("aileron", "rudder"):
                    warnings.append(f"{wid}.{cid}: antisymmetric mirror ignored on a "
                                    "non-mirrored surface")
        surfaces.append(AvlSurface(
            name=_safe_name(wid), sections=avl_secs, duplicate=mir,
            nchord=int(opts["nchord"]), cspace=float(opts["cspace"]),
            nspan=nvs, sspace=float(opts["sspace"]), component=comp))
    over = {w: r for w, r in interp.items() if r["max_deviation_deg"] > SECTION_INTERP_TOL_DEG}
    if over:
        msg = ("AVL's chord-weighted spanwise interpolation (amake.f) departs from the model's "
               "linear-in-span incidence and mean line by more than "
               f"{SECTION_INTERP_TOL_DEG:g}° on " + ", ".join(
                   f"{w!r} ({r['max_deviation_deg']:.3g}° with nspan {r['nspan']})"
                   for w, r in over.items())
               + ": too few spanwise vortices to insert sections between the deck's sections; "
               "raise nspan (settings['options'])")
        warnings.append(msg)
        flags.append(ResultFlag(FLAG_SECTION_INTERP, msg, (), status="warning"))
    uncored: list[dict[str, Any]] = []
    by_id = dict(zip(geo.wings, surfaces, strict=True))
    for ov in surface_overlaps(list(by_id.items()), warnings, flags, comps):
        if not ov.uncored:
            continue
        if ov.a == ov.b:  # no lattice-coincidence check for a surface over itself
            uncored.append({"a": ov.a, "b": ov.b, "distance": ov.distance, "coincide": False,
                            "mismatch": math.nan, "tol": math.nan, "self": True})
            continue
        same, worst, tol = lattices_coincide(by_id[ov.a], by_id[ov.b])
        uncored.append({"a": ov.a, "b": ov.b, "distance": ov.distance, "coincide": same,
                        "mismatch": worst, "tol": tol})
    body_slope = None
    if opts["slender_body_pitch"]:
        body_slope = fuselage_pitch_slope(aircraft, S, c)
        warnings.append(f"experimental isolated slender fuselage Cm_alpha {body_slope:.6g}/rad "
                        "added after AVL; small angles, straight axis, no body lift, yaw, "
                        "rate or interference terms; AVL's own Xnp excludes this contribution")
    elif geo.bodies:
        warnings.append(f"bodies {sorted(geo.bodies)} not modelled (lifting surfaces only)")
    if geo.rotors:
        warnings.append(f"rotors {sorted(geo.rotors)} ignored (no slipstream/rotor model)")
    core = opts.get("vortex_core")
    if core is not None:
        try:
            core = (float(core[0]), float(core[1]))
        except (TypeError, ValueError, IndexError) as e:
            raise SolverInputError("options['vortex_core'] must be (VRCOREC, VRCOREW)") from e
        for v, (lo, hi), nm in zip(core, _CORE_RANGE, ("VRCOREC", "VRCOREW"), strict=True):
            if not lo <= v <= hi:
                raise SolverInputError(f"{nm} = {v} outside [{lo}, {hi}] (aoper.f)")
    return AvlGeometry(title=aircraft.meta.name, mach=float(mach), reference=ref,
                       surfaces=surfaces, airfoil_files=afiles, control_names=control_names,
                       control_roles=control_roles, control_gain_sign=gain_sign,
                       control_ids=control_ids, warnings=warnings, flags=flags,
                       vortex_core=core, uncored_overlaps=uncored,
                       ordinate_generator=_generator_identity(gen_used[0]) if gen_used else None,
                       section_interp=interp, body_cm_alpha=body_slope,
                       ignored_bodies=sorted(geo.bodies) if body_slope is None else [])


def _generator_identity(gen: Any) -> dict[str, Any] | None:
    """Identity of an ordinate generator: ``gen.solver_identity()`` when
    the callable provides it (``xfoil.naca_coordinates`` does), else its qualified name."""
    ident = getattr(gen, "solver_identity", None)
    if callable(ident):
        return dict(ident())
    return {"generator": f"{getattr(gen, '__module__', '?')}.{getattr(gen, '__qualname__', '?')}"}


def mass_file_text(aircraft: Any) -> str:
    """AVL ``.mass`` file from the canonical mass items (SI: Lunit = m, Munit = kg, Tunit = s).

    Each item is one line ``mass x y z Ixx Iyy Izz Ixy Ixz Iyz`` with the item's own inertia
    about its CG (structural axes, as AVL's geometry axes). AVL adds the parallel-axis terms
    (``avl_doc``, mass file section). Column order Ixx Iyy Izz Ixy Ixz Iyz with
    ``Ixy = ∫ x y dm`` (the same definition as the canonical model) is the one ``src/amass.f``
    reads (RINP(8) = Ixy, RINP(9) = Ixz); one paragraph of avl_doc 3.50 lists Ixz before Ixy,
    which the code does not follow. Used for AVL's eigenmode/trim menus only: the adapter's
    force runs do not load it, because AVL then moves the moment reference to the CG.
    """
    items = aircraft.mass.items if aircraft.mass is not None else {}
    if not items:
        raise SolverInputError("aircraft has no mass items")
    lines = ["# AeroForge-generated AVL mass file (SI)", "Lunit = 1.0 m", "Munit = 1.0 kg",
             "Tunit = 1.0 s", "g = 9.80665", "rho = 1.225",
             "#  mass   x   y   z   Ixx   Iyy   Izz   Ixy   Ixz   Iyz"]
    for iid, it in items.items():
        inn = it.inertia
        ii = ((inn.ixx, inn.iyy, inn.izz, inn.ixy, inn.ixz, inn.iyz) if inn is not None
              else (0.0,) * 6)
        vals = (it.mass, *it.cg, *ii)
        lines.append(" ".join(f"{v:.12g}" for v in vals) + f"   ! {iid}")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------------------------
# MRF parsing
# ---------------------------------------------------------------------------------------------
#: One AVL MRF number. AVL writes every MRF value with the Fortran edit descriptor ``ES23.15``
#: (``aoutmrf.f``). gfortran prints a value whose decimal exponent needs three digits *without*
#: the exponent letter (``1.234000000000000+100``, ``1.5…-120``), prints NaN as ``NaN`` and
#: infinities as ``Infinity``. All forms are numbers here; the
#: non-finite ones are rejected where values are used (:func:`_require_finite`).
_NUM = re.compile(r"^[-+]?(\d+\.?\d*|\.\d+)([eEdD][-+]?\d+|[-+]\d{3,})?$"
                  r"|^[-+]?(nan|inf|infinity)$", re.IGNORECASE)
_ELESS_EXP = re.compile(r"^([-+]?(?:\d+\.?\d*|\.\d+))([-+]\d{3,})$")


def _is_num(tok: str) -> bool:
    return bool(_NUM.match(tok))


def _f(tok: str) -> float:
    """Float of one MRF token (Fortran ``D`` exponents, E-less three-digit exponents, NaN,
    Infinity). Raises :class:`SolverError` for anything else."""
    t = tok.replace("D", "E").replace("d", "e")
    m = _ELESS_EXP.match(t)
    if m:
        t = f"{m.group(1)}e{m.group(2)}"
    try:
        return float(t)
    except ValueError:
        raise SolverError(f"AVL output token {tok!r} is not a number") from None


def _require_finite(block: str, values: Mapping[str, Any]) -> None:
    """Raise :class:`SolverError` if any value (or list element) is NaN or infinite."""
    bad = [k for k, v in values.items()
           if not np.all(np.isfinite(np.asarray(v, dtype=float)))]
    if bad:
        raise SolverError(
            f"AVL returned non-finite values in its {block} output: {', '.join(bad[:12])}"
            + (f" and {len(bad) - 12} more" if len(bad) > 12 else "")
            + ". The vortex-lattice system is singular or ill-conditioned (e.g. coincident "
            "vortex sheets); no result is returned")


def parse_mrf_values(text: str) -> dict[str, Any]:
    """Generic parser for AVL MRF files: ``numbers… | [description :] name1, name2, …``.

    Returns ``{name: float}``; a name ending in ``*`` maps to the list of values (one per
    control or design variable). Later duplicates overwrite earlier ones (MRF files repeat the
    total-force block at the top of derivative files; the values are identical).

    Every ``|`` line of an MRF file carries only numbers left of the bar (the title, the only
    free text AVL echoes, is written without ``|``: :meth:`AvlGeometry.to_avl_text`). A line
    whose left side does not parse, or whose value count does not match its names, raises
    :class:`SolverError` instead of being dropped.
    """
    out: dict[str, Any] = {}
    for line in text.splitlines():
        if "|" not in line:
            continue
        left, right = line.split("|", 1)
        toks = left.split()
        if not toks:
            continue
        if not all(_is_num(t) for t in toks):
            raise SolverError(f"unparseable AVL output line: {line.strip()!r}")
        label = right.split(":")[-1] if ":" in right else right
        names = [n.strip() for n in label.split(",") if n.strip()]
        vals = [_f(t) for t in toks]
        if len(names) == 1 and names[0].endswith("*"):
            out[names[0]] = vals
        elif len(names) == len(vals):
            out.update(zip(names, vals, strict=True))
        elif len(vals) == 1:
            out[label.strip()] = vals[0]
        else:
            raise SolverError(f"AVL output line has {len(vals)} values for {len(names)} names: "
                              f"{line.strip()!r}")
    return out


def parse_mrf_controls(text: str) -> list[tuple[str, float]]:
    """``CONTROL`` block of an MRF total-force file: ``[(name, value_deg), …]``."""
    lines = text.splitlines()
    for i, ln in enumerate(lines):
        if ln.strip() == "CONTROL":
            n = int(lines[i + 1].split()[0])
            res = []
            for k in range(n):
                t = lines[i + 2 + k].split()
                res.append((t[1], _f(t[0])))
            return res
    return []


def parse_mrf_hinge(text: str) -> dict[str, float]:
    """``HM`` file: control name → Chinge (referred to Sref·Cref). Non-finite → SolverError."""
    out: dict[str, float] = {}
    for line in text.splitlines():
        if "Hinge Moments" in line and "|" in line:
            t = line.split("|", 1)[0].split()
            if len(t) != 2 or not _is_num(t[0]):
                raise SolverError(f"unparseable AVL hinge-moment line: {line.strip()!r}")
            out[t[1]] = _f(t[0])
    _require_finite("hinge-moment (HM)", out)
    return out


STRIP_COLUMNS = ("j", "Xle", "Yle", "Zle", "Chord", "Area", "c_cl", "ai", "cl_perp", "cl", "cd",
                 "cdv", "cm_c/4", "cm_LE", "C.P.x/c")
_STRIP_HEADER = re.compile(r"\|\s*Surface #, # Chordwise, # Spanwise, First strip")
_SURF_COUNT = re.compile(r"^\s*(\d+)\s*\|\s*(# )?surfaces\s*$")


def parse_mrf_strips(text: str) -> dict[str, np.ndarray]:
    """``FS`` file: strip table (all surfaces in order) plus the surface index of each strip.

    Each surface block states its spanwise strip count (``Surface #, # Chordwise,
    # Spanwise, First strip``); a block with a different number of parsed rows, a strip row with
    a token that is not a number, or a non-finite value raises :class:`SolverError` (a
    dropped row used to leave the strip arrays silently short). The file's
    ``<n> | surfaces`` header must match the number of ``SURFACE`` blocks, and a strip header or
    row before the first ``SURFACE`` raises too.
    """
    rows: list[list[float]] = []
    surf: list[int] = []
    names: list[str] = []
    expected: list[int] = []
    declared: int | None = None
    lines = text.splitlines()
    i = 0
    cur = -1
    while i < len(lines):
        s = lines[i].strip()
        if s == "SURFACE":
            cur += 1
            if i + 1 >= len(lines):
                raise SolverError("AVL strip-force file ends after a SURFACE keyword")
            names.append(lines[i + 1].strip())
            expected.append(-1)
            i += 2
            continue
        if declared is None and cur < 0:
            m = _SURF_COUNT.match(lines[i])
            if m:
                declared = int(m.group(1))
        toks = s.split()
        is_row = bool(toks) and re.fullmatch(r"\d+", toks[0]) is not None and "|" not in s
        if cur < 0 and (_STRIP_HEADER.search(s) or is_row):
            raise SolverError("AVL strip-force file has strip data before its first SURFACE "
                              f"keyword: {s!r}")
        if _STRIP_HEADER.search(s):
            expected[cur] = int(s.split("|", 1)[0].split()[2])
        if is_row:
            if len(toks) != len(STRIP_COLUMNS) or not all(_is_num(t) for t in toks):
                raise SolverError(f"unparseable AVL strip-force row: {s!r}")
            rows.append([_f(t) for t in toks])
            surf.append(cur)
        i += 1
    if not rows:
        raise SolverError("AVL strip-force file has no strip rows")
    if declared is None or declared != len(names):
        raise SolverError(f"AVL strip-force file declares {declared} surfaces but has "
                          f"{len(names)} SURFACE blocks")
    missing_hdr = [names[k] for k, e in enumerate(expected) if e < 0]
    if missing_hdr:
        raise SolverError(f"AVL strip-force file: no strip-count header for {missing_hdr}")
    counts = np.bincount(np.asarray(surf), minlength=len(names))
    for k, (n_exp, n_got) in enumerate(zip(expected, counts, strict=True)):
        if n_exp >= 0 and n_exp != n_got:
            raise SolverError(f"AVL strip-force file: surface {names[k]!r} states {n_exp} "
                              f"strips but {n_got} rows were read")
    a = np.asarray(rows)
    out = {c: a[:, k] for k, c in enumerate(STRIP_COLUMNS)}
    _require_finite("strip-force (FS)", out)
    out["surface_index"] = np.asarray(surf)
    out["surface_names"] = np.asarray(names)  # type: ignore[assignment]
    return out


# ---------------------------------------------------------------------------------------------
# adapter
# ---------------------------------------------------------------------------------------------
@dataclass
class AvlCase:
    """Translated AVL input (see :meth:`AvlAdapter.translate`)."""

    geometry: AvlGeometry
    conditions: list[FlightCondition]
    mach: np.ndarray
    q_dyn: np.ndarray
    controls: dict[str, float]  # AVL control name → AeroForge δ [rad]
    control_keys: dict[str, list[str]]  # role or surface id → AVL control names
    derivatives: bool
    derivative_vars: tuple[str, ...]
    strips: bool
    hinge_moments: bool
    options: dict[str, Any]
    executable: Path
    version: str | None
    warnings: list[str] = field(default_factory=list)
    #: SHA-256 of ``executable`` at translate time (K1)
    executable_sha256: str | None = None
    #: lattice-study geometries, coarse → medium (the reported lattice is ``geometry``)
    study: list[AvlGeometry] = field(default_factory=list)
    #: study tolerances (:data:`CONVERGENCE_DEFAULTS`); None = study disabled
    convergence: dict[str, Any] | None = None


_DETECT_CACHE: dict[tuple[str, int, int, int, int, int], Availability] = {}


def solver_identity(executable: Path | str, sha256: str | None, version: str | None,
                    translation_version: str | None = None,
                    ordinate_generator: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """``settings["solver_identity"]`` of an external-solver result (K1): the executable path
    and SHA-256 actually run, the banner version and (AVL) the translation version.

    When the executable is a wrapper script, ``script_targets`` lists the programs it names,
    with their SHA-256. When airfoil ordinates came from another program
    (XFOIL for NACA 5-digit sections in AVL), ``ordinate_generator`` is that program's identity."""
    ident: dict[str, Any] = {"executable": str(executable), "executable_sha256": sha256,
                             "version": version}
    targets = script_targets(executable)
    if targets:
        ident["script_targets"] = [{"path": p, "sha256": h} for p, h in targets]
    if translation_version is not None:
        ident["translation_version"] = translation_version
    if ordinate_generator is not None:
        ident["ordinate_generator"] = dict(ordinate_generator)
    return ident


def key_identity(ident: Any) -> Any:
    """``solver_identity`` without filesystem paths (for cache keys: the same binaries give the
    same key in any checkout). Digests, versions and the translation version remain."""
    if isinstance(ident, Mapping):
        return {k: key_identity(v) for k, v in ident.items() if k not in ("executable", "path")}
    if isinstance(ident, list):
        return [key_identity(v) for v in ident]
    return ident


def _detect_exe(name: str, pattern: str, timeout_s: float = 15.0, *,
                supported: Sequence[str] | None = None) -> Availability:
    exe = find_executable(name)
    if exe is None:
        return Availability(False, reason=(
            f"{name} executable not found in the tools folder or on PATH; see Updates & Data → "
            f"Solvers in the app for where to put it (or build it with scripts/build_{name}.sh)"))
    st = exe.stat()
    key = (str(exe), st.st_ino, st.st_dev, st.st_size, st.st_mtime_ns,
           change_time_ns(exe, st))
    if key in _DETECT_CACHE:
        return _DETECT_CACHE[key]
    with tempfile.TemporaryDirectory(prefix=f"aeroforge-detect-{name}-") as td:
        res = run_subprocess([exe], cwd=td, stdin_text="quit\n",
                             limits=RunLimits(timeout_s=timeout_s))
    m = re.search(pattern, res.stdout)
    if res.timed_out or m is None:
        av = Availability(False, location=str(exe),
                          reason=f"{exe} did not print a version banner "
                                 f"(rc={res.returncode}, timed_out={res.timed_out})")
    elif supported is not None and m.group(1) not in supported:
        av = Availability(False, version=m.group(1), location=str(exe),
                          reason=f"{exe} is {name} {m.group(1)}; AeroForge's {name} adapter supports "
                                 f"{', '.join(supported)} only. Updates & Data → Solvers in the app "
                                 f"shows the tools folder to put a supported build in (build one "
                                 f"with scripts/build_{name}.sh)")
    else:
        av = Availability(True, version=m.group(1), location=str(exe),
                          executable_sha256=executable_sha256(exe))
    _DETECT_CACHE[key] = av
    return av


def _atmos(altitude: float, delta_isa: float) -> tuple[float, float] | None:
    """(speed of sound [m/s], density [kg/m³]) via the AeroSandbox ISA, or None if absent."""
    try:
        from aeroforge.solvers.aero._asb import atmosphere

        at = atmosphere(altitude, delta_isa)
        return float(at.speed_of_sound()), float(at.density())
    except ImportError:
        return None


_DOMAIN = (
    DomainBound("alpha", -10 * DEG, 10 * DEG, "rad",
                "AeroForge policy for a linear inviscid method without stall modelling"),
    DomainBound("beta", -10 * DEG, 10 * DEG, "rad", "AeroForge policy for a linear method"),
    DomainBound("mach", 0.0, 0.6, "1",
                "avl_doc 3.52: Prandtl-Glauert 'expected valid' up to M≈0.6 for unswept "
                "surfaces (use M cos Λ for swept); not yet verified by AeroForge"),
)


# ---- model-form uncertainty (#184) ------------------------------------------------------------
_TN1270 = ("Neely, Bollech, Westrick, Graham, NACA TN 1270 (1947) Table II, smooth leading edge; "
           "benchmark cases neely1947.wing-* (validation/benchmarks/cases); comparison: "
           "tests/verify_avl_xfoil_wings.py (A1) and validation/benchmarks/score.py")
_A51G31 = ("Kolbe, Boltz, NACA RM A51G31 (1951) Fig. 5, digitised "
           "(validation/reference/kolbe_boltz_rma51g31.json); comparison: "
           "tests/verify_avl_xfoil_wings.py (A2)")
_ISOLATED = ("one mirrored, planar, straight-tapered wing (two sections; no other surface, no "
             "body)", "β = 0, p = q = r = 0, no control deflection",
             "cosine spacing both ways (Cspace = Sspace = 1)")
_COND_TN1270 = (*_ISOLATED, "NACA 44-series sections (as AVL reads them: 4 % camber at 0.4 c), "
                "12-24 % thick, linear washout 2.4-4.5°",
                "twist assumed linear in span between root and tip (TN 1270 does not state the "
                "twist law)")
_COND_A51G31 = (*_ISOLATED, "symmetric sections about 10 % thick (NACA 64A010 normal to the 45° "
                "line; compared as NACA 0010, which AVL reads with the same zero camber), no "
                "twist")
_MACH_NOTE = ("compared at M {m}; below it Prandtl-Glauert changes AVL's slopes by ≤ "
              "{pg:.1%}, as it does the measured ones")
_LAT_NOTE = ("lattices compared (per semispan, nchord × nspan): {lats}; the envelopes cover "
             "all of them")


def _section_bounds(prefix: str, camber: tuple[float, float], thick: tuple[float, float],
                    camber_x: tuple[float, float] | None, why: str) -> tuple[DomainBound, ...]:
    out = [DomainBound(f"camber_{prefix}", *camber, "1", f"largest mean-line ordinate / chord as "
                       f"AVL reads it (GETCAM, avl_camber); {why}"),
           DomainBound(f"thickness_{prefix}", *thick, "1", f"thickness / chord; {why}")]
    if camber_x is not None:
        out.append(DomainBound(f"camber_x_{prefix}", *camber_x, "1",
                               f"chordwise position of the largest camber; {why}"))
    return tuple(out)


_REG_TN1270 = (
    DomainBound("aspect_ratio", 8.0, 12.1, "1", "TN 1270 wings: AR 8.03-12.06"),
    DomainBound("taper", 0.285, 0.401, "1", "TN 1270 taper ratios 2.5:1 and 3.5:1"),
    DomainBound("sweep_c4", -0.1 * DEG, 0.1 * DEG, "rad",
                "TN 1270 quarter-chord line straight and unswept (±0.1° for rounding)"),
    DomainBound("washout", -4.55 * DEG, -2.35 * DEG, "rad",
                "tip incidence − root incidence: TN 1270 washout 2.4-4.5°"),
    *_section_bounds("root", (0.038, 0.042), (0.145, 0.245), (0.35, 0.45),
                     "TN 1270 roots NACA 4414.7-4424"),
    *_section_bounds("tip", (0.038, 0.042), (0.115, 0.125), (0.35, 0.45),
                     "TN 1270 tips NACA 4412"),
    DomainBound("reynolds", 2.8e6, 4.4e6, "1",
                "on the reference chord; TN 1270 Table II: 2.87-4.32 million"),
    DomainBound("mach", 0.0, 0.15, "1", _MACH_NOTE.format(m=0.15, pg=1 / math.sqrt(1 - 0.15**2) - 1)),
    DomainBound("alpha", -4 * DEG, 6 * DEG, "rad", "compared α window (linear range)"),
    DomainBound("nchord", 12, 24, "1", _LAT_NOTE.format(lats="12 × 24, 16 × 32, 16 × 48, 24 × 72")),
    DomainBound("nspan", 24, 72, "1", _LAT_NOTE.format(lats="12 × 24, 16 × 32, 16 × 48, 24 × 72")))
_REG_A51G31 = (
    DomainBound("aspect_ratio", 2.95, 3.05, "1", "RM A51G31: AR 3"),
    DomainBound("taper", 0.49, 0.51, "1", "RM A51G31: taper 0.5"),
    DomainBound("sweep_c4", 45.5 * DEG, 45.7 * DEG, "rad",
                "RM A51G31: 45° at 29.6 % chord (Fig. 1), quarter-chord sweep 45.59°"),
    DomainBound("washout", -0.05 * DEG, 0.05 * DEG, "rad", "RM A51G31: no twist"),
    *_section_bounds("root", (-0.001, 0.001), (0.095, 0.105), None, "RM A51G31: symmetric, 10 %"),
    *_section_bounds("tip", (-0.001, 0.001), (0.095, 0.105), None, "RM A51G31: symmetric, 10 %"),
    DomainBound("reynolds", 3.9e6, 4.1e6, "1", "on the reference chord; RM A51G31: 4.0 million"),
    DomainBound("mach", 0.0, 0.25, "1", _MACH_NOTE.format(m=0.25, pg=1 / math.sqrt(1 - 0.25**2) - 1)),
    DomainBound("alpha", -2 * DEG, 6 * DEG, "rad",
                "AVL α points; measured slope fitted over C_L −0.1…0.3 (no leading-edge "
                "separation)"),
    DomainBound("nchord", 12, 30, "1", _LAT_NOTE.format(lats="12 × 24, 20 × 40, 30 × 60")),
    DomainBound("nspan", 24, 60, "1", _LAT_NOTE.format(lats="12 × 24, 20 × 40, 30 × 60")))

#: Model-form uncertainty of AVL 3.52 against wind-tunnel data for isolated wings (measured
#: 2026-12-14, translation 3, envelopes over the lattices of the regime and the benchmark
#: scorer's 12 × 24 values, rounded outward to 0.1 % or 0.001). Per wing at 16 × 48, TN 1270
#: 2.5-10-44.20 / 2.5-12-44.24 / 2.5-8-44.16 / 2.5-8-44.24 / 3.5-10-44.18.4 / 3.5-12-44.22.1 /
#: 3.5-8-44.14.7: C_Lα +2.14/+4.73/+1.53/+4.64/+3.17/+4.88/+2.51 %; dC_m/dC_L +0.0054/−0.0168/
#: −0.0047/−0.0137/−0.0144/−0.0106/−0.0034; α_L0 +0.317/+0.064/+0.467/−0.231/+0.402/+0.365/
#: +0.326°; C_m(L=0) −0.0088/−0.0066/−0.0046/−0.0190/−0.0058/−0.0154/−0.0065. At 12 × 24 the
#: extremes are C_Lα +4.91 % (3.5-12-44.22.1, scorer) and α_L0 +0.483° (2.5-8-44.16, scorer).
#: RM A51G31: C_Lα −2.18…−2.04 %, dC_m/dC_L +0.0062…+0.0071 over its lattices. dC_m/dC_L is
#: about the benchmark's reference point in units of its reference chord (TN 1270: MAC), so the
#: neutral point's error is −Δ(dC_m/dC_L) c̄.
#:
#: α_L0 and C_m(L=0) rest on an assumption: TN 1270 does not state the twist law, and the cases
#: take the twist linear in span (the model's convention, which the deck now follows, #176). A
#: ruled wing (straight generators from root to tip) has AVL's own chord-weighted
#: interpolation; under that reading the α_L0 errors at 16 × 48 are −0.226/−0.417/−0.215/
#: −0.625/−0.203/−0.254/−0.269° (AVL below the measurement on all seven, 2.5-8-44.24 outside
#: the 0.5° tolerance) instead of the values above. The slopes C_Lα and dC_m/dC_L do not
#: depend on the reading.
MODEL_FORM: tuple[ModelFormUncertainty, ...] = (
    ModelFormUncertainty("CL_alpha", 0.015, 0.050, _REG_TN1270, _COND_TN1270, _TN1270,
                         7, "AVL over-predicts the lift-curve slope (inviscid, no thickness)"),
    ModelFormUncertainty("dCm_dCL", -0.017, 0.006, _REG_TN1270, _COND_TN1270, _TN1270,
                         7, "aerodynamic centre within 1.7 % c̄ (AVL aft of the measured "
                         "one on 6 of 7 wings)", error_kind="absolute"),
    ModelFormUncertainty("alpha_L0_deg", -0.233, 0.483, _REG_TN1270, _COND_TN1270,
                         _TN1270, 7, "zero-lift angle, degrees, with the twist linear in span; "
                         "a ruled wing gives −0.625…−0.203° (above)", error_kind="absolute"),
    ModelFormUncertainty("Cm_L0", -0.020, -0.004, _REG_TN1270, _COND_TN1270, _TN1270,
                         7, "zero-lift moment about the quarter-chord line, twist linear in "
                         "span; AVL more nose-down on all seven", error_kind="absolute"),
    ModelFormUncertainty("CL_alpha", -0.022, -0.020, _REG_A51G31, _COND_A51G31,
                         _A51G31, 1, "one wing; digitised curves"),
    ModelFormUncertainty("dCm_dCL", 0.006, 0.008, _REG_A51G31, _COND_A51G31, _A51G31,
                         1, "one wing; digitised curves", error_kind="absolute"),
)

#: Outputs with a stated model-form error inside a compared regime, and the metric stating it.
#: C_L and C_m themselves are not cleared: their zero-lift values depend on the twist law
#: assumed for TN 1270 (above).
BENCHMARKED = {"CL_alpha": "CL_alpha", "x_np_struct": "dCm_dCL", "x_np_avl_struct": "dCm_dCL"}

_ECHO = ("velocity", "altitude", "alpha", "beta", "p", "q", "r", "mach", "q_dyn")


def _section_shape(geom: AvlGeometry, sec: AvlSection) -> tuple[float, float, float]:
    """(largest camber, its chordwise position, thickness) of ``sec`` / chord, as AVL reads
    the section: NACA 4-digit digits, or :func:`avl_camber` of the ``AFILE``."""
    kind, name = sec.airfoil
    if kind == "naca":
        m, p, t = int(name[0]) / 100, int(name[1]) / 10, int(name[2:]) / 100
        return m, p, t
    x, c, th = avl_camber(np.asarray(geom.airfoil_files[name], dtype=float))
    i = int(np.argmax(np.abs(c)))
    return float(c[i]), float(x[i]), float(np.max(th))


def _reynolds(case: AvlCase) -> np.ndarray | None:
    """Reynolds number on the reference chord per condition (ISA), or None without the ISA
    (no 'aero' extra, as on Windows arm64). ``_asb.atmosphere`` imports AeroSandbox when it
    is called, so the guard covers the calls, not only the import of ``_asb``."""
    from aeroforge.solvers.aero._asb import atmosphere

    out = []
    try:
        for fc in case.conditions:
            at = atmosphere(fc.altitude, fc.delta_isa)
            out.append(float(at.density()) * fc.velocity * case.geometry.reference.cbar
                       / float(at.dynamic_viscosity()))
    except ImportError:
        return None
    return np.array(out)


def benchmark_point(case: AvlCase) -> tuple[dict[str, np.ndarray] | None, str]:
    """Values of ``case`` named in the regimes of :data:`MODEL_FORM` (planform, twist,
    sections as AVL reads them, Reynolds and Mach numbers, α, lattice), or None and the reason
    the case is not an isolated straight-tapered wing (:data:`_ISOLATED`)."""
    g = case.geometry
    if (case.options.get("trailing_leg_forces") or g.body_cm_alpha is not None
            or any(abs(v) != 1 for v in g.control_gain_sign.values())
            or any(sec.claf != 1.0 for s in g.surfaces for sec in s.sections)):
        return None, "experimental corrections outside the baseline AVL comparison"
    if g.ignored_bodies:
        return None, f"bodies {g.ignored_bodies} are not modelled"
    if len(g.surfaces) != 1:
        return None, f"{len(g.surfaces)} lifting surfaces (compared: one wing)"
    srf = g.surfaces[0]
    base = sorted((s for s in srf.sections if not s.inserted), key=lambda s: s.le[1])
    if not srf.duplicate or len(base) != 2:
        return None, (f"surface {srf.name!r} is not a mirrored wing of two sections "
                      f"({len(base)} sections, mirrored: {srf.duplicate})")
    r, t = base
    semi = t.le[1] - r.le[1]
    if abs(r.le[1]) > 1e-6 * semi or abs(t.le[2] - r.le[2]) > 1e-6 * semi:
        return None, f"surface {srf.name!r} is not planar with its root on the plane of symmetry"
    if any(abs(v) > 0.0 for fc in case.conditions for v in (fc.beta, fc.p, fc.q, fc.r)):
        return None, "β, p, q or r is not zero"
    if any(abs(v) > 0.0 for v in case.controls.values()):
        return None, "a control surface is deflected"
    if float(f"{srf.cspace:.6g}") != 1.0 or float(f"{srf.sspace:.6g}") != 1.0:
        return None, f"lattice spacing Cspace {srf.cspace:g}, Sspace {srf.sspace:g} (compared: 1, 1)"
    re_ = _reynolds(case)
    if re_ is None:
        return None, "Reynolds number unknown (no ISA)"
    x_c4 = (t.le[0] + t.chord / 4) - (r.le[0] + r.chord / 4)
    one = np.ones(len(case.conditions))
    # b = 2 semi, S = semi (c_r + c_t): AR = b² / S
    out = {"aspect_ratio": one * 4 * semi / (r.chord + t.chord),
           "taper": one * t.chord / r.chord,
           "sweep_c4": one * math.atan2(x_c4, semi),
           "washout": one * math.radians(t.ainc_deg - r.ainc_deg),
           "reynolds": re_,
           "mach": np.asarray(case.mach, dtype=float) * one,
           "alpha": np.array([fc.alpha for fc in case.conditions]),
           "nchord": one * srf.nchord, "nspan": one * srf.nspan}
    for tag, sec in (("root", r), ("tip", t)):
        cmax, xc, th = _section_shape(g, sec)
        out |= {f"camber_{tag}": one * cmax, f"camber_x_{tag}": one * xc,
                f"thickness_{tag}": one * th}
    return out, ""


def _outside(m: ModelFormUncertainty, point: Mapping[str, np.ndarray]) -> str:
    """The regime bounds of ``m`` that ``point`` violates, e.g. ``"RM A51G31: washout …"``."""
    bad = []
    for b in m.regime:
        v = point.get(b.variable)
        if v is None:
            continue
        lo, hi = float(np.min(v)), float(np.max(v))
        if not (b.contains(lo) and b.contains(hi)):
            sc = 180 / math.pi if b.unit == "rad" else 1.0
            bad.append(f"{b.variable} {lo * sc:.4g}…{hi * sc:.4g} not in "
                       f"[{b.lo * sc:.4g}, {b.hi * sc:.4g}]")
    return f"{m.benchmark.split(',')[0]}…: " + ", ".join(bad)


def model_form_flags(case: AvlCase, vals: Mapping[str, Any]
                     ) -> tuple[list[ResultFlag], list[ModelFormUncertainty]]:
    """``avl.no_experimental_benchmark`` on the outputs without a stated model-form error.

    Inside one of the regimes of :data:`MODEL_FORM` (every condition of the run in it) the
    outputs of :data:`BENCHMARKED` are left unflagged and the applicable entries returned;
    every other output, and every output of a run outside all the regimes, is flagged."""
    outs = tuple(k for k in vals if k not in _ECHO)
    point, why = benchmark_point(case)
    applicable: list[ModelFormUncertainty] = []
    if point is not None:
        n = len(case.conditions)
        applicable = [m for m in MODEL_FORM
                      if all(m.applies({k: float(v[i]) for k, v in point.items()})
                             for i in range(n))]
        if not applicable:
            why = "; ".join(_outside(m, point) for m in MODEL_FORM if m.metric == "CL_alpha")
    metrics = {m.metric for m in applicable}
    cleared = {k for k, m in BENCHMARKED.items() if m in metrics and k in vals}
    if not cleared:
        return [ResultFlag(
            code="avl.no_experimental_benchmark", quantities=outs,
            message=f"AVL result outside the regimes compared with experiment ({why}); "
                    "model-form uncertainty unknown (compared regimes: "
                    "Manifest.model_form_uncertainty)")], applicable
    rest = tuple(k for k in outs if k not in cleared)
    return [ResultFlag(
        code="avl.no_experimental_benchmark", quantities=rest,
        message=f"only {', '.join(sorted(cleared))} have been compared with experiment in "
                "this regime (Manifest.model_form_uncertainty); the model-form uncertainty "
                "of the other outputs is unknown")], applicable


#: Static array limits of the AVL 3.52 build (``src/ADIMEN.INC``): vortices, strips,
#: surfaces, control variables. Exceeding them makes AVL stop with an error, so they are
#: checked before running.
AVL_LIMITS = {"NVMAX": 5000, "NSMAX": 500, "NFMAX": 100, "NDMAX": 30}


#: Structured warning: the lattice study raised a surface's ``nspan`` so
#: that its coarsest level (nspan / 4) can place every section; the reported result is on the
#: raised lattice.
FLAG_LATTICE_ADJUSTED = "avl.lattice_adjusted"


def _placeable(srf: AvlSurface, nspan: int, *, base_only: bool = True) -> bool:
    """Can AVL place every section of ``srf`` with ``nspan`` strips per half (:func:`avl_lattice`
    reproduces AVL's own refusal exactly)?

    With ``base_only`` only the model and control-break sections count: the sections
    :func:`aircraft_to_avl` inserts for the interpolation are chosen per lattice, at its own
    nodes, and are placeable by construction."""
    secs = [s for s in srf.sections if not s.inserted] if base_only else srf.sections
    try:
        avl_lattice(replace(srf, nspan=int(nspan), sections=secs))
    except SolverInputError:
        return False
    return True


def _check_placeable(geom: AvlGeometry, wids: Sequence[str]) -> None:
    """Refuse a lattice that AVL cannot place before running AVL, naming the
    surface and the smallest ``nspan`` that works (AVL itself only stops, and the adapter used to
    report a missing force file)."""
    for wid, srf in zip(wids, geom.surfaces, strict=True):
        if _placeable(srf, srf.nspan, base_only=False):
            continue
        if _placeable(srf, srf.nspan):  # pragma: no cover - inserted sections sit on nodes
            raise SolverError(f"internal: the sections inserted on surface {wid!r} for AVL's "
                              "interpolation cannot be placed on its lattice")
        n = next((k for k in range(srf.nspan + 1, AVL_LIMITS["NSMAX"] + 1)
                  if _placeable(srf, k)), None)
        hint = (f"set options['nspan_by_surface'] = {{{wid!r}: {n}}} (or nspan ≥ {n})"
                if n is not None else "no nspan within AVL's strip limit places them: merge "
                "or respace the sections")
        raise SolverInputError(
            f"AVL cannot place every section of surface {wid!r} on its spanwise lattice "
            f"(nspan {srf.nspan} strips per half, {len(srf.sections)} sections; AVL stops with "
            f"'Insufficient number of spanwise vortices'): {hint}")


def _study_nspan(geom: AvlGeometry, wids: Sequence[str]) -> dict[str, int | None]:
    """For each surface whose study levels (nspan / 4, / 2, / 1) cannot all be
    placed, the smallest nspan = 4 m whose levels m, 2 m, 4 m all can (refinement ratio stays
    exactly 2), or None if none within AVL's strip limit. Surfaces that need nothing are
    omitted."""
    out: dict[str, int | None] = {}
    for wid, srf in zip(wids, geom.surfaces, strict=True):
        m = srf.nspan // 4
        if all(_placeable(srf, k * m) for k in (1, 2, 4)):
            continue
        out[wid] = None
        for mm in range(m + 1, AVL_LIMITS["NSMAX"] // 4 + 1):
            if all(_placeable(srf, k * mm) for k in (1, 2, 4)):
                out[wid] = 4 * mm
                break
    return out


def _check_array_limits(geom: AvlGeometry) -> None:
    n_strip = sum(s.nspan * (2 if s.duplicate else 1) for s in geom.surfaces)
    n_surf = sum(2 if s.duplicate else 1 for s in geom.surfaces)
    n_sec = max((len(s.sections) for s in geom.surfaces), default=0)
    for label, n, lim in (("vortices", geom.n_vortex, AVL_LIMITS["NVMAX"]),
                          ("strips", n_strip, AVL_LIMITS["NSMAX"]),
                          ("sections on one surface (ainput.f NWRK)", n_sec, AVL_LIMITS["NSMAX"]),
                          ("surfaces", n_surf, AVL_LIMITS["NFMAX"]),
                          ("control variables", len(geom.control_names), AVL_LIMITS["NDMAX"])):
        if n > lim:
            raise SolverInputError(f"AVL lattice has {n} {label}; this AVL build allows {lim} "
                                   "(src/ADIMEN.INC). Reduce nchord/nspan.")


def _check_control_core(geom: AvlGeometry) -> None:
    """Reject a finite-lattice gain if the component core envelops a collocation point."""
    for surface in geom.surfaces:
        if not any(sec.controls for sec in surface.sections):
            continue
        # AVL 3.52 aic.f VVOR: even CORE 0 0 leaves this core on the same component.
        # At that radius VORVELC changes the bound-leg denominator by a factor √2.
        lattice = avl_lattice(surface)
        bound = lattice.rv2 - lattice.rv1
        cross = np.cross(lattice.rc - lattice.rv1, bound)
        radius = 1e-4 * lattice.w
        if np.any(np.linalg.norm(cross, axis=1) <= radius * np.linalg.norm(bound, axis=1)):
            raise SolverInputError(
                f"{surface.name}: collocation point inside its bound vortex core; "
                "increase nspan or reduce nchord for lattice_section_force")


class AvlAdapter:
    """AVL 3.52 vortex-lattice adapter (subprocess, project-local binary)."""

    manifest = Manifest(
        id="avl",
        name="AVL 3.52 vortex-lattice method (Drela & Youngren)",
        licence="GPL-2.0-or-later (AVL source headers); separate program, not linked",
        analysis_types=("aero_coefficients", "aero_derivatives", "span_loading",
                        "hinge_moments", "aero_database"),
        inputs=(
            Quantity("aircraft", "-", "aeroforge.model.Aircraft (lifting surfaces, controls)"),
            Quantity("moment_ref_struct", "m", "moment reference point, structural frame"),
            Quantity("velocity", "m/s", "true airspeed (sets Mach and dynamic pressure)"),
            Quantity("altitude", "m", "geometric altitude"),
            Quantity("alpha, beta", "rad", "aerodynamic angles"),
            Quantity("p, q, r", "rad/s", "body rates about the moment reference"),
            Quantity("controls", "rad", "AeroForge deflections by role or surface id"),
        ),
        outputs=(
            Quantity("CL, CD", "1", "stability-axis lift/drag (CD inviscid near-field)"),
            Quantity("CY, Cl, Cm, Cn", "1", "body-axis side force and moments about ref"),
            Quantity("CD_wind, CY_wind", "1", "wind-axis drag and side force"),
            Quantity("CL_trefftz, CDi_trefftz, span_efficiency", "1",
                     "Trefftz-plane lift, induced drag and span efficiency"),
            Quantity("<C>_<v>", "1/rad or 1", "analytic derivatives, v ∈ alpha, beta [1/rad], "
                     "p, q, r [per unit p̂, q̂, r̂, body axes]"),
            Quantity("<C>_delta_<key>", "1/rad", "control derivatives per AeroForge role or "
                     "surface id"),
            Quantity("x_np_struct", "m", "neutral point x = x_ref − Cm_alpha c̄/CN_alpha"),
            Quantity("x_np_avl_struct", "m", "AVL's own Xnp (from CLa, Cma)"),
            Quantity("hinge_coeff_<surface>", "1", "hinge moment / (q Sref Cref), positive "
                     "in the AeroForge positive-deflection direction"),
            Quantity("hinge_moment_<surface>", "N*m", "dimensional hinge moment"),
            Quantity("strip_*", "m, m^2 or 1", "strip y, z, chord, area, width, cl, "
                     "c·cn/c̄ (AVL c_cl, normal to the strip), cd, cm_c/4"),
        ),
        conventions=(
            "geometry axes = structural (x aft, y right, z up); AVL 'standard' output axes "
            "(X fwd, Y right, Z down) = AeroForge body FRD; rates body-axis (OPER option R "
            "toggled); default control gain ±1, optional R721 scaling; AVL control variable = AeroForge "
            "deflection in degrees (docs/conventions.md signs); converted to radians"),
        valid_domain=_DOMAIN,
        fidelity=Fidelity.POTENTIAL_FLOW,
        cost_class=CostClass.SECONDS,
        validation_status=ValidationStatus.NUMERICALLY_VERIFIED,
        known_limitations=(
            "inviscid, linear: no stall, CD is induced drag only (no CDCL/CDp declared)",
            "control deflections and section incidence act by tilting panel normals "
            "(small-angle model); the lattice is not displaced",
            "no body in lattice; optional isolated pitch moment only; slipstream ignored",
            "section slopes, sealed flap effectiveness and fuselage pitch are experimental",
            "Prandtl-Glauert compressibility only",
            "NACA 5-digit sections need XFOIL to generate ordinates (AVL NACA is 4-digit)",
            "quasi-steady: no alpha-dot derivatives",
        ),
        homepage="https://web.mit.edu/drela/Public/web/avl/",
        version_source="banner of the executable ('Version 3.52')",
        model_form_uncertainty=MODEL_FORM,
    )

    def detect(self) -> Availability:
        try:
            return _detect_exe(EXECUTABLE, r"Athena Vortex Lattice\s+Program\s+Version\s+(\S+)",
                               supported=SUPPORTED_VERSIONS)
        except Exception as e:  # never raise from detect
            return Availability(False, reason=f"detect failed: {e}")

    # ---- translate -----------------------------------------------------------------------------
    def translate(self, model_view: Any, settings: Mapping[str, Any]) -> AvlCase:
        """Build an :class:`AvlCase`.

        ``model_view``: canonical :class:`aeroforge.model.Aircraft` or
        ``{"aircraft": Aircraft, "moment_ref_struct": [x, y, z]}``.

        Settings: ``conditions`` (list of :class:`FlightCondition` or dicts, incl.
        ``operating_condition`` names, as for the AeroSandbox adapters), ``mach`` (optional
        scalar/list overriding Mach from V and the ISA speed of sound), ``controls`` ({role or
        surface id: δ [rad]}), ``derivatives`` (bool), ``derivative_vars``, ``strips`` (bool,
        default True), ``hinge_moments`` (bool, default True), ``options`` (lattice and
        experimental corrections, see :func:`aircraft_to_avl`).
        """
        check_settings_keys(self.manifest.id, settings, (
            "conditions", "mach", "controls", "derivatives", "derivative_vars",
            "strips", "hinge_moments", "convergence", "options",
        ), options=DEFAULT_OPTIONS.keys() | CORRECTION_DEFAULTS.keys())
        from aeroforge.model import Aircraft
        from aeroforge.solvers.aero.asb3d import _conditions

        av = self.detect()
        if not av.available or av.location is None:
            raise SolverInputError(f"AVL unavailable: {av.reason}")
        mref = None
        aircraft = model_view
        if isinstance(model_view, Mapping):
            aircraft = model_view.get("aircraft")
            mref = model_view.get("moment_ref_struct")
        if not isinstance(aircraft, Aircraft):
            raise SolverInputError("the AVL adapter needs an aeroforge.model.Aircraft "
                                   f"(got {type(aircraft).__name__})")
        conds_in = settings.get("conditions")
        if not conds_in:
            raise SolverInputError("settings['conditions'] must list at least one flight condition")
        conds, op_defl = _conditions(conds_in, aircraft)
        options = _resolved_options(settings.get("options"))
        n5 = None
        if any(af.naca is not None and len(af.naca) == 5 for af in aircraft.airfoils.values()):
            from aeroforge.solvers.aero.xfoil import naca_coordinates

            n5 = naca_coordinates
        contours: dict[bytes, tuple[np.ndarray, np.ndarray]] = {}

        def deck(opts: Mapping[str, Any]) -> AvlGeometry:
            return aircraft_to_avl(aircraft, mref, opts, xfoil_naca5=n5, _camber_cache=contours)

        geom = deck(options)
        wids = list(aircraft.geometry.wings)
        conv_in = settings.get("convergence", True)
        conv: dict[str, Any] | None = None
        study: list[AvlGeometry] = []
        if conv_in is not False:
            conv = {**CONVERGENCE_DEFAULTS, **(dict(conv_in) if isinstance(conv_in, Mapping)
                                               else {})}
            unknown_c = set(conv) - set(CONVERGENCE_DEFAULTS) - {"not_assessed"}
            if unknown_c:
                raise SolverInputError(f"unknown convergence settings {sorted(unknown_c)}")
            blockers = _study_blockers(options)
            if blockers:
                conv["not_assessed"] = ("lattice counts not divisible by 4 ("
                                        + ", ".join(blockers) + ")")
            else:
                adj = _study_nspan(geom, wids)
                stuck = sorted(w for w, v in adj.items() if v is None)
                if stuck:
                    conv["not_assessed"] = (
                        "the study's coarsest lattice (nspan / 4) cannot place every section of "
                        f"{', '.join(map(repr, stuck))} at any nspan within AVL's strip limit")
                else:
                    if adj:  # raise nspan so that nspan / 4 places the sections
                        options = {**options, "nspan_by_surface": {
                            **dict(options.get("nspan_by_surface") or {}), **adj}}
                        geom = deck(options)
                        msg = ("AVL lattice adjusted for the lattice study: nspan of "
                               + ", ".join(f"{w!r} raised to {v}" for w, v in sorted(adj.items()))
                               + " (strips per half), the smallest multiple of 4 whose quarter, "
                               "half and full counts all place every section (AVL stops with "
                               "'Insufficient number of spanwise vortices' otherwise). The "
                               "reported result is on the raised lattice; set nspan_by_surface "
                               "to choose it, or settings['convergence'] = False to run the "
                               "requested lattice without a study")
                        geom.warnings.append(msg)
                        geom.flags.append(ResultFlag(FLAG_LATTICE_ADJUSTED, msg, (),
                                                     status="warning"))
                    study = [deck(_coarsened(options, fc, fs)) for fc, fs in STUDY_LEVELS]
        _check_placeable(geom, wids)
        _check_array_limits(geom)
        for g in study:
            _check_array_limits(g)
        if options["sealed_plain_flaps"] == "lattice_section_force":
            for g in (geom, *study):
                _check_control_core(g)

        # Mach and dynamic pressure per condition
        mach_in = settings.get("mach")
        n = len(conds)
        q = np.full(n, np.nan)
        if mach_in is not None:
            mach = np.broadcast_to(np.asarray(mach_in, dtype=float), (n,)).copy()
        else:
            mach = np.empty(n)
        for i, fc in enumerate(conds):
            at = _atmos(fc.altitude, fc.delta_isa)
            if at is None:
                if mach_in is None:
                    raise SolverInputError("Mach needs the ISA speed of sound (install the "
                                           "'aero' extra) or settings['mach']")
                continue
            a, rho = at
            if mach_in is None:
                mach[i] = fc.velocity / a
            q[i] = 0.5 * rho * fc.velocity**2
        if not np.all(np.isfinite(mach)) or np.any(mach < 0) or np.any(mach >= 0.999):
            raise SolverInputError("AVL accepts 0 <= Mach < 0.999")

        # controls: keys are roles (all surfaces of that kind) or surface ids
        keys: dict[str, list[str]] = {}
        for name, role in geom.control_roles.items():
            keys.setdefault(role, []).append(name)
        for name in geom.control_names:
            cid = geom.control_ids[name]
            if cid in CONTROL_ROLES and cid != geom.control_roles[name]:
                raise SolverInputError(f"control id {cid!r} collides with role {cid!r}")
            if cid not in CONTROL_ROLES:
                keys[cid] = [name]
        requested = {**op_defl, **{k: float(v) for k, v in dict(settings.get("controls", {})).items()}}
        defl: dict[str, float] = {}
        for k, d in requested.items():
            if k not in keys:
                raise SolverInputError(f"control {k!r} is not a declared role or surface id "
                                       f"(known: {sorted(keys)})")
            for name in keys[k]:
                defl[name] = defl.get(name, 0.0) + float(d)
        dvars = tuple(settings.get("derivative_vars", [v for v, _ in DERIV_VARS]))
        unknown = set(dvars) - {v for v, _ in DERIV_VARS}
        if unknown:
            raise SolverInputError(f"unknown derivative variables {sorted(unknown)}")
        return AvlCase(
            geometry=geom, conditions=conds, mach=mach, q_dyn=q, controls=defl,
            control_keys=keys, derivatives=bool(settings.get("derivatives", False)),
            derivative_vars=dvars, strips=bool(settings.get("strips", True)),
            hinge_moments=bool(settings.get("hinge_moments", True)), options=options,
            executable=Path(av.location), version=av.version, warnings=list(geom.warnings),
            executable_sha256=av.executable_sha256, study=study, convergence=conv)

    # ---- run -----------------------------------------------------------------------------------
    @staticmethod
    def command_script(case: AvlCase) -> str:
        """AVL keystroke script: graphics off, load, body-axis rates, one block per condition."""
        g = case.geometry
        cmd = ["plop", "g", "", "load model.avl", "oper", "o", "r"]
        # 3.52 avl.f sets LTRFORCE false. OPER/O/T toggles it in aoper.f.
        if case.options.get("trailing_leg_forces"):
            cmd.append("t")
        cmd += ["", "mrf"]
        # Changing Mach makes AVL rebuild and refactor the influence matrices (avl_doc), so the
        # conditions are visited in Mach order and MN is sent only when the value changes;
        # output files keep the caller's condition index.
        order = sorted(range(len(case.conditions)), key=lambda k: float(case.mach[k]))
        last_mach: float | None = None
        for i in order:
            fc = case.conditions[i]
            V = fc.velocity
            ph = fc.p * g.reference.b / (2 * V)
            qh = fc.q * g.reference.cbar / (2 * V)
            rh = fc.r * g.reference.b / (2 * V)
            cmd += [f"a a {math.degrees(fc.alpha):.12g}", f"b b {math.degrees(fc.beta):.12g}",
                    f"r r {ph:.12g}", f"p p {qh:.12g}", f"y y {rh:.12g}"]
            for k, name in enumerate(g.control_names, start=1):
                d = math.degrees(case.controls.get(name, 0.0))
                cmd.append(f"d{k} d{k} {d:.12g}")
            if last_mach is None or float(case.mach[i]) != last_mach:
                cmd += ["m", f"mn {case.mach[i]:.12g}", ""]
                last_mach = float(case.mach[i])
            cmd += ["x", f"ft c{i:04d}.ft"]
            if case.derivatives:
                cmd += [f"st c{i:04d}.st", f"sb c{i:04d}.sb"]
            if case.strips:
                cmd.append(f"fs c{i:04d}.fs")
            if case.hinge_moments and g.control_names:
                cmd.append(f"hm c{i:04d}.hm")
        cmd += ["", "quit", ""]
        return "\n".join(cmd)

    def run(self, case: AvlCase, ctx: ExecutionContext) -> RawOutput:
        ctx.check_deadline()
        t0 = time.perf_counter()
        wd = Path(ctx.workdir)
        recs, log = self._run_lattice(case, wd, ctx)
        study = []
        for k, g in enumerate(case.study):  # coarse lattices: scalar outputs only
            sub = wd / f"lattice_{k}"
            sub.mkdir(exist_ok=True)
            study.append(self._run_lattice(replace(case, geometry=g, strips=False, study=[]),
                                           sub, ctx)[0])
        return RawOutput(payload={"base": recs, "study": study},
                         wall_time_s=time.perf_counter() - t0, log=log)

    def _run_lattice(self, case: AvlCase, wd: Path, ctx: ExecutionContext
                     ) -> tuple[list[dict[str, Any]], str]:
        ctx.check_deadline()
        case.geometry.write(wd)
        check_airfoil_files(case.geometry, wd)
        script = self.command_script(case)
        (wd / "commands.txt").write_text(script)
        limits = ctx.limits
        if limits.timeout_s is not None:
            remaining = max(limits.timeout_s - ctx.elapsed_s(), 0.1)
            limits = RunLimits(timeout_s=remaining, cpu_seconds=limits.cpu_seconds,
                               address_space_bytes=limits.address_space_bytes,
                               max_rss_bytes=limits.max_rss_bytes)
        # Small coarse meshes often finish well inside the default 50 ms poll.
        res = run_subprocess([case.executable], cwd=wd, limits=limits, cancel=ctx.cancel,
                             stdin_text=script, env={**os.environ, "DISPLAY": ""},
                             poll_interval_s=0.003 if case.geometry.n_vortex < 1500 else 0.01)
        raise_for_subprocess(res, "AVL", limits)
        _check_avl_log(res.stdout)
        recs = []
        for i in range(len(case.conditions)):
            ft = wd / f"c{i:04d}.ft"
            if not ft.is_file():
                raise SolverError(f"AVL produced no total-force file for condition {i}; "
                                  f"log tail: {res.stdout[-1500:]}")
            rec: dict[str, Any] = {"ft": ft.read_text()}
            for ext in ("st", "sb", "fs", "hm"):
                p = wd / f"c{i:04d}.{ext}"
                if p.is_file():
                    rec[ext] = p.read_text()
            recs.append(rec)
        return recs, res.stdout

    # ---- normalize -----------------------------------------------------------------------------
    def normalize(self, raw: RawOutput, case: AvlCase) -> AnalysisOutput:
        g = case.geometry
        ref = g.reference
        n = len(case.conditions)
        vals: dict[str, Any] = {}
        units: dict[str, str] = {}
        per: list[dict[str, Any]] = []
        for i, rec in enumerate(raw.payload["base"]):
            fc = case.conditions[i]
            per.append(_normalize_one(rec, fc, case, ref))
        for k in per[0]:
            vals[k] = np.array([p[k] for p in per])
        cn_cond = vals.pop("_cn_alpha_cond", None)
        for k in vals:
            units[k] = _unit_of(k)
        for k in ("velocity", "altitude", "alpha", "beta", "p", "q", "r"):
            vals[k] = np.array([getattr(fc, k) for fc in case.conditions])
        vals["mach"] = case.mach.copy()
        vals["q_dyn"] = case.q_dyn.copy()
        units.update(velocity="m/s", altitude="m", alpha="rad", beta="rad", p="rad/s",
                     q="rad/s", r="rad/s", mach="1", q_dyn="Pa")
        # dimensional hinge moments
        for k in list(vals):
            if k.startswith("hinge_coeff_"):
                vals["hinge_moment_" + k[len("hinge_coeff_"):]] = (
                    vals[k] * case.q_dyn * ref.S * ref.cbar)
                units["hinge_moment_" + k[len("hinge_coeff_"):]] = "N*m"
        if case.derivatives:
            keep = set(case.derivative_vars)
            for k in [k for k in vals if re.match(r"^(CL|CD|CY|Cl|Cm|Cn)_(alpha|beta|p|q|r)$", k)]:
                if k.split("_", 1)[1] not in keep:
                    del vals[k]
                    units.pop(k, None)
        warnings = list(case.warnings)
        warnings.append("AVL CD is inviscid near-field induced drag only")
        flags, model_form = model_form_flags(case, vals)
        flags += list(g.flags)
        xnp = [k for k in ("x_np_struct", "x_np_avl_struct")
               if k in vals and not np.all(np.isfinite(vals[k]))]
        if xnp:
            flags.append(ResultFlag(
                code=FLAG_NP_UNDEFINED, quantities=tuple(xnp), status="warning",
                message=f"neutral point undefined (set to NaN) where |CN_alpha| ≤ "
                        f"{CN_ALPHA_MIN:g} /rad: no surface of the model lifts with alpha "
                        "(e.g. a fin alone), so x_np = x_ref − Cm_alpha c̄ / CN_alpha is "
                        "round-off"))
        if cn_cond is not None and "x_np_struct" in vals:
            ill = np.isfinite(cn_cond) & (cn_cond > NP_COND_MAX)
            if ill.any():
                i = int(np.nanargmax(np.where(ill, cn_cond, -np.inf)))
                flags.append(ResultFlag(
                    code=FLAG_NP_ILL_CONDITIONED, quantities=("x_np_struct",), status="warning",
                    message=f"neutral point ill-conditioned in {int(ill.sum())} of {n} "
                            f"conditions: CN_alpha = CL_alpha cos α − CL sin α + CD_alpha sin α "
                            f"+ CD cos α loses accuracy to cancellation (condition number up to "
                            f"{cn_cond[i]:.3g} > {NP_COND_MAX:g}; there x_np_struct = "
                            f"{vals['x_np_struct'][i]:.4g} m, AVL's Xnp "
                            f"{vals['x_np_avl_struct'][i]:.4g} m). Typical of nearly vertical "
                            "surfaces at β ≠ 0"))
        study_info = self._lattice_study(raw, case, vals, units, warnings, flags)
        self._check_uncored_overlaps(case, flags, warnings)
        dom = check_domain(self.manifest.valid_domain,
                           {"alpha": vals["alpha"], "beta": vals["beta"], "mach": vals["mach"]})
        assert len(vals["CL"]) == n
        return AnalysisOutput(
            adapter_id=self.manifest.id,
            solver_version=case.version,
            analysis_type="aero_coefficients",
            values=vals,
            units=units,
            wall_time_s=raw.wall_time_s,
            warnings=warnings,
            domain_warnings=dom,
            flags=flags,
            settings={
                "solver_identity": solver_identity(case.executable, case.executable_sha256,
                                                   case.version, TRANSLATION_VERSION,
                                                   g.ordinate_generator),
                "lattice_study": study_info,
                "options": _resolved_options(case.options),
                "controls_rad": {k: v for k, v in case.controls.items()},
                "control_keys": {k: list(v) for k, v in case.control_keys.items()},
                "avl_control_gain": dict(g.control_gain_sign),
                "body_cm_alpha": g.body_cm_alpha,
                "control_gains_deg_per_rad": {
                    k: 180.0 / math.pi for k in case.control_keys},
                "reference": {"S": ref.S, "b": ref.b, "cbar": ref.cbar,
                              "moment_ref_struct": list(ref.moment_ref_struct)},
                "derivative_vars": list(case.derivative_vars),
                "n_vortex": g.n_vortex,
                "section_interpolation": g.section_interp,
                "model_form_uncertainty": [m.to_json_dict() for m in model_form],
            },
        )

    @staticmethod
    def _check_uncored_overlaps(case: AvlCase, flags: list[ResultFlag],
                                warnings: list[str]) -> None:
        """Reject (or, with ``options["allow_uncored_overlap"]``, flag
        ``unverified``) surfaces that overlap inside the un-cored band with lattices that do not
        coincide, at any lattice of the run (reported and study levels).

        Runs after the output bounds, so a run whose output is already non-physical reports
        that (with the numbers) first."""
        seen: dict[tuple[str, str], dict[str, Any]] = {}
        for geo in [case.geometry, *case.study]:
            for u in geo.uncored_overlaps:
                if not u["coincide"]:
                    seen.setdefault((u["a"], u["b"]), u)
        if not seen:
            return
        desc = "; ".join(
            f"surface {a!r} lies over itself {u['distance']:.3g} m apart (one AVL COMPONENT; "
            "its leading-edge trace folds back) and the coincidence of its overlapping "
            "lattice parts is not checked"
            if u.get("self") else
            f"surfaces {a!r} and {b!r} lie over each other {u['distance']:.3g} m apart "
            f"(≤ {UNCORED_REL:g} × chord, or in one AVL COMPONENT) and their vortex lattices do "
            f"not coincide (largest in-plane mismatch {u['mismatch']:.3g} m > {u['tol']:.3g} m)"
            for (a, b), u in seen.items())
        why = ("within one AVL COMPONENT AVL applies no vortex core between them (closer than "
               f"{UNCORED_REL:g} chord as separate COMPONENTs, its core is far larger than the "
               "gap), so its result is meaningful only when the two lattices coincide (e.g. "
               "CY +37.9, +0.284 or −0.245 against −0.100)")
        if not case.options.get("allow_uncored_overlap", False):
            raise SolverInputError(
                f"{desc}. {why}. Merge the surfaces into one, give them identical sections and "
                "lattice options, move them apart (a surface over itself: enter its sections "
                "in order along the span), or set options['allow_uncored_overlap'] = True to "
                "accept a result flagged 'unverified'")
        msg = f"{desc}. {why}; accepted by options['allow_uncored_overlap']"
        warnings.append(msg)
        flags.append(ResultFlag(FLAG_UNCORED_OVERLAP, msg, (), status="unverified"))

    def _lattice_study(self, raw: RawOutput, case: AvlCase, vals: dict[str, Any],
                       units: dict[str, str], warnings: list[str], flags: list[ResultFlag]
                       ) -> dict[str, Any]:
        """Add ``<q>_num_err``, ``<q>_num_order`` and ``lattice_converged``.

        The numerical error estimate from the lattice-refinement study."""
        n = len(case.conditions)
        if case.convergence is None or not raw.payload["study"]:
            why = ("settings['convergence'] = False" if case.convergence is None
                   else case.convergence.get("not_assessed", "no study lattices"))
            msg = (f"AVL lattice convergence not assessed ({why}): no numerical error "
                   "estimate; the lattice study needs nchord, nspan and nspan_by_surface "
                   "divisible by 4, and a coarsest lattice (/ 4) that places every section")
            warnings.append(msg)
            flags.append(ResultFlag(code="avl.lattice_not_assessed", message=msg,
                                    status="numerical_error_unknown"))
            return {"enabled": False}
        ref = case.geometry.reference
        levels = []
        for g, recs in zip(case.study, raw.payload["study"], strict=True):
            levels.append([_normalize_one(r, fc, replace(case, geometry=g), g.reference)
                           for r, fc in zip(recs, case.conditions, strict=True)])
        cfg = case.convergence
        conv_all = np.ones(n, dtype=bool)
        bad: list[tuple[str, float, float, float]] = []
        for k in [k for k in list(vals) if k in levels[0][0] and not k.startswith("strip_")]:
            f4 = np.asarray(vals[k], dtype=float)
            if f4.shape != (n,):
                continue
            f1, f2, fc, fs = (np.array([lv[k] for lv in lev], dtype=float) for lev in levels)
            if k.startswith("x_np"):  # lengths [m]: reference scale c̄
                tol = np.full(n, cfg["xnp_tol_cbar"] * ref.cbar)
                scale = ref.cbar
            else:  # coefficients and derivatives (normalised): reference scale 1
                tol = np.maximum(cfg["rel_tol"] * np.abs(f4), cfg["abs_floor"])
                scale = 1.0
            err, p, ok = lattice_error_2d(f1, f2, f4, fc, fs, tol, scale)
            vals[f"{k}_num_err"], units[f"{k}_num_err"] = err, units.get(k, "1")
            vals[f"{k}_num_order"], units[f"{k}_num_order"] = p, "1"
            conv_all &= ok
            if not np.all(ok):
                j = int(np.argmin(ok))
                bad.append((k, float(err[j]), float(abs(f2[j] - f4[j])), float(p[j])))
        vals["lattice_converged"], units["lattice_converged"] = conv_all, "-"
        lat = [_lattice_label(g) for g in (*case.study[:2], case.geometry)]
        directional = [_lattice_label(g) for g in case.study[2:]]
        if bad:
            listed = "; ".join(f"{k} (error {e:.3g}, last change {d:.3g}, order {p:.2f})"
                               for k, e, d, p in bad[:8])
            more = f" and {len(bad) - 8} more" if len(bad) > 8 else ""
            msg = (f"AVL lattice not converged for {len(bad)} quantities at the reported "
                   f"lattice ({' → '.join(lat)}, and {' and '.join(directional)} with one "
                   f"direction halved; refinement ratio 2): {listed}{more}. See "
                   "<q>_num_err, an error indicator, not a bound (NaN where the observed order "
                   "is below 0.5 or the sequence does not converge, i.e. no indicator can be "
                   "formed). A slowly converging x_np, CL_alpha or Cm_q on a wing "
                   "+ tail usually comes from AVL's inter-component vortex core (2 × strip "
                   "width): refine nspan, or check sensitivity with options['vortex_core'] "
                   "(avl_doc COMPONENT, CORE)")
            warnings.append(msg)
            flags.append(ResultFlag(code="avl.lattice_unconverged", message=msg,
                                    quantities=tuple(b[0] for b in bad), status="unconverged"))
        return {"enabled": True, "lattices": lat, "directional_lattices": directional,
                "ratio": 2.0, **cfg,
                "num_err_kind": NUM_ERR_KIND, "unconverged": [b[0] for b in bad]}


def _lattice_label(g: AvlGeometry) -> str:
    sizes = sorted({(s.nchord, s.nspan) for s in g.surfaces})
    return "/".join(f"{c}x{n}" for c, n in sizes)


def _study_blockers(options: Mapping[str, Any]) -> list[str]:
    """Lattice counts that prevent the study (it halves every count twice, ratio exactly 2)."""
    counts = {"nchord": options["nchord"], "nspan": options["nspan"],
              **{f"nspan_by_surface[{k}]": v
                 for k, v in dict(options.get("nspan_by_surface") or {}).items()}}
    return [f"{k} = {v}" for k, v in counts.items() if int(v) % 4 != 0]


def _coarsened(options: Mapping[str, Any], fc: int, fs: int | None = None) -> dict[str, Any]:
    """Lattice options with ``nchord`` divided by ``fc`` and ``nspan`` and
    ``nspan_by_surface`` by ``fs`` (default ``fc``; callers check :func:`_study_blockers`
    first)."""
    fs = fc if fs is None else fs
    out = dict(options)
    out["nchord"] = int(options["nchord"]) // fc
    out["nspan"] = int(options["nspan"]) // fs
    out["nspan_by_surface"] = {k: int(v) // fs
                               for k, v in dict(options.get("nspan_by_surface") or {}).items()}
    return out


#: Round-off floor of the lattice study, relative to the quantity's
#: reference scale (see :func:`lattice_error`). AVL runs in double precision and writes 16
#: significant digits to its MRF files; quantities that vanish by symmetry come out at
#: 1e-17 … 2e-16. 1e-10 is six
#: orders of magnitude above that round-off and six below the study's absolute tolerance floor
#: (``CONVERGENCE_DEFAULTS["abs_floor"]`` = 1e-4), so it can neither be crossed by round-off nor
#: hide a discretisation change that matters.
ROUND_OFF_REL = 1e-10


def lattice_error(f1: np.ndarray, f2: np.ndarray, f4: np.ndarray, tol: np.ndarray,
                  scale: np.ndarray | float = 1.0
                  ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Discretisation-error **indicator** for ``f4`` from three lattices refined by r = 2.

    ``f1`` is the coarsest lattice, ``f4`` the reported one. Returns ``(error, observed order,
    converged)`` elementwise. The error is an indicator of the size of the discretisation
    error, **not a bound**: AVL's chordwise and spanwise errors can have
    opposite signs and partly cancel between the study lattices, so no estimate from one
    sequence refined in both directions at once bounds the error. Measured on the tapered-swept
    wing (3x6/6x12/12x24 against 24x96): this coupled indicator alone under-estimates
    CDi_trefftz, CY_r and Cl_r by about 5×, and on seven TN 1270 wings CL_alpha by up to 70×.
    The adapter therefore reports :func:`lattice_error_2d`, which adds one halving per
    direction (#39).

    * round-off: if both changes d1 = f1 − f2 and d2 = f2 − f4 are at most
      :data:`ROUND_OFF_REL` × S, with S = max(``scale``, |f1|, |f2|, |f4|), the quantity is
      unchanged to round-off (e.g. it vanishes by symmetry). The order is undefined
      (NaN) and the error is the larger change, tested against the supplied tolerance. ``scale`` is the reference scale
      of the quantity (1 for coefficients and derivatives, which are normalised by q S, S c̄ or
      S b; c̄ for lengths), so a quantity that is zero does not get a zero floor.
    * monotone (d1, d2 of one sign): observed order p = log2(d1/d2). For p < 0.5 the sequence
      is not in the asymptotic range: NaN, never converged. For p ≥ 0.5 the error is
      max(|d2|, |d2|/(2^p − 1)), with p capped at 4. The Richardson value is used only where it
      is the larger (0.5 ≤ p < 1). For p ≥ 1 the indicator is |d2|, i.e. it never assumes a
      better order than 1. The coarse lattices (3 chordwise panels at the default) are
      pre-asymptotic: the tapered wing gives observed orders of 3.8-7.3 where the next
      refinement changes the value by more than d2. Trusting such orders made
      |d2|/(2^p − 1) under-estimate by up to 80×.
    * not monotone (a sign change or a zero difference): order NaN. If the change decays
      (|d2| < |d1|), |d2| is a conservative estimate. For an alternating sequence converging
      geometrically, f_k − f* = C(−ρ)^k with ρ = |d2/d1| < 1, and the error of ``f4`` is
      |d2|·ρ/(1 + ρ) ≤ |d2|/2. If it does not decay, the sequence is not converging: NaN,
      never converged.

    ``converged`` = error ≤ ``tol`` (False for NaN).
    """
    f1, f2, f4, tol = (np.asarray(v, dtype=float) for v in (f1, f2, f4, tol))
    d1, d2 = f1 - f2, f2 - f4
    a1, a2 = np.abs(d1), np.abs(d2)
    mono = d1 * d2 > 0
    big = np.maximum.reduce([np.broadcast_to(np.asarray(scale, dtype=float), f4.shape),
                             np.abs(f1), np.abs(f2), np.abs(f4)])
    noise = np.maximum(a1, a2) <= ROUND_OFF_REL * big
    # Dividing two unresolvable differences cannot establish an order,
    # even if their last bits happen to give the same sign.
    resolved = mono & ~noise
    with np.errstate(divide="ignore", invalid="ignore"):
        p = np.where(resolved, np.log2(np.where(resolved, d1 / d2, 1.0)), np.nan)
        p_eff = np.minimum(p, 4.0)
        rich = np.where(p >= 0.5, np.maximum(a2, a2 / (2.0**p_eff - 1.0)), np.nan)
        alt = np.where(a2 < a1, a2, np.nan)
        err = np.where(noise, np.maximum(a1, a2), np.where(mono, rich, alt))
    ok = np.isfinite(err) & (err <= tol)
    return err, p, ok


def lattice_error_2d(f1: np.ndarray, f2: np.ndarray, f4: np.ndarray, fc: np.ndarray,
                     fs: np.ndarray, tol: np.ndarray, scale: np.ndarray | float = 1.0
                     ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Discretisation-error indicator of ``f4`` from the coupled sequence and one halving per
    direction (#39).

    ``f1``, ``f2``, ``f4``: both lattice counts divided by 4, by 2 and the reported lattice;
    ``fc``: only ``nchord`` halved; ``fs``: only ``nspan`` halved. Returns ``(error, observed
    order, converged)`` elementwise, the order being the coupled one of :func:`lattice_error`.

    The error is max(E_coupled, |fc − f4| + |fs − f4|), NaN wherever :func:`lattice_error` is
    NaN (the coupled sequence is not converging, or not in its asymptotic range).

    Basis: to leading order the lattice error separates into a chordwise and a spanwise part,
    f(h_c, h_s) = f* + a h_c^p + b h_s^q. Halving one direction changes f by
    (2^p − 1) a (h_c/2)^p, so for an order of at least 1 in that direction its share of the
    error of ``f4`` is at most the change |fc − f4| (or |fs − f4|): the same "never better than
    first order" rule as :func:`lattice_error`. The sum of the two magnitudes bounds the total
    whatever the signs, so the two parts can no longer cancel as they do in the coupled step.
    The coupled indicator is kept as a floor, and its NaN for a sequence that is not
    converging.

    Measured at the default 12 × 24 lattice against AVL on 24 × 96 (2× chordwise, 4×
    spanwise; validation/scripts/avl_lattice_estimator.py, record
    validation/reports/avl-lattice-estimator.json), on the tapered-swept verifier wing and the
    seven TN 1270 wings: the smallest ratio indicator / error is 0.66 (Cn_beta), against 0.04
    for the coupled indicator alone, and 2 quantities instead of 22 are below 1×; no quantity
    is reported converged with an error above its tolerance; 85 instead of 78 are reported
    unconverged within it. Tolerance held by tests/verify_avl_xfoil_lattice_2d.py: ratio ≥ 0.5
    on tapered wings. It is still an indicator, not a bound: on the rectangular wing Cl_r is at
    0.47× (AVL's order there is below 1).
    """
    err, p, _ = lattice_error(f1, f2, f4, tol, scale)
    fc, fs, f4 = (np.asarray(v, dtype=float) for v in (fc, fs, f4))
    dir_err = np.abs(fc - f4) + np.abs(fs - f4)
    err = np.where(np.isfinite(err), np.maximum(err, dir_err), np.nan)
    ok = np.isfinite(err) & (err <= np.asarray(tol, dtype=float))
    return err, p, ok


def raise_for_subprocess(res: SubprocessResult, program: str, limits: RunLimits) -> None:
    """Map an abnormal end of a solver subprocess to a structured error naming the cause."""
    if res.cancelled:
        raise SolverCancelledError(f"{program} run cancelled (process group killed)")
    if res.timed_out:
        raise SolverTimeoutError(f"{program} exceeded {limits.timeout_s} s and was killed")
    if res.rss_exceeded:
        raise SolverError(
            f"{program} exceeded the memory limit (resident set size above "
            f"RunLimits.max_rss_bytes = {limits.max_rss_bytes} bytes) and was killed by the "
            "RSS watchdog; reduce the problem size or raise the limit")
    if res.returncode != 0:
        sig = res.killed_by_signal
        hint = ""
        if res.cpu_limit_hit:
            # Windows: the Job Object's per-process CPU-time limit ended it (no signal there)
            hint = (f" (RunLimits.cpu_seconds = {limits.cpu_seconds} s reached: the Job "
                    "Object's per-process CPU-time limit ended the process)")
        elif sig is not None and limits.cpu_seconds is not None:
            hint = (f" (killed by signal {sig}; RunLimits.cpu_seconds = {limits.cpu_seconds} s "
                    "may have been reached)")
        elif sig is not None:
            hint = f" (killed by signal {sig})"
        raise SolverError(f"{program} exited with status {res.returncode}{hint}: "
                          f"{res.stderr[-2000:]}")


class AvlAirfoilFileError(SolverError):
    """An ``AFILE`` named in the deck is missing or unreadable (#208).

    AVL 3.52 does not stop on such a file: it prints "Airfoil file not found" and gives the
    section a flat, zero-camber airfoil (ainput.f), so the run would describe another wing."""


#: AVL's message for an ``AFILE`` it could not read (ainput.f 3.52, after ``READBL`` returns no
#: points: a missing file or one without coordinates).
AVL_AFILE_NOT_FOUND = "Airfoil file not found"


def check_airfoil_files(geom: AvlGeometry, workdir: Path) -> None:
    """Refuse to run AVL unless every ``AFILE`` of the deck is in ``workdir`` with 3 to
    ``AVL_AFILE_MAX_POINTS`` coordinate lines.

    Raises :class:`AvlAirfoilFileError` naming the surface and section. AVL itself would
    substitute a zero-camber airfoil for a missing file without stopping (ainput.f), and stop
    on a file beyond its point limit (airutil.f READBL); both are refused here, with the
    file named, before AVL runs."""
    for srf in geom.surfaces:
        for i, sec in enumerate(srf.sections):
            kind, name = sec.airfoil
            if kind != "afile":
                continue
            p = workdir / name
            why = None
            try:
                rows = [ln.split() for ln in p.read_text().splitlines()[1:] if ln.strip()]
                n = sum(1 for r in rows if len(r) >= 2 and _is_num(r[0]) and _is_num(r[1]))
                if n < 3:
                    why = f"{n} coordinate lines"
                elif n > AVL_AFILE_MAX_POINTS:  # READBL would stop AVL
                    why = f"{n} coordinate lines, AVL reads at most {AVL_AFILE_MAX_POINTS}"
            except OSError as e:
                why = f"{type(e).__name__}: {e}"
            if why is not None:
                raise AvlAirfoilFileError(
                    f"AFILE {name!r} of surface {srf.name!r}, section {i + 1}, is missing or "
                    f"unreadable in {workdir} ({why}); AVL would not read the airfoil it "
                    "describes")


def _check_avl_log(log: str) -> None:
    """Fail loudly on AVL input errors that would otherwise produce stale or empty results."""
    if AVL_AFILE_NOT_FOUND in log:  # backstop of check_airfoil_files
        k = log.index(AVL_AFILE_NOT_FOUND)
        raise AvlAirfoilFileError(
            f"AVL reported {AVL_AFILE_NOT_FOUND!r} and used a zero-camber airfoil for that "
            f"section: …{log[max(k - 200, 0):k + 300]}")
    bad = ("** Open error", "File not processed", "Configuration not defined",
           "* Option not recognized", "command not recognized")
    for b in bad:
        if b in log:
            k = log.index(b)
            raise SolverError(f"AVL reported {b!r}: …{log[max(k - 400, 0):k + 300]}")


_UNITS = {"x_np_struct": "m", "x_np_avl_struct": "m", "strip_y_struct": "m",
          "strip_z_struct": "m", "strip_chord": "m", "strip_area": "m^2", "strip_width": "m", "strip_surface_index": "-"}


def _unit_of(k: str) -> str:
    if k in _UNITS:
        return _UNITS[k]
    if re.match(r"^(CL|CD|CY|Cl|Cm|Cn)_(alpha|beta)$", k) or "_delta_" in k or k == "CN_alpha":
        return "1/rad"
    return "1"


#: Below this |CN_α| [1/rad] the neutral point is undefined: the
#: normal-force slope is round-off, as on a model whose only surface is a fin (measured CN_α
#: ~1e-17; x_np then came out NaN or as 6.83 m of round-off garbage). 1e-6 is the slope of a
#: thin wing of 1.6e-7 S_ref (2π per radian per unit area), far below any real surface.
CN_ALPHA_MIN = 1e-6
#: Structured warning: x_np_struct / x_np_avl_struct are NaN (|CN_α| ≤ :data:`CN_ALPHA_MIN`).
FLAG_NP_UNDEFINED = "avl.neutral_point_undefined"
#: x_np_struct = x_ref − Cm_α c̄ / CN_α with CN_α = CL_α cos α − CL sin α
#: + CD_α sin α + CD cos α. Its condition number κ = Σ|term| / |CN_α| (≥ 1) is the factor by which
#: a relative error of the terms reaches CN_α, hence x_np − x_ref.
#:
#: Threshold, derived from tolerances fixed in advance (not from the measurements below): the
#: lattice study certifies each term to ``CONVERGENCE_DEFAULTS["rel_tol"]`` = 1 %, which is half
#: of the 2 % AVL ↔ AeroSandbox model-form budget on CL_α (:data:`MODEL_FORM_TOL_CLA`). A
#: converged set of terms keeps CN_α inside that budget only while κ · 1 % ≤ 2 %, i.e. κ ≤ 2;
#: above it the error of CN_α, and of the neutral point built on it, is no longer covered by the
#: convergence check, so x_np_struct is flagged. (κ > 2 also means more than half of the summed
#: magnitude cancels.)
#:
#: Measured: wings (conventional, tapered; α −5 … 15°, β 0 or 10°) κ ≤ 1.17; fins
#: canted 60 … 89.9° at β = 0 κ = 1.00; a fin canted 80° at β 2° κ 1.06 (x_np 0.53 m vs AVL
#: 0.52); 80° at β 10° κ 2.22 (1.21 vs 0.85); 89° at β 2° κ 5.6 (2.04 vs 0.79); 89.9° at β 2° κ 275
#: (10.7 vs 0.33). A flapped wing at CL 3.8 … 4.6 (α 20 … 30°, beyond any real CL_max) reaches
#: κ 2.6 … 42 and is flagged too.
NP_COND_MAX = MODEL_FORM_TOL_CLA / CONVERGENCE_DEFAULTS["rel_tol"]
#: Structured warning: x_np_struct is ill-conditioned (:data:`NP_COND_MAX`).
FLAG_NP_ILL_CONDITIONED = "avl.neutral_point_ill_conditioned"

#: Output sanity bound. In linear lifting-surface
#: theory the normal-force slope of a planar surface, per unit of its own planform area, is at
#: most the thin-airfoil value 2π per radian (finite span only lowers it). The effective
#: incidence of a run (α, β, rates, twist, camber, deflections) stays well below 1 rad. So a
#: force coefficient above 2π · ΣS_surf / S_ref cannot be a lifting-surface solution, and a
#: moment coefficient above that × (largest distance of the lattice from the moment reference)
#: / (c̄ or b) cannot either. :data:`COEFF_BOUND_FACTOR` = 10 adds an order of magnitude of
#: margin for interference and large deflections. Measured garbage from coincident sheets is
#: 546 … 1.3e29 against bounds of order 1e2.
COEFF_BOUND_FACTOR = 10.0


def coefficient_bounds(g: AvlGeometry) -> tuple[float, float, float]:
    """(force bound, Cm bound, Cl/Cn bound) for :func:`_check_coefficient_bounds`.

    ΣS_surf is the planform area of every AVL surface measured in its own plane (mean chord ×
    y–z arc length per panel), doubled for YDUPLICATE surfaces.
    """
    area = 0.0
    arm = 0.0
    xr = np.asarray(g.reference.moment_ref_struct, dtype=float)
    for srf in g.surfaces:
        les = np.array([sec.le for sec in srf.sections], dtype=float)
        ch = np.array([sec.chord for sec in srf.sections], dtype=float)
        ds = np.linalg.norm(np.diff(les[:, 1:], axis=0), axis=1)
        area += float(np.sum(0.5 * (ch[:-1] + ch[1:]) * ds)) * (2.0 if srf.duplicate else 1.0)
        for sgn in ((1.0, -1.0) if srf.duplicate else (1.0,)):
            pts = np.vstack([les, les + np.outer(ch, [1.0, 0.0, 0.0])]) * [1.0, sgn, 1.0]
            arm = max(arm, float(np.max(np.linalg.norm(pts - xr, axis=1))))
    f = COEFF_BOUND_FACTOR * 2.0 * math.pi * area / g.reference.S
    return f, f * arm / g.reference.cbar, f * arm / g.reference.b


def _coincident_causes(g: AvlGeometry) -> list[str]:
    return [f.message for f in g.flags if f.code in (FLAG_NEAR_COINCIDENT, FLAG_NEAR_PLANE_MIRROR)]


def _raise_bound(bad: Sequence[tuple[str, float, float]], g: AvlGeometry, what: str,
                 rule: str) -> None:
    listed = ", ".join(f"{k} = {v:.4g} (bound {b:.3g})" for k, v, b in bad)
    # When the translation already found (nearly) coincident sheets, the input is the cause:
    # SolverInputError (a SolverError) naming it. Otherwise a solver failure.
    cause = _coincident_causes(g)
    exc = SolverInputError if cause else SolverError
    raise exc(
        f"AVL returned non-physical {what}: {listed}. {rule}; the vortex-lattice system is "
        "singular or ill-conditioned, typically because two vortex sheets (nearly) coincide"
        + (f". Cause found in the geometry: {' '.join(cause)}" if cause else ""))


def _check_coefficient_bounds(out: Mapping[str, float], g: AvlGeometry) -> None:
    """Raise :class:`SolverError` for non-physical force or moment coefficients."""
    fb, mb, lb = coefficient_bounds(g)
    lim = {"CL": fb, "CD": fb, "CY": fb, "CL_trefftz": fb, "CDi_trefftz": fb, "CY_trefftz": fb,
           "Cm": mb, "Cl": lb, "Cn": lb}
    bad = [(k, out[k], b) for k, b in lim.items() if abs(out[k]) > b]
    if bad:
        _raise_bound(bad, g, "coefficients",
                     f"Linear lifting-surface theory bounds them by {COEFF_BOUND_FACTOR:g} × 2π × "
                     "(total surface area / S_ref) (× moment arm / reference length for moments)")


def derivative_bounds(g: AvlGeometry) -> dict[str, float]:
    """Bound per derivative variable and coefficient family.

    The coefficient bound :func:`coefficient_bounds` is a slope per radian of effective
    incidence times 1 rad, so it bounds the derivatives with respect to angles (α, β, control
    deflections, per rad) as well. A body rate ω changes the local incidence by at most
    ω · arm / V, with arm the largest distance of the lattice from the moment reference; per
    unit of AVL's normalised rates p̂ = pb/2V, r̂ = rb/2V, q̂ = qc̄/2V that is 2 · arm / b or
    2 · arm / c̄ rad. Keys: ``"<F|M|L>_<angle|p|q|r>"`` (F: CL/CD/CY, M: Cm, L: Cl/Cn)."""
    fb, mb, lb = coefficient_bounds(g)
    xr = np.asarray(g.reference.moment_ref_struct, dtype=float)
    arm = 0.0
    for srf in g.surfaces:
        les = np.array([sec.le for sec in srf.sections], dtype=float)
        ch = np.array([sec.chord for sec in srf.sections], dtype=float)
        for sgn in ((1.0, -1.0) if srf.duplicate else (1.0,)):
            pts = np.vstack([les, les + np.outer(ch, [1.0, 0.0, 0.0])]) * [1.0, sgn, 1.0]
            arm = max(arm, float(np.max(np.linalg.norm(pts - xr, axis=1))))
    rate = {"p": 2.0 * arm / g.reference.b, "r": 2.0 * arm / g.reference.b,
            "q": 2.0 * arm / g.reference.cbar}
    out: dict[str, float] = {}
    for fam, b0 in (("F", fb), ("M", mb), ("L", lb)):
        out[f"{fam}_angle"] = b0
        for v, k in rate.items():
            out[f"{fam}_{v}"] = b0 * k
    return out


_FAMILY = {"CL": "F", "CD": "F", "CY": "F", "Cm": "M", "Cl": "L", "Cn": "L"}


def _check_derivative_bounds(out: Mapping[str, float], g: AvlGeometry) -> None:
    """Raise for non-physical stability or control derivatives (:func:`derivative_bounds`)."""
    lim = derivative_bounds(g)
    bad = []
    for k, v in out.items():
        m = re.match(r"^(CL|CD|CY|Cl|Cm|Cn)_(alpha|beta|p|q|r|delta_.+)$", k)
        if not m:
            continue
        var = m.group(2)
        b = lim[f"{_FAMILY[m.group(1)]}_{var if var in ('p', 'q', 'r') else 'angle'}"]
        if abs(v) > b:
            bad.append((k, v, b))
    if bad:
        _raise_bound(bad, g, "derivatives",
                     "The coefficient bound per radian of incidence bounds the angle and control "
                     "derivatives; rate derivatives get × 2 · arm / b (p̂, r̂) or / c̄ (q̂)")


#: Total-force (``FT``) values every condition must provide (aoutmrf.f).
_FT_REQUIRED = ("Alpha", "Beta", "CXtot", "CYtot", "CZtot", "Cltot", "Cmtot", "Cntot",
                "CLtot", "CDtot", "CLff", "CDff", "CYff", "e")


def _normalize_one(rec: Mapping[str, str], fc: FlightCondition, case: AvlCase,
                   ref: Reference) -> dict[str, Any]:
    ft = parse_mrf_values(rec["ft"])
    # A singular solve can yield either enormous coefficients or NaNs depending
    # on the factorization. Give both the same geometry diagnosis. Missing
    # fields alone are evidence of incomplete output, not a bad input.
    missing = [k for k in _FT_REQUIRED if k not in ft or not math.isfinite(ft[k])]
    missing += [k for k, v in ft.items() if k not in missing
                and not np.all(np.isfinite(np.asarray(v, dtype=float)))]
    if missing:
        nan_lines = [ln.strip() for ln in rec["ft"].splitlines()
                     if re.search(r"\bnan\b", ln, re.IGNORECASE)]
        nonfinite = any(k in ft and not math.isfinite(ft[k]) for k in _FT_REQUIRED
                        if k not in ("Alpha", "Beta", "e"))
        cause = _coincident_causes(case.geometry) if nonfinite else []
        message = (
            f"AVL returned no finite value for {', '.join(missing)}"
            + (f" (it printed NaN: {'; '.join(nan_lines[:3])})" if nan_lines else "")
            + ". The vortex-lattice system is singular or ill-conditioned, typically because "
            "two vortex sheets coincide (overlapping surfaces, or a surface on or next to its "
            "YDUPLICATE image). Check the geometry; no result is returned")
        if cause:
            raise SolverInputError(f"AVL returned non-physical coefficients. {message}. "
                                   f"Cause found in the geometry: {' '.join(cause)}")
        raise SolverError(message)
    a, b = fc.alpha, fc.beta
    # sanity: the run used the requested angles (AVL echoes them in degrees)
    if abs(ft["Alpha"] - math.degrees(a)) > 1e-6 or abs(ft["Beta"] - math.degrees(b)) > 1e-6:
        raise SolverError(f"AVL ran alpha={ft['Alpha']}, beta={ft['Beta']} deg; requested "
                          f"{math.degrees(a)}, {math.degrees(b)}")
    Cb = np.array([ft["CXtot"], ft["CYtot"], ft["CZtot"]])
    Mb = np.array([ft["Cltot"], ft["Cmtot"], ft["Cntot"]])
    Cs = body_to_stability(a) @ Cb
    Cw = body_to_wind(a, b) @ Cb
    out: dict[str, Any] = {
        "CL": float(-Cs[2]), "CD": float(-Cs[0]), "CY": float(Cb[1]),
        "Cl": float(Mb[0]), "Cm": float(Mb[1]), "Cn": float(Mb[2]),
        "CD_wind": float(-Cw[0]), "CY_wind": float(Cw[1]),
        "CL_avl": float(ft["CLtot"]), "CD_avl": float(ft["CDtot"]),
        "CL_trefftz": float(ft["CLff"]), "CDi_trefftz": float(ft["CDff"]),
        "CY_trefftz": float(ft["CYff"]), "span_efficiency": float(ft["e"]),
    }
    g = case.geometry
    # The lattice sanity bounds use lifting-surface areas and arms alone.
    # Check raw AVL moments before the external couple can mask or cause a violation.
    _check_coefficient_bounds(out, g)
    if g.body_cm_alpha is not None:
        out["Cm"] += 0.5 * g.body_cm_alpha * math.sin(2 * a)
    role_names = case.control_keys
    if "sb" in rec:
        sb = parse_mrf_values(rec["sb"])
        st = parse_mrf_values(rec["st"]) if "st" in rec else {}
        comps = ("CX", "CY", "CZ", "Cl", "Cm", "Cn")
        need = [f"{c}{v}" for c in comps for v in ("u", "v", "w", "p", "q", "r")]
        lost = [k for k in need if k not in sb]
        if lost:
            raise SolverError(f"AVL body-axis derivative (SB) output lacks {', '.join(lost)}")
        _require_finite("body-axis derivative (SB)", sb)
        d_uvw = {c: np.array([sb[f"{c}u"], sb[f"{c}v"], sb[f"{c}w"]]) for c in comps}
        ca, sa, cb_, sbt = math.cos(a), math.sin(a), math.cos(b), math.sin(b)
        dU_da = np.array([-sa * cb_, 0.0, ca * cb_])
        dU_db = np.array([-ca * sbt, cb_, -sa * sbt])
        body_d: dict[str, dict[str, float]] = {c: {} for c in comps}
        for c in comps:
            body_d[c]["alpha"] = float(d_uvw[c] @ dU_da)
            body_d[c]["beta"] = float(d_uvw[c] @ dU_db)
            body_d[c]["p"] = float(sb[f"{c}p"])
            body_d[c]["q"] = float(sb[f"{c}q"])
            body_d[c]["r"] = float(sb[f"{c}r"])
        for v in ("alpha", "beta", "p", "q", "r"):
            cx, cz = body_d["CX"][v], body_d["CZ"][v]
            cl_v = sa * cx - ca * cz
            cd_v = -ca * cx - sa * cz
            if v == "alpha":  # axis rotation with alpha
                cl_v += ca * Cb[0] + sa * Cb[2]
                cd_v += sa * Cb[0] - ca * Cb[2]
            out[f"CL_{v}"] = float(cl_v)
            out[f"CD_{v}"] = float(cd_v)
            out[f"CY_{v}"] = body_d["CY"][v]
            out[f"Cl_{v}"] = body_d["Cl"][v]
            out[f"Cm_{v}"] = body_d["Cm"][v]
            out[f"Cn_{v}"] = body_d["Cn"][v]
        cn_a = (out["CL_alpha"] * ca - out["CL"] * sa + out["CD_alpha"] * sa + out["CD"] * ca)
        out["CN_alpha"] = float(cn_a)
        # Neutral point: undefined when the normal-force slope is
        # round-off (a model with no surface that lifts with alpha, e.g. a fin alone). Both
        # neutral points are then NaN, and normalize() flags them avl.neutral_point_undefined.
        defined = abs(cn_a) > CN_ALPHA_MIN
        cm_alpha = out["Cm_alpha"]
        if g.body_cm_alpha is not None:
            cm_alpha += g.body_cm_alpha * math.cos(2 * a)
        out["x_np_struct"] = (float(ref.moment_ref_struct[0] - cm_alpha * ref.cbar / cn_a)
                              if defined else math.nan)
        # condition number of the sum CN_alpha (normalize() flags it above NP_COND_MAX)
        terms = (out["CL_alpha"] * ca, out["CL"] * sa, out["CD_alpha"] * sa, out["CD"] * ca)
        out["_cn_alpha_cond"] = (sum(abs(x) for x in terms) / abs(cn_a)) if defined else math.nan
        k = "Xnp" if "Xnp" in st else next((k for k in st if k.endswith("Xnp")), None)
        if defined:
            # AVL's neutral point must be present and finite when CN_alpha is resolved
            # (AVL writes Xnp = -1e30 when its own CL_alpha is exactly 0: aoutput.f)
            xnp = float(st[k]) if k else math.nan  # MRF label is "Neutral point  Xnp"
            if not math.isfinite(xnp) or abs(xnp) >= 1e29:
                raise SolverError(
                    "AVL stability-axis output (ST) has no finite neutral point Xnp "
                    f"({'missing' if k is None else f'{xnp!r}'}) although |CN_alpha| = "
                    f"{abs(cn_a):.3g} /rad > {CN_ALPHA_MIN:g}")
            out["x_np_avl_struct"] = xnp
        else:
            out["x_np_avl_struct"] = math.nan
        # control derivatives: per AVL control (deg) → per rad, then by role / surface id
        if g.control_names:
            per_ctrl = {}
            for c in comps:
                lst = sb.get(f"{c}d*")
                if lst is None or len(lst) != len(g.control_names):
                    raise SolverError(f"AVL SB output lacks {c} control derivatives")
                per_ctrl[c] = np.asarray(lst, dtype=float) * (180.0 / math.pi)
            for key, names in role_names.items():
                idx = [g.control_names.index(nm) for nm in names]
                cx = float(per_ctrl["CX"][idx].sum())
                cz = float(per_ctrl["CZ"][idx].sum())
                out[f"CL_delta_{key}"] = sa * cx - ca * cz
                out[f"CD_delta_{key}"] = -ca * cx - sa * cz
                out[f"CY_delta_{key}"] = float(per_ctrl["CY"][idx].sum())
                out[f"Cl_delta_{key}"] = float(per_ctrl["Cl"][idx].sum())
                out[f"Cm_delta_{key}"] = float(per_ctrl["Cm"][idx].sum())
                out[f"Cn_delta_{key}"] = float(per_ctrl["Cn"][idx].sum())
        _check_derivative_bounds(out, g)
        out["Cm_alpha"] = cm_alpha
    if "hm" in rec:
        hm = parse_mrf_hinge(rec["hm"])
        for name in g.control_names:
            if name not in hm:
                raise SolverError(f"AVL hinge-moment file lacks control {name!r}")
            out[f"hinge_coeff_{name}"] = float(hm[name])
    if "fs" in rec:
        fs = parse_mrf_strips(rec["fs"])
        out["strip_y_struct"] = fs["Yle"] + 0.0  # LE point of the strip centre line
        out["strip_z_struct"] = fs["Zle"] + 0.0
        out["strip_chord"] = fs["Chord"]
        out["strip_area"] = fs["Area"]  # chord × strip width (aoutput.f ASTRP)
        out["strip_width"] = fs["Area"] / fs["Chord"]
        out["strip_cl"] = fs["cl"]
        out["strip_cl_c_over_cref"] = fs["c_cl"] / ref.cbar
        out["strip_cd"] = fs["cd"]
        out["strip_cm_c4"] = fs["cm_c/4"]
        out["strip_surface_index"] = fs["surface_index"]
    return out
