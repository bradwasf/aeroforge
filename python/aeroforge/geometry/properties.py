"""Geometric properties from the mesh, with analytic cross-checks against the model.

* **Wetted area** of a component: sum of its triangle areas (including child control-surface
  patches, tip caps and trailing-edge bases). It is the *gross* area of the component's own
  closed shell — intersections with other components (wing–fuselage junction) are **not**
  removed.
* **Volume**: divergence theorem on the closed, consistently oriented shell
  (``V = (1/6) Σ v₀·(v₁ × v₂)``), reported only for components that pass the watertightness
  check — except degenerate bodies (no segment encloses volume), which are empty,
  flagged, never watertight, and report the exact volume 0.
* **Planform**: span, area, MAC and aspect ratio from ``aeroforge.model.derived`` (exact for
  the linear loft), compared with the same quantities measured on the lofted leading/trailing
  edge lines (``span_mesh`` from the y–z arc length of the LE line; ``chord_surface_area``
  from the ruled surface between the LE and TE lines). The two agree to round-off for
  untwisted wings; twist that varies along the span makes the LE–TE ruled surface
  non-planar, so its area slightly exceeds the planform area (+8e-5 relative on the
  test-fixture tailplane with −2° root twist).
* **Body volume**: the model's analytic ``body_volume`` is reported next to the mesh volume.
* **Numerical error** (D-015 §3a): two-level Richardson extrapolation. The lofted areas and
  volumes converge as ``Q(h) = Q* + C h^p + O(h^{p+1})`` with formal order ``p = 2`` (piecewise
  linear interpolation of a smooth surface; observed orders 2.000 for wing wetted area and
  1.998 for body volume in validation/reports/geometry*.md). With ``Q(h/2)`` from a mesh in
  which every resolution count is doubled (:func:`refined_settings`), eliminating ``C``
  gives the error of the reported value ``Q(h) − Q* ≈ (Q(h) − Q(h/2)) · r^p / (r^p − 1)``,
  ``r = 2`` (factor 4/3). The reported magnitude adds the floating-point summation bound
  ``N ε Σ|terms|`` (``N`` triangles, ``ε`` = 2.2e-16), so it is never 0 for a non-empty
  component. Validity on piecewise-smooth geometry: the area and volume integrands are
  smooth inside every refinement cell except at kinks, and kinks never lie inside a cell —
  wing sections (kinks, the symmetric root) are always loft stations at every resolution,
  each panel is a smooth surface trimmed by its joints' mitre planes (``loft.py``), body
  stations are always rings, and rectangle corners are always ring points (K ≡ 0 mod 8).
  So both levels discretise the same piecewise-smooth surface and the O(h²) expansion
  holds per smooth piece; measured estimate/true-error ratios are 0.99–1.00 on kinked wings
  (80° winglet, 36° kink with 28.6° twist, symmetric V with a kink; validation/reports/
  geometry-verification.md §10).
  **Asymptotic-range check** (verification R3-G2): ``geometry.properties`` also lofts a coarse
  (2h) mesh (:func:`coarsened_settings`) and reports a lifting surface's or rotor blade's
  estimate only if the observed ratio ``(Q(2h) − Q(h)) / (Q(h) − Q(h/2))`` of its area and of
  its volume lies in :data:`OBSERVED_RATIO_BAND` = [3, 5]. Against the verifier's
  independent oracle (32 wing cases × 42 settings, §12), every accepted estimate has ratio
  0.983–1.042 (one oracle-side outlier explained there); without the check, coarse or
  unbalanced settings gave 0.07–0.67.
  Reported as ``unquantified`` (null, with the reason) instead of a number: components without
  triangles or missing from the refined or coarse mesh; a closed component that is not
  watertight; wings with an invalid mitre joint (``mitre_invalid``: no or non-converged
  crossing, or a folded surface), a surface that intersects itself (``self_intersecting``,
  verification R4-G1), a trim over half a panel (``mitre_fold_risk``), a trim through a
  control-surface limit (``mitre_cs_limit``) or a step face kept as the ruled strip
  (``mitre_step_fallback``, R4-G2) on any level; lifting surfaces and
  blades outside the asymptotic range or whose counts cannot be halved; and everything when
  ``numerical_error = "off"``. Shell validity is a precondition of every estimate.
  Cost (round 5; ratios, interleaved minimum of 9 / 5 runs): the whole-wing
  self-intersection check is 69–80 % of ``build_mesh`` for the example aircraft (40/4 to 80/8)
  and 61–70 % of a whole graph evaluation (base, refined and coarse meshes); its verdict is
  memoised by content, so the base mesh is checked once per evaluation. Another level being
  an invalid shell while the base mesh is valid (verification R5-G2): the estimate is
  unquantified and ``geometry.properties`` warns; the base values stay.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from aeroforge.geometry.loft import MeshSettings
from aeroforge.geometry.mesh import Component, Mesh, TopologyReport
from aeroforge.model import (
    Aircraft,
    Geometry,
    aspect_ratio,
    body_volume,
    mean_aerodynamic_chord,
    planform_area,
    span,
)

__all__ = [
    "COARSE_FIELDS",
    "INVALID_SHELL_TAGS",
    "OBSERVED_RATIO_BAND",
    "RESOLUTION_FIELDS",
    "RICHARDSON_ORDER",
    "RICHARDSON_RATIO",
    "TWO_LEVEL_UNCHECKED",
    "ComponentProperties",
    "NumericalError",
    "PlanformCheck",
    "coarsened_settings",
    "component_properties",
    "invalid_shell_reason",
    "planform_checks",
    "refined_settings",
    "richardson_errors",
]

#: Mesh-resolution counts doubled for the refined (h/2) mesh of the Richardson estimate.
RESOLUTION_FIELDS = (
    "airfoil_intervals",
    "spanwise_subdivisions",
    "body_segments",
    "body_subdivisions",
    "blade_subdivisions",
    "disk_segments",
)
RICHARDSON_RATIO = 2.0
"""Refinement ratio r = h / h_fine."""
RICHARDSON_ORDER = 2.0
"""Formal order p of the area / volume discretisation error."""
_EPS = float(np.finfo(float).eps)

#: Counts each component kind's loft depends on, halved for the coarse (2h) level of the
#: asymptotic-range check; kinds not listed are not checked (see :func:`richardson_errors`).
COARSE_FIELDS: dict[str, tuple[str, ...]] = {
    "lifting_surface": ("airfoil_intervals", "spanwise_subdivisions"),
    "rotor_blade": ("airfoil_intervals", "blade_subdivisions"),
}
_COARSE_MIN = {"airfoil_intervals": 4, "spanwise_subdivisions": 1, "blade_subdivisions": 1}
TWO_LEVEL_UNCHECKED = "two_level_unchecked"
"""Method label of a lifting-surface or blade estimate made without the coarse level."""
OBSERVED_RATIO_BAND = (3.0, 5.0)
"""Accepted ``(Q(2h) − Q(h)) / (Q(h) − Q(h/2))``; ``r^p = 4`` in the asymptotic range."""


@dataclass(frozen=True)
class ComponentProperties:
    name: str
    kind: str
    representation: str
    wetted_area: float
    """m² (gross, own shell)."""
    volume: float | None
    """m³, closed watertight components; exactly 0 for components tagged ``degenerate``
    (no cross-section area); None otherwise."""
    analytic_volume: float | None
    """m³, ``aeroforge.model.body_volume`` for single-shape bodies, else None."""
    topology: TopologyReport


@dataclass(frozen=True)
class PlanformCheck:
    wing: str
    span: float
    area: float
    mac: float
    aspect_ratio: float
    span_mesh: float
    chord_surface_area: float


def _geometry(model: Aircraft | Geometry | None) -> Geometry | None:
    return model.geometry if isinstance(model, Aircraft) else model


def component_properties(
    mesh: Mesh, model: Aircraft | Geometry | None = None
) -> list[ComponentProperties]:
    """Wetted area, volume and topology of each top-level component.

    With ``model`` given, bodies also report the analytic ``aeroforge.model.body_volume``.
    """
    geo = _geometry(model)
    out = []
    for c in mesh.top_level():
        mask = mesh.group(c.name)
        topo = mesh.topology(mask)
        if c.closed and topo.watertight:
            vol: float | None = mesh.volume(mask)
        elif c.tags.get("degenerate"):
            vol = 0.0  # exact: no cross-section area (flagged, not watertight)
        else:
            vol = None
        ana = None
        if geo is not None and c.kind == "body" and c.name in geo.bodies:
            try:
                ana = body_volume(geo.bodies[c.name])
            except ValueError:
                ana = None
        out.append(
            ComponentProperties(c.name, c.kind, c.representation, mesh.area(mask), vol, ana, topo)
        )
    return out


def _arc_yz(p: np.ndarray) -> float:
    d = np.diff(p[:, 1:], axis=0)
    return float(math.fsum(np.hypot(d[:, 0], d[:, 1])))


def _ruled_area(le: np.ndarray, te: np.ndarray) -> float:
    """Area of the ruled surface between two polylines (two triangles per quad)."""
    a, b, c, d = le[:-1], le[1:], te[1:], te[:-1]
    t1 = 0.5 * np.linalg.norm(np.cross(b - a, c - a), axis=1)
    t2 = 0.5 * np.linalg.norm(np.cross(c - a, d - a), axis=1)
    return float(math.fsum(t1) + math.fsum(t2))


def planform_checks(mesh: Mesh, model: Aircraft | Geometry) -> list[PlanformCheck]:
    """Model planform quantities next to the same quantities measured on the lofted lines."""
    geo = _geometry(model)
    assert geo is not None
    out = []
    lines = {ln.name: ln for ln in mesh.lines}
    for wid in sorted(geo.wings):
        w = geo.wings[wid]
        sfx = ".starboard" if w.symmetric else ""
        le = lines[f"{wid}{sfx}.leading_edge"].points
        te = lines[f"{wid}{sfx}.trailing_edge"].points
        k = 2.0 if w.symmetric else 1.0
        out.append(
            PlanformCheck(
                wid,
                span(w),
                planform_area(w),
                mean_aerodynamic_chord(w),
                aspect_ratio(w),
                k * _arc_yz(le),
                k * _ruled_area(le, te),
            )
        )
    return out


# ----------------------------------------------------------------------------------------
# numerical error (Richardson extrapolation)
# ----------------------------------------------------------------------------------------
@dataclass(frozen=True)
class NumericalError:
    """Estimated magnitude of the numerical error of one component's reported properties."""

    name: str
    wetted_area: float | None
    """m²; |Richardson estimate| + summation round-off bound. None if unquantified."""
    volume: float | None
    """m³; same, for the volume. None when no volume is reported or it is unquantified."""
    wetted_area_richardson: float | None
    """m²; Richardson-extrapolated wetted area ``Q(h) − (Q(h) − Q(h/2))·r^p/(r^p − 1)``."""
    volume_richardson: float | None
    """m³; Richardson-extrapolated volume."""
    method: str
    """``"richardson"``; :data:`TWO_LEVEL_UNCHECKED` (a lifting surface or blade estimated
    without the coarse level, so its asymptotic range was not checked); or
    ``"unquantified: <reason>"``."""


