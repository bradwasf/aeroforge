"""Thin-walled single-cell section: bending, shear flow, shear centre and torsion (Bredt–Batho).

The section is a closed polygon of straight walls (the wall *midlines*), each with a constant
thickness, plus optional concentrated areas ("booms", e.g. spar caps) at the polygon nodes.
Coordinates are in the section plane: ``x`` chordwise (aft positive, structural x) and ``z``
up (structural z). The beam axis is ``+y`` (structural y, outboard on the right wing).

Every integral is evaluated in closed form for straight constant-thickness walls, so the
results are exact for the idealised geometry (to round-off). Equations and their sources are
in ``docs/modules/structures.md`` §2; the short form:

* Direct stress (engineering beam theory, plane sections, general non-principal axes):
  ``σ = a x̃ + b z̃`` about the centroid, with the resultants ``∫σ z̃ dA = −M`` and
  ``∫σ x̃ dA = −M_c`` (``M``: bending moment, positive when it compresses the upper fibres;
  ``M_c``: chordwise bending moment, positive when it compresses the aft fibres)
  [LAGACE-U14 pp. 19–21; ASM-B4 Table B4.1.1.1].
* Shear flow from a vertical shear ``S`` (wall equilibrium ``dq/ds = −t ∂σ/∂y``, joint
  equilibrium ``q_out − q_in = −B ∂σ/∂y`` with ``dM/dy = −S``) plus a constant closing flow
  ``q₀`` from torque equivalence [LAGACE-U15 pp. 14–23].
* Twist rate ``θ' = (1/(2 A G)) ∮ q/t ds`` and Bredt–Batho ``J = 4A²/∮ ds/t``,
  ``q = T/(2A)`` for pure torsion [LAGACE-U15 pp. 21, 30; ASM-B8.3 pp. 2–10].
* Shear centre: the ``x`` at which ``S`` produces no twist (``∮ q/t ds = 0``)
  [LAGACE-U15 pp. 18–22].
* Shear flexibility ``dw_s/dy = S f_s / G`` with ``f_s = ∮ q₁²/t ds`` (``q₁``: shear flow of a
  unit shear through the shear centre; Castigliano) [LAGACE-U15 p. 29].

Sign conventions: ``S`` is the net upward (+z) force on the outboard part of the beam, ``T``
the moment about ``+y`` (right-hand rule; on the right wing a positive ``T`` is nose-up), and
the shear flow ``q`` is positive in the direction of increasing node index.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import cached_property

import numpy as np

__all__ = ["CellSection", "ShearFlow"]


@dataclass(frozen=True)
class ShearFlow:
    """Shear-flow distribution of one load state.

    ``q_start[i]``, ``q_end[i]`` are the flows at the two ends of wall ``i`` (N/m); the flow
    is quadratic along a wall, ``q(s) = q_start + c1 s + c2 s²``, with ``c1 = coeff1[i]``,
    ``c2 = coeff2[i]`` and ``s`` the arc length from the wall's start node.
    """

    q_start: np.ndarray
    q_end: np.ndarray
    coeff1: np.ndarray
    coeff2: np.ndarray
    lengths: np.ndarray

    def max_abs(self) -> np.ndarray:
        """Largest |q| along each wall (ends and the interior extremum of the quadratic)."""
        out = np.maximum(np.abs(self.q_start), np.abs(self.q_end))
        with np.errstate(divide="ignore", invalid="ignore"):
            s_star = np.where(self.coeff2 != 0.0, -self.coeff1 / (2.0 * self.coeff2), -1.0)
        inside = (s_star > 0.0) & (s_star < self.lengths)
        q_star = self.q_start + self.coeff1 * s_star + self.coeff2 * s_star**2
        return np.where(inside, np.maximum(out, np.abs(q_star)), out)

    def integral(self) -> np.ndarray:
        """``∫ q ds`` over each wall (N)."""
        L = self.lengths
        return self.q_start * L + self.coeff1 * L**2 / 2.0 + self.coeff2 * L**3 / 3.0

    def integral_sq(self) -> np.ndarray:
        """``∫ q² ds`` over each wall (N²/m)."""
        a, b, c, L = self.q_start, self.coeff1, self.coeff2, self.lengths
        return (
            a * a * L
            + a * b * L**2
            + (b * b + 2.0 * a * c) * L**3 / 3.0
            + b * c * L**4 / 2.0
            + c * c * L**5 / 5.0
        )


@dataclass(frozen=True)
class CellSection:
    """Closed single-cell thin-walled section.

    Parameters
    ----------
    nodes : (n, 2) array
        Midline polygon vertices ``(x, z)`` in m, n ≥ 3, in either orientation, simple
        (non-self-intersecting) and with no zero-length wall.
    thickness : (n,) array
        Thickness of wall ``i`` (from node ``i`` to node ``i+1``, cyclic), m, > 0.
    booms : (n,) array, optional
        Concentrated direct-stress areas at the nodes, m², ≥ 0 (default 0).
    walls_carry_direct_stress : bool
        True (default): the walls carry direct stress as well as shear (thin-walled beam).
        False: only the booms carry direct stress and the walls only shear (the idealised
        semi-monocoque model of [LAGACE-U15] pp. 3–6).
    """

    nodes: np.ndarray
    thickness: np.ndarray
    booms: np.ndarray | None = None
    walls_carry_direct_stress: bool = True

    def __post_init__(self) -> None:
        p = np.asarray(self.nodes, dtype=float)
        t = np.asarray(self.thickness, dtype=float)
        b = np.zeros(len(p)) if self.booms is None else np.asarray(self.booms, dtype=float)
        if p.ndim != 2 or p.shape[1] != 2 or len(p) < 3:
            raise ValueError("nodes must be an (n, 2) array with n >= 3")
        if t.shape != (len(p),) or b.shape != (len(p),):
            raise ValueError("thickness and booms need one value per node/wall")
        if not (np.all(np.isfinite(p)) and np.all(np.isfinite(t)) and np.all(np.isfinite(b))):
            raise ValueError("section data must be finite")
        if np.any(t <= 0.0):
            raise ValueError("wall thicknesses must be > 0 (a closed cell needs every wall)")
        if np.any(b < 0.0):
            raise ValueError("boom areas must be >= 0")
        d = np.roll(p, -1, axis=0) - p
        if np.any(np.hypot(d[:, 0], d[:, 1]) <= 0.0):
            raise ValueError("zero-length wall")
        object.__setattr__(self, "nodes", p)
        object.__setattr__(self, "thickness", t)
        object.__setattr__(self, "booms", b)
        if abs(self.signed_enclosed_area) <= 0.0:
            raise ValueError("degenerate cell (zero enclosed area)")
        if _self_intersects(p):
            raise ValueError(
                "self-intersecting midline: the walls must form a simple polygon (no two walls "
                "may cross or touch except adjacent walls at their shared node)"
            )

    # --- geometry -------------------------------------------------------------------------
    # Every integral is evaluated in coordinates relative to a local pole P₀ inside the cell's
    # bounding box (``_pole``) and only absolute positions (centroid, shear centre, moments
    # about the origin) are translated back. In global coordinates the area, the centroid,
    # the torque equivalence and the shear centre of a section far from the origin are small
    # differences of large terms, which loses precision quadratically with the distance.
    @cached_property
    def _pole(self) -> tuple[float, float]:
        """Local reference point ``P₀ = (x₀, z₀)``: the mean of the nodes."""
        return float(np.mean(self.nodes[:, 0])), float(np.mean(self.nodes[:, 1]))

    @cached_property
    def _local_nodes(self) -> np.ndarray:
        """Nodes relative to the pole, ``P_i − P₀``."""
        return self.nodes - np.array(self._pole)

    @cached_property
    def _ends(self) -> tuple[np.ndarray, np.ndarray]:
        """Start and end of each wall, relative to the pole."""
        p = self._local_nodes
        return p, np.roll(p, -1, axis=0)

    @cached_property
    def lengths(self) -> np.ndarray:
        a, b = self._ends
        return np.hypot(b[:, 0] - a[:, 0], b[:, 1] - a[:, 1])

    @cached_property
    def signed_enclosed_area(self) -> float:
        """Shoelace area of the midline polygon, m²; positive when the nodes run
        counter-clockwise in the (x, z) plane (x to the right, z up)."""
        a, b = self._ends
        return float(0.5 * np.sum(a[:, 0] * b[:, 1] - b[:, 0] * a[:, 1]))

    @property
    def enclosed_area(self) -> float:
        """Area enclosed by the wall midline (Bredt–Batho ``A``), m²."""
        return abs(self.signed_enclosed_area)

    @cached_property
    def wall_area(self) -> np.ndarray:
        return self.thickness * self.lengths

    @property
    def material_area(self) -> float:
        """Total material area (walls + booms), m² (mass per span / density)."""
        return float(np.sum(self.wall_area) + np.sum(self.booms))

    @cached_property
    def _direct_wall_area(self) -> np.ndarray:
        return self.wall_area if self.walls_carry_direct_stress else np.zeros(len(self.nodes))

    @property
    def direct_area(self) -> float:
        """Area carrying direct stress, m²."""
        return float(np.sum(self._direct_wall_area) + np.sum(self.booms))

    @cached_property
    def _centroid_local(self) -> tuple[float, float]:
        """Centroid of the direct-stress area relative to the pole, m."""
        a, b = self._ends
        w = self._direct_wall_area
        A = self.direct_area
        if A <= 0.0:
            raise ValueError("section has no direct-stress area")
        mid = 0.5 * (a + b)
        p = self._local_nodes
        cx = (np.sum(w * mid[:, 0]) + np.sum(self.booms * p[:, 0])) / A
        cz = (np.sum(w * mid[:, 1]) + np.sum(self.booms * p[:, 1])) / A
        return float(cx), float(cz)

    @cached_property
    def centroid(self) -> tuple[float, float]:
        """Centroid of the direct-stress area, (x, z) in m."""
        (x0, z0), (cx, cz) = self._pole, self._centroid_local
        return x0 + cx, z0 + cz

    @cached_property
    def _centroidal_nodes(self) -> np.ndarray:
        """Node offsets from the centroid ``(x̃, z̃)``, formed from pole-relative values."""
        return self._local_nodes - np.array(self._centroid_local)

    @cached_property
    def second_moments(self) -> tuple[float, float, float]:
        """``(Izz, Ixx, Ixz)`` about the centroid, m⁴: ``Izz = ∫ z̃² dA`` (vertical
        bending), ``Ixx = ∫ x̃² dA`` (chordwise bending), ``Ixz = ∫ x̃ z̃ dA``.

        Straight wall of area ``w`` from ``(x₁, z₁)`` to ``(x₂, z₂)`` (centroidal):
        ``∫ z² = w (z₁² + z₁z₂ + z₂²)/3``, ``∫ x z = w (2x₁z₁ + x₁z₂ + x₂z₁ + 2x₂z₂)/6``.
        """
        c = self._centroidal_nodes
        x1, z1 = c[:, 0], c[:, 1]
        x2, z2 = np.roll(x1, -1), np.roll(z1, -1)
        w = self._direct_wall_area
        izz = np.sum(w * (z1 * z1 + z1 * z2 + z2 * z2) / 3.0)
        ixx = np.sum(w * (x1 * x1 + x1 * x2 + x2 * x2) / 3.0)
        ixz = np.sum(w * (2 * x1 * z1 + x1 * z2 + x2 * z1 + 2 * x2 * z2) / 6.0)
        xn, zn = x1, z1
        izz += np.sum(self.booms * zn * zn)
        ixx += np.sum(self.booms * xn * xn)
        ixz += np.sum(self.booms * xn * zn)
        return float(izz), float(ixx), float(ixz)

    # --- direct stress --------------------------------------------------------------------
    @cached_property
    def _unit_bending(self) -> tuple[float, float]:
        """``(a₁, b₁)`` with ``σ = M (a₁ x̃ + b₁ z̃)`` for a unit vertical bending moment ``M``
        (no chordwise moment): solves ``a Ixz + b Izz = −M``, ``a Ixx + b Ixz = 0``."""
        izz, ixx, ixz = self.second_moments
        det = izz * ixx - ixz * ixz
        if det <= 0.0:
            raise ValueError("singular section (collinear direct-stress area)")
        return ixz / det, -ixx / det

    def stress_coefficients(self, moment: float) -> tuple[float, float]:
        """``(a, b)`` of ``σ = a x̃ + b z̃`` (Pa/m) under vertical bending moment ``moment``."""
        a1, b1 = self._unit_bending
        return a1 * moment, b1 * moment

    def node_stress(self, moment: float) -> np.ndarray:
        """Direct stress at each node (Pa). Walls are straight and ``σ`` is linear in
        ``(x, z)``, so the extremes over the section occur at nodes."""
        a, b = self.stress_coefficients(moment)
        c = self._centroidal_nodes
        return a * c[:, 0] + b * c[:, 1]

    def curvatures(self, moment: float, youngs_modulus: float) -> tuple[float, float]:
        """``(w'', u'')``: vertical and chordwise curvature of the beam axis, 1/m, from
        ``ε = −w'' z̃ − u'' x̃`` (plane sections). For a section symmetric about a horizontal
        axis ``w'' = M/(E Izz)``, ``u'' = 0``."""
        a1, b1 = self._unit_bending
        return -moment * b1 / youngs_modulus, -moment * a1 / youngs_modulus

    @property
    def effective_izz(self) -> float:
        """``M/(E w'')``: the vertical bending inertia including the ``Ixz`` coupling,
        ``(Izz Ixx − Ixz²)/Ixx``, m⁴."""
        return -1.0 / self._unit_bending[1]

    # --- shear flow -----------------------------------------------------------------------
    @cached_property
    def _open_unit(self) -> ShearFlow:
        """Open-section flow ``q_b`` for a unit shear ``S = 1`` with the cell cut at the start
        of wall 0 (``q_b = 0`` there): ``dq/ds = S t (a₁ x̃ + b₁ z̃)`` along a wall, jump
        ``B S (a₁ x̃ + b₁ z̃)`` at a boom (from ``∂σ/∂y = −S (a₁ x̃ + b₁ z̃)``)."""
        a1, b1 = self._unit_bending
        c = self._centroidal_nodes
        n = len(self.nodes)
        L = self.lengths
        fn = a1 * c[:, 0] + b1 * c[:, 1]  # a₁x̃ + b₁z̃ at each node
        f1 = fn  # ... at the wall start
        f2 = np.roll(fn, -1)  # ... at the wall end
        tw = self.thickness if self.walls_carry_direct_stress else np.zeros(n)
        c1 = tw * f1
        c2 = tw * (f2 - f1) / (2.0 * L)
        q_start = np.zeros(n)
        q_end = np.zeros(n)
        q = 0.0
        for i in range(n):
            q_start[i] = q
            q = q + c1[i] * L[i] + c2[i] * L[i] ** 2
            q_end[i] = q
            q = q + self.booms[(i + 1) % n] * fn[(i + 1) % n]
        # closing the loop must return to zero: ∫(a₁x̃ + b₁z̃) dA = 0 about the centroid
        scale = float(np.sum(np.abs(c1) * L) + np.sum(self.booms * np.abs(fn))) or 1.0
        if abs(q) > 1e-9 * scale:
            raise AssertionError(f"open-section shear flow does not close (residual {q:g})")
        return ShearFlow(q_start, q_end, c1, c2, L)

    @cached_property
    def _moment_arms(self) -> np.ndarray:
        """``c_i = ((P_i − P₀) × e_i)_y`` about the local pole ``P₀`` (:attr:`_pole`): the
        moment about ``+y`` of a unit flow along wall ``i`` per unit length (constant on a
        straight wall). ``(r × F)_y = r_z F_x − r_x F_z``."""
        a, b = self._ends
        e = (b - a) / self.lengths[:, None]
        return a[:, 1] * e[:, 0] - a[:, 0] * e[:, 1]

    @cached_property
    def _sum_c_l(self) -> float:
        return float(np.sum(self._moment_arms * self.lengths))  # = −2 × signed area

    def _with_constant(self, base: ShearFlow, q0: float, scale: float = 1.0) -> ShearFlow:
        return ShearFlow(
            scale * base.q_start + q0,
            scale * base.q_end + q0,
            scale * base.coeff1,
            scale * base.coeff2,
            base.lengths,
        )

    def shear_flow(self, shear: float, x_shear: float, torque: float) -> ShearFlow:
        """Shear flow for a vertical shear ``shear`` (N, +z) acting at chordwise position
        ``x_shear`` plus a torque ``torque`` (N m, about +y).

        ``q = S q_b + q₀`` with ``q₀`` from torque equivalence, written about the local pole
        ``P₀ = (x₀, z₀)`` (the same statement as about the origin, since the flow's force
        resultant is ``(0, S)``): ``Σ c_i ∫ q ds = −(x_shear − x₀) S + T``.
        """
        base = self._open_unit
        rhs = -(x_shear - self._pole[0]) * shear + torque
        q0 = (rhs - shear * float(np.sum(self._moment_arms * base.integral()))) / self._sum_c_l
        return self._with_constant(base, q0, shear)

    def twist_rate(self, flow: ShearFlow, shear_modulus: float) -> float:
        """``θ' = −(1/(2 A_s G)) ∮ q/t ds`` (rad/m, about +y), ``A_s`` the signed area.

        The sign makes a positive torque produce a positive twist for either node
        orientation (with ``q`` positive along increasing node index)."""
        line = float(np.sum(flow.integral() / self.thickness))
        return -line / (2.0 * self.signed_enclosed_area * shear_modulus)

    @cached_property
    def shear_centre_x(self) -> float:
        """Chordwise position (m) at which a vertical shear produces no twist."""
        base = self._open_unit
        inv_t = float(np.sum(self.lengths / self.thickness))
        q0 = -float(np.sum(base.integral() / self.thickness)) / inv_t  # ∮ q/t ds = 0
        moment = float(np.sum(self._moment_arms * base.integral())) + q0 * self._sum_c_l
        return self._pole[0] - moment  # about P₀: Σ c ∫q ds = −(x_sc − x₀) · (S = 1)

    @property
    def torsion_constant(self) -> float:
        """Bredt–Batho torsion constant ``J = 4A²/∮ ds/t``, m⁴."""
        return 4.0 * self.enclosed_area**2 / float(np.sum(self.lengths / self.thickness))

    @cached_property
    def shear_flexibility(self) -> float:
        """``f_s = ∮ q₁²/t ds`` (1/m) for a unit vertical shear through the shear centre;
        the shear deflection rate is ``dw_s/dy = S f_s / G``."""
        flow = self.shear_flow(1.0, self.shear_centre_x, 0.0)
        return float(np.sum(flow.integral_sq() / self.thickness))

    def resultants(self, flow: ShearFlow) -> tuple[float, float, float]:
        """``(F_x, F_z, T_y)`` of a shear flow (N, N, N m about the origin): the check that a
        flow is equipollent to the applied shear and torque."""
        a, b = self._ends
        e = (b - a) / self.lengths[:, None]
        integ = flow.integral()
        fx = float(np.sum(e[:, 0] * integ))
        fz = float(np.sum(e[:, 1] * integ))
        x0, z0 = self._pole
        # moment about P₀, translated to the origin: T_O = T_P₀ + (P₀ × F)_y
        ty = float(np.sum(self._moment_arms * integ)) + (z0 * fx - x0 * fz)
        return fx, fz, ty


def _orient(o, a, b):
    """Sign of the cross product ``(a − o) × (b − o)`` (row-wise on ``(..., 2)`` arrays):
    +1 left turn, −1 right turn, 0 collinear."""
    return np.sign((a[..., 0] - o[..., 0]) * (b[..., 1] - o[..., 1])
                   - (a[..., 1] - o[..., 1]) * (b[..., 0] - o[..., 0]))


def _on_segment(o, a, p):
    """For a point ``p`` collinear with segment ``o–a``: whether it lies on the segment."""
    return ((np.minimum(o[..., 0], a[..., 0]) <= p[..., 0])
            & (p[..., 0] <= np.maximum(o[..., 0], a[..., 0]))
            & (np.minimum(o[..., 1], a[..., 1]) <= p[..., 1])
            & (p[..., 1] <= np.maximum(o[..., 1], a[..., 1])))


def _segments_meet(p1, p2, p3, p4):
    """Whether closed segments ``p1–p2`` and ``p3–p4`` share a point (proper crossing, a
    touching end point or a collinear overlap), row-wise; the standard orientation test."""
    d1 = _orient(p3, p4, p1)
    d2 = _orient(p3, p4, p2)
    d3 = _orient(p1, p2, p3)
    d4 = _orient(p1, p2, p4)
    proper = (d1 * d2 < 0) & (d3 * d4 < 0)
    touch = (((d1 == 0) & _on_segment(p3, p4, p1)) | ((d2 == 0) & _on_segment(p3, p4, p2))
             | ((d3 == 0) & _on_segment(p1, p2, p3)) | ((d4 == 0) & _on_segment(p1, p2, p4)))
    return proper | touch


def _meet_scalar(p1, p2, p3, p4) -> bool:
    """:func:`_segments_meet` for one pair of segments given as ``(x, z)`` float tuples."""

    def orient(o, a, b):
        c = (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])
        return (c > 0.0) - (c < 0.0)

    def on(o, a, r):
        return (min(o[0], a[0]) <= r[0] <= max(o[0], a[0])
                and min(o[1], a[1]) <= r[1] <= max(o[1], a[1]))

    d1, d2 = orient(p3, p4, p1), orient(p3, p4, p2)
    d3, d4 = orient(p1, p2, p3), orient(p1, p2, p4)
    if d1 * d2 < 0 and d3 * d4 < 0:
        return True
    return ((d1 == 0 and on(p3, p4, p1)) or (d2 == 0 and on(p3, p4, p2))
            or (d3 == 0 and on(p1, p2, p3)) or (d4 == 0 and on(p1, p2, p4)))


_PAIR_CHUNK = 1 << 18


def _self_intersects(nodes: np.ndarray) -> bool:
    """Whether the closed polygon ``nodes`` is not simple: two non-adjacent walls meet
    (cross, touch or overlap), or two adjacent walls fold back onto each other (collinear and
    pointing apart from their shared node, so they overlap). Evaluated exactly on the floating-
    point coordinates taken relative to the first node, over all O(n²) wall pairs."""
    p = nodes - nodes[0]
    n = len(p)
    if n <= 8:  # small cells (wing boxes have n = 4): plain floats, no array overhead
        pts = [(float(x), float(z)) for x, z in p]
        for k in range(n):
            a, b, c = pts[k], pts[(k + 1) % n], pts[(k + 2) % n]
            ux, uz, vx, vz = b[0] - a[0], b[1] - a[1], c[0] - b[0], c[1] - b[1]
            if ux * vz - uz * vx == 0.0 and ux * vx + uz * vz < 0.0:
                return True
        return any(
            _meet_scalar(pts[i], pts[i + 1], pts[j], pts[(j + 1) % n])
            for i in range(n - 2)
            for j in range(i + 2, n if i > 0 else n - 1)
        )
    q = np.roll(p, -1, axis=0)
    u = q - p
    v = np.roll(u, -1, axis=0)
    cross = u[:, 0] * v[:, 1] - u[:, 1] * v[:, 0]
    if np.any((cross == 0.0) & (np.sum(u * v, axis=1) < 0.0)):
        return True
    # non-adjacent wall pairs (i, j): j ≥ i + 2, and not (0, n − 1)
    i, j = np.triu_indices(n, k=2)
    keep = ~((i == 0) & (j == n - 1))
    i, j = i[keep], j[keep]
    for k in range(0, len(i), _PAIR_CHUNK):
        ii, jj = i[k:k + _PAIR_CHUNK], j[k:k + _PAIR_CHUNK]
        if np.any(_segments_meet(p[ii], q[ii], p[jj], q[jj])):
            return True
    return False