def refined_settings(settings: MeshSettings) -> MeshSettings:
    """``settings`` with every resolution count in :data:`RESOLUTION_FIELDS` doubled (h/2).

    Built without validation so the refined mesh may exceed the user-facing upper limits;
    cosine chordwise stations of ``2n`` intervals contain those of ``n``.
    """
    d = settings.model_dump()
    for k in RESOLUTION_FIELDS:
        d[k] = 2 * d[k]
    return MeshSettings.model_construct(**d)


def coarsened_settings(settings: MeshSettings) -> tuple[MeshSettings, frozenset[str]]:
    """The coarse (2h) level of the asymptotic-range check, and the counts it could not halve.

    Every count in :data:`COARSE_FIELDS` that is even and whose half is still an allowed value
    is halved; the others are left as they are and returned, and components whose loft
    depends on one of them get no estimate (:func:`richardson_errors`). Cosine stations of
    ``n`` intervals contain those of ``n/2``, so the three levels are nested.
    """
    d = settings.model_dump()
    kept = set()
    for k in sorted({f for fs in COARSE_FIELDS.values() for f in fs}):
        if d[k] % 2 == 0 and d[k] // 2 >= _COARSE_MIN[k]:
            d[k] //= 2
        else:
            kept.add(k)
    return MeshSettings.model_construct(**d), frozenset(kept)


def _abs_volume_terms(mesh: Mesh, mask: np.ndarray) -> float:
    v = mesh.vertices[mesh.triangles[mask]]
    if not len(v):
        return 0.0
    v = v - v.reshape(-1, 3).mean(axis=0)
    return float(np.sum(np.abs(np.einsum("ij,ij->i", v[:, 0], np.cross(v[:, 1], v[:, 2]))))) / 6


#: Component tags that mark a shell as invalid: built open, no volume, no numerical error,
#: excluded from the total wetted area.
INVALID_SHELL_TAGS = ("mitre_invalid", "self_intersecting")


def invalid_shell_reason(comp: Component) -> str | None:
    """Why ``comp``'s shell is invalid (an untrimmed joint or a self-intersection), or None."""
    tags = comp.tags
    if tags.get("mitre_invalid"):
        return (
            f"invalid mitre at section(s) {list(tags['mitre_invalid'])} (no crossing within one "
            "panel length, non-converged crossing or folded surface; see the mesh warnings)"
        )
    if tags.get("self_intersecting"):
        if tags.get("mirror_plane_overlap"):
            return (
                "the surface intersects itself (the two halves overlap across the mirror plane "
                f"y = 0, by up to {tags['mirror_plane_overlap']:.3g} m; see the mesh warnings)"
            )
        return (
            f"the surface intersects itself ({tags['self_intersecting']} crossing triangle "
            "pairs between non-adjacent faces; see the mesh warnings)"
        )
    return None


def _invalid_reason(comp: Component, topo: TopologyReport, n: int) -> str | None:
    """Why no numerical error may be reported for ``comp`` (None: the shell is valid).

    Precondition of every estimate (verification R3-G1): the component has triangles; a
    component meant to be closed is watertight; and no wing joint is invalid (non-converged
    crossing, fold), close to folding (trim over half a panel) or cut through a
    control-surface limit. Open components by construction (rotor disks, partly flat bodies,
    whose area estimate was verified in §11) keep their area estimate.
    """
    tags = comp.tags
    if n == 0:
        return "no triangles"
    shell = invalid_shell_reason(comp)
    if shell is not None:
        return shell
    if tags.get("mitre_fold_risk"):
        # a joint trims more than half of a panel: checked not to fold, but the asymptotic
        # O(h²) behaviour that the estimate relies on is not established for that case
        return (
            "mitre trim exceeds half a panel at section(s) "
            f"{list(tags['mitre_fold_risk'])} (surface may fold)"
        )
    if tags.get("mitre_cs_limit"):
        return (
            f"mitre trim reaches a control-surface limit on panel(s) {list(tags['mitre_cs_limit'])}"
        )
    if tags.get("mitre_step_fallback"):
        # the exposed step face could not be computed; the ruled strip kept there counts part
        # of the joint plane twice, an error the estimate cannot see (verification R4-G2)
        return (
            f"step face at section(s) {list(tags['mitre_step_fallback'])} meshed as the ruled "
            "strip (wetted area overestimated; see the mesh warnings)"
        )
    if comp.closed and not topo.watertight:
        return "the shell is not watertight"
    return None


def _coarse_reason(
    p: ComponentProperties,
    f: ComponentProperties | None,
    needs: tuple[str, ...],
    unhalved: frozenset[str],
    coarse_props: dict[str, ComponentProperties],
    coarse_comps: dict[str, Component],
    mesh: Mesh,
    mask: np.ndarray,
) -> str | None:
    assert f is not None
    missing = sorted(set(needs) & unhalved)
    if missing:
        return (
            f"asymptotic range not checked: {', '.join(missing)} cannot be halved "
            "(odd or at its minimum); use even counts at least twice the minimum"
        )
    c = coarse_props.get(p.name)
    if c is None:
        return "component missing from the coarse mesh"
    cr = _invalid_reason(coarse_comps[p.name], c.topology, 1)
    if cr is not None:
        return f"coarse mesh: {cr}"
    n = int(np.sum(mask))
    reason = _ratio_reason(
        "wetted area", c.wetted_area, p.wetted_area, f.wetted_area, 4 * n * _EPS * p.wetted_area
    )
    if reason is None and None not in (p.volume, f.volume, c.volume):
        assert p.volume is not None and f.volume is not None and c.volume is not None
        floor = 4 * n * _EPS * _abs_volume_terms(mesh, mask)
        reason = _ratio_reason("volume", c.volume, p.volume, f.volume, floor)
    return reason


def _ratio_reason(what: str, c: float, h: float, f: float, floor: float) -> str | None:
    """None if ``Q(2h), Q(h), Q(h/2)`` are in the asymptotic range, else why not."""
    d1, d2 = c - h, h - f
    if abs(d1) <= floor and abs(d2) <= floor:
        return None  # converged to round-off at all three levels
    lo, hi = OBSERVED_RATIO_BAND
    if d2 != 0.0 and lo <= d1 / d2 <= hi:
        return None
    ratio = f"{d1 / d2:.3g}" if d2 != 0.0 else "undefined"
    return (
        f"not in the asymptotic range ({what}: observed refinement ratio {ratio}, "
        f"accepted {lo:g}–{hi:g}; refine the mesh)"
    )


def richardson_errors(
    mesh: Mesh,
    props: list[ComponentProperties],
    fine: Mesh,
    coarse: Mesh | None = None,
    unhalved: frozenset[str] = frozenset(),
) -> list[NumericalError]:
    """Richardson error estimate of ``props`` (from ``mesh``) using ``fine``.

    ``fine`` must be the same geometry lofted with :func:`refined_settings`. Components with
    no triangles, absent / not valid in ``fine``, or whose shell is not valid
    (``_invalid_reason``) are reported ``unquantified``.

    With ``coarse`` (the geometry lofted with the settings of :func:`coarsened_settings`,
    whose second return value is ``unhalved``), lifting surfaces and rotor blades are also
    required to be in the asymptotic range: the observed ratio
    ``(Q(2h) − Q(h)) / (Q(h) − Q(h/2))`` of the wetted area and of the volume must lie in
    :data:`OBSERVED_RATIO_BAND` (4 in theory). Outside it, or when a count they depend on could
    not be halved, they are ``unquantified``. ``geometry.properties`` always passes
    ``coarse``; without it, lifting surfaces and blades get the same two-level numbers labelled
    :data:`TWO_LEVEL_UNCHECKED`, never ``"richardson"`` (verification R4-G4).
    """
    factor = RICHARDSON_RATIO**RICHARDSON_ORDER / (RICHARDSON_RATIO**RICHARDSON_ORDER - 1.0)
    fine_props = {p.name: p for p in component_properties(fine)}
    fine_comps = {c.name: c for c in fine.components}
    coarse_props = {p.name: p for p in component_properties(coarse)} if coarse else {}
    coarse_comps = {c.name: c for c in coarse.components} if coarse else {}
    out = []
    for p in props:
        mask = mesh.group(p.name)
        n = int(np.sum(mask))
        f = fine_props.get(p.name)
        comp = next(c for c in mesh.components if c.name == p.name)
        reason = _invalid_reason(comp, p.topology, n)
        if reason is None and f is None:
            reason = "component missing from the refined mesh"
        if reason is None and f is not None:
            fr = _invalid_reason(fine_comps[p.name], f.topology, 1)
            if fr is not None:
                reason = f"refined mesh: {fr}"
        needs = COARSE_FIELDS.get(comp.kind) if comp.representation == "loft" else None
        if reason is None and coarse is not None and needs:
            reason = _coarse_reason(p, f, needs, unhalved, coarse_props, coarse_comps, mesh, mask)
        if reason is not None:
            out.append(NumericalError(p.name, None, None, None, None, f"unquantified: {reason}"))
            continue
        assert f is not None
        d_area = (p.wetted_area - f.wetted_area) * factor
        area_err = abs(d_area) + n * _EPS * p.wetted_area
        vol_err = vol_rich = None
        if p.volume is not None and f.volume is not None:
            d_vol = (p.volume - f.volume) * factor
            vol_err = abs(d_vol) + n * _EPS * _abs_volume_terms(mesh, mask)
            vol_rich = p.volume - d_vol
        # without the coarse level the asymptotic range of a lifting surface or blade is not
        # checked: same numbers, but labelled so a caller cannot mistake them (R4-G4)
        label = TWO_LEVEL_UNCHECKED if (needs and coarse is None) else "richardson"
        out.append(
            NumericalError(p.name, area_err, vol_err, p.wetted_area - d_area, vol_rich, label)
        )
    return out
