"""Round-6 verifier's exact oracles and seeded families (PR #27, §17).

Shares no code with ``aeroforge.geometry.mesh`` / ``step_face`` or with the round-5 oracle
(``verify_geometry_r5_oracle``). Every binary64 value is converted exactly
(``fractions.Fraction``), so every decision below is exact for the given float inputs.

* :func:`halfspace_volumes` — V⁻, V⁺: the volume of a closed solid on each side of the plane
  y = 0, from its boundary triangles alone. With ``F = (0, y, 0)`` (div F = 1, F = 0 on
  y = 0) the divergence theorem gives ``V⁻ = Σ ∫_{T ∩ {y<0}} y n_y dA`` over the outward
  triangles (the cut face in y = 0 contributes nothing), so a face lying in y = 0 (a root on
  the plane, a cap there) never needs to be present. Each triangle is clipped at y = 0
  exactly; ``∫ y n_y dA`` over a sub-triangle is (vector area)_y × (mean y of its vertices).
* :func:`crossing_pairs` — triangle pairs (no shared vertex id) whose relative interiors
  cross: not coplanar, each has vertices strictly on both sides of the other's plane, and
  the two open intervals they cut on the planes' common line overlap with positive length.
* :func:`sym_diff_area` — |D₁ △ D₂| of two simple polygons by Green's theorem on the boundary
  of D₁ ∩ D₂ (edges split exactly at every crossing; each piece classified by its midpoint,
  exactly), ``|D₁| + |D₂| − 2 |D₁ ∩ D₂|``.
"""

from __future__ import annotations

import itertools
import math
import zlib
from fractions import Fraction as Fr
from typing import Any

import numpy as np

R = math.radians


# --------------------------------------------------------------------------------- exact
def _f(x: float) -> Fr:
    return Fr(float(x))


def _fv(p) -> tuple[Fr, Fr, Fr]:
    return (_f(p[0]), _f(p[1]), _f(p[2]))


def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _sgn(x: Fr) -> int:
    return (x > 0) - (x < 0)


# ------------------------------------------------------------------ half-space volumes
def _clip_neg(tri: list[tuple[Fr, Fr, Fr]]) -> list[list[tuple[Fr, Fr, Fr]]]:
    """Sub-triangles of ``tri`` with y ≤ 0 (exact clip at y = 0)."""
    poly: list[tuple[Fr, Fr, Fr]] = []
    for i in range(3):
        p, q = tri[i], tri[(i + 1) % 3]
        if p[1] <= 0:
            poly.append(p)
        if (p[1] < 0 < q[1]) or (q[1] < 0 < p[1]):
            t = p[1] / (p[1] - q[1])
            poly.append((p[0] + t * (q[0] - p[0]), Fr(0), p[2] + t * (q[2] - p[2])))
    return [[poly[0], poly[k], poly[k + 1]] for k in range(1, len(poly) - 1)]


def _flux_y(tri) -> Fr:
    a, b, c = tri
    area_y = _cross(_sub(b, a), _sub(c, a))[1] / 2
    return area_y * (a[1] + b[1] + c[1]) / 3


def halfspace_volumes(vertices: np.ndarray, triangles: np.ndarray) -> tuple[Fr, Fr]:
    """(V⁻, V⁺) of the solid bounded by the outward ``triangles`` (exact)."""
    neg = pos = Fr(0)
    v = [_fv(p) for p in np.asarray(vertices, float)]
    for t in np.asarray(triangles, np.int64):
        tri = [v[int(i)] for i in t]
        ys = [p[1] for p in tri]
        if max(ys) <= 0:
            neg += _flux_y(tri)
        elif min(ys) >= 0:
            pos += _flux_y(tri)
        else:
            sub_neg = sum((_flux_y(s) for s in _clip_neg(tri)), Fr(0))
            neg += sub_neg
            pos += _flux_y(tri) - sub_neg
    return neg, pos  # e.g. a face at y = −1 with outward n_y = −1 gives +area


# --------------------------------------------------------------- triangle-pair crossings
def _plane_signs(tri, pts) -> tuple[list[int], tuple[Fr, Fr, Fr], Fr]:
    n = _cross(_sub(tri[1], tri[0]), _sub(tri[2], tri[0]))
    d = _dot(n, tri[0])
    return [_sgn(_dot(n, p) - d) for p in pts], n, d


def _cut(tri, n, d, line_dir) -> tuple[Fr, Fr]:
    """Open interval (parameters along ``line_dir``) that ``tri`` cuts on the plane n·x = d."""
    s = [_dot(n, p) - d for p in tri]
    params = []
    for i in range(3):
        p, q, sp, sq = tri[i], tri[(i + 1) % 3], s[i], s[(i + 1) % 3]
        if sp == 0:
            params.append(_dot(p, line_dir))
        if (sp < 0 < sq) or (sq < 0 < sp):
            t = sp / (sp - sq)
            x = tuple(p[k] + t * (q[k] - p[k]) for k in range(3))
            params.append(_dot(x, line_dir))
    return min(params), max(params)


def tri_pair_crosses(t1, t2) -> bool:
    """Exact: the relative interiors of triangles ``t1``, ``t2`` (Fraction points) cross."""
    s2, n1, d1 = _plane_signs(t1, t2)
    if not (1 in s2 and -1 in s2):
        return False
    s1, n2, d2 = _plane_signs(t2, t1)
    if not (1 in s1 and -1 in s1):
        return False
    ld = _cross(n1, n2)
    if ld == (0, 0, 0):
        return False
    a0, a1 = _cut(t1, n2, d2, ld)
    b0, b1 = _cut(t2, n1, d1, ld)
    return min(a1, b1) > max(a0, b0)


def _depth(t1: np.ndarray, t2: np.ndarray) -> float:
    def one(a, b):
        n = np.cross(a[1] - a[0], a[2] - a[0])
        n = n / np.linalg.norm(n)
        d = (b - a[0]) @ n
        return min(d.max(), -d.min())

    return float(min(one(t1, t2), one(t2, t1)))


def crossing_pairs(vertices: np.ndarray, triangles: np.ndarray) -> list[tuple[int, int, float]]:
    """``(i, j, depth)`` for every crossing pair of triangles sharing no vertex id (exact).

    Broad phase: brute-force box overlap in floats with the boxes inflated by 1e-9 × size
    (any crossing pair has overlapping exact boxes; inflation only adds candidates)."""
    v = np.asarray(vertices, float)
    t = np.asarray(triangles, np.int64)
    p = v[t]
    lo, hi = p.min(axis=1), p.max(axis=1)
    pad = 1e-9 * max(1.0, float(np.ptp(v, axis=0).max()))
    lo, hi = lo - pad, hi + pad
    exact: dict[int, list] = {}
    out = []
    order = np.argsort(lo[:, 0])
    los, his = lo[order], hi[order]
    for a in range(len(order)):
        # sweep in x: candidates b > a with lo_x(b) ≤ hi_x(a)
        end = np.searchsorted(los[:, 0], his[a, 0], side="right")
        if end <= a + 1:
            continue
        cand = np.arange(a + 1, end)
        ok = np.all((los[cand] <= his[a]) & (los[a] <= his[cand]), axis=1)
        i = int(order[a])
        for b in cand[ok]:
            j = int(order[b])
            if set(t[i].tolist()) & set(t[j].tolist()):
                continue
            ti = exact.setdefault(i, [_fv(q) for q in p[i]])
            tj = exact.setdefault(j, [_fv(q) for q in p[j]])
            if tri_pair_crosses(ti, tj):
                out.append((min(i, j), max(i, j), _depth(p[i], p[j])))
    return out


# ------------------------------------------------------------------ polygon boolean
def _orient2(a, b, c) -> Fr:
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _point_on_segment(p, a, b) -> bool:
    if _orient2(a, b, p) != 0:
        return False
    return min(a[0], b[0]) <= p[0] <= max(a[0], b[0]) and min(a[1], b[1]) <= p[1] <= max(
        a[1], b[1]
    )


def _classify(p, poly) -> int:
    """+1 inside, 0 on the boundary, −1 outside (even–odd, exact)."""
    n = len(poly)
    inside = False
    for i in range(n):
        a, b = poly[i], poly[(i + 1) % n]
        if _point_on_segment(p, a, b):
            return 0
        if (a[1] > p[1]) != (b[1] > p[1]):
            x = a[0] + (p[1] - a[1]) * (b[0] - a[0]) / (b[1] - a[1])
            if x > p[0]:
                inside = not inside
    return 1 if inside else -1


def _area(poly) -> Fr:
    n = len(poly)
    return sum(
        (poly[i][0] * poly[(i + 1) % n][1] - poly[(i + 1) % n][0] * poly[i][1] for i in range(n)),
        Fr(0),
    ) / 2


def _split_params(a, b, other) -> list[Fr]:
    """Parameters t ∈ (0, 1) where segment a–b meets an edge of ``other`` (exact)."""
    ts = set()
    d = (b[0] - a[0], b[1] - a[1])
    n = len(other)
    for k in range(n):
        c, e = other[k], other[(k + 1) % n]
        f = (e[0] - c[0], e[1] - c[1])
        den = d[0] * f[1] - d[1] * f[0]
        if den == 0:  # parallel: split at the other edge's end points lying on a–b
            for q in (c, e):
                if _point_on_segment(q, a, b):
                    t = ((q[0] - a[0]) * d[0] + (q[1] - a[1]) * d[1]) / (d[0] ** 2 + d[1] ** 2)
                    if 0 < t < 1:
                        ts.add(t)
            continue
        t = ((c[0] - a[0]) * f[1] - (c[1] - a[1]) * f[0]) / den
        s = ((c[0] - a[0]) * d[1] - (c[1] - a[1]) * d[0]) / den
        if 0 < t < 1 and 0 <= s <= 1:
            ts.add(t)
    return sorted(ts)


def _edge_dir_on(p, poly) -> tuple[Fr, Fr] | None:
    n = len(poly)
    for i in range(n):
        a, b = poly[i], poly[(i + 1) % n]
        if _point_on_segment(p, a, b) and a != b:
            return (b[0] - a[0], b[1] - a[1])
    return None


def _inside_boundary_integral(P, Q, keep_same: bool) -> Fr:
    """Σ ∫ x dy over the pieces of ∂P inside Q (and, if ``keep_same``, pieces on ∂Q running
    in the same direction)."""
    tot = Fr(0)
    n = len(P)
    for i in range(n):
        a, b = P[i], P[(i + 1) % n]
        if a == b:
            continue
        ts = [Fr(0), *_split_params(a, b, Q), Fr(1)]
        for t0, t1 in itertools.pairwise(ts):
            p0 = (a[0] + t0 * (b[0] - a[0]), a[1] + t0 * (b[1] - a[1]))
            p1 = (a[0] + t1 * (b[0] - a[0]), a[1] + t1 * (b[1] - a[1]))
            m = ((p0[0] + p1[0]) / 2, (p0[1] + p1[1]) / 2)
            c = _classify(m, Q)
            use = c == 1
            if c == 0 and keep_same:
                d = _edge_dir_on(m, Q)
                e = (b[0] - a[0], b[1] - a[1])
                use = d is not None and d[0] * e[0] + d[1] * e[1] > 0
            if use:
                tot += (p0[0] + p1[0]) * (p1[1] - p0[1]) / 2
    return tot


def sym_diff_area(P_xy: np.ndarray, Q_xy: np.ndarray) -> Fr:
    """|P △ Q| for two simple polygons (2-D points, any orientation), exact."""
    P = [(_f(x), _f(y)) for x, y in P_xy]
    Q = [(_f(x), _f(y)) for x, y in Q_xy]
    if _area(P) < 0:
        P = P[::-1]
    if _area(Q) < 0:
        Q = Q[::-1]
    inter = _inside_boundary_integral(P, Q, True) + _inside_boundary_integral(Q, P, False)
    return _area(P) + _area(Q) - 2 * inter


def project_to_plane(points: np.ndarray, normal: np.ndarray) -> tuple[np.ndarray, float]:
    """Drop the coordinate with the largest |normal| component (an exact projection); the
    factor converts projected areas to true areas (|n| / |n_k|)."""
    k = int(np.argmax(np.abs(normal)))
    keep = [i for i in range(3) if i != k]
    return points[:, keep], float(np.linalg.norm(normal) / abs(normal[k]))


def starboard_triangles(mesh, name: str = "w", merged_root: bool = False) -> np.ndarray:
    """Triangles (global vertex ids) of the starboard half of symmetric wing ``name``.

    Flood fill over shared edges from a triangle at the starboard tip
    (``mesh.sections[0].rings[-1]``, the last ring of the starboard sequence). For a merged
    root (root LE on y = 0) the fill does not cross edges whose two end points lie exactly in
    y = 0 (the root ring). Sanity: the half has exactly half the wing's triangles."""
    tri = mesh.triangles[mesh.group(name)]
    v = mesh.vertices
    ss = next(s for s in mesh.sections if s.component == name)
    tip = ss.rings[-1][len(ss.rings[-1]) // 2]  # the starboard tip's LE point
    used = np.unique(tri)
    near = used[np.argmin(np.abs(v[used] - tip).max(axis=1))]
    assert np.abs(v[near] - tip).max() <= 1e-9, "starboard tip LE not among the wing's vertices"
    start = np.nonzero((tri == near).any(axis=1))[0]
    edges: dict[tuple[int, int], list[int]] = {}
    for k, t in enumerate(tri):
        for a, b in ((t[0], t[1]), (t[1], t[2]), (t[2], t[0])):
            edges.setdefault((min(a, b), max(a, b)), []).append(k)
    seen = {int(start[0])}
    stack = [int(start[0])]
    while stack:
        k = stack.pop()
        t = tri[k]
        for a, b in ((t[0], t[1]), (t[1], t[2]), (t[2], t[0])):
            if merged_root and v[a][1] == 0.0 and v[b][1] == 0.0:
                continue
            for k2 in edges[(min(a, b), max(a, b))]:
                if k2 not in seen:
                    seen.add(k2)
                    stack.append(k2)
    half = tri[sorted(seen)]
    assert 2 * len(half) == len(tri), (len(half), len(tri))
    return half


# ------------------------------------------------------------------ models / families
def wing_doc(sections: list[dict[str, Any]], symmetric: bool, airfoils: dict[str, Any]):
    """Aircraft with one wing ``w``: sections = dict(le, chord, twist [rad], foil id)."""
    from geometry_cases import doc

    secs = [
        {"leading_edge": [float(x) for x in s["le"]], "chord": float(s["chord"]),
         "airfoil": s["foil"], "twist": float(s.get("twist", 0.0))}
        for s in sections
    ]  # fmt: skip
    return doc({"wings": {"w": {"role": "other", "symmetric": symmetric, "sections": secs}}},
               airfoils)  # fmt: skip


def flat_bottom(n: int = 41, thickness: float = 0.10) -> list[tuple[float, float]]:
    """Plano-convex section: lower surface y = 0 exactly from LE to TE, upper
    y = 4 t x (1 − x) (Selig order, closed TE)."""
    x = (1 - np.cos(np.linspace(0.0, math.pi, n))) / 2
    up = [(float(a), float(4 * thickness * a * (1 - a))) for a in x[::-1]]
    lo = [(float(a), 0.0) for a in x[1:]]
    return up + lo


def panels(root, legs, chord=1.0, twist=0.0, foil="n0012"):
    """Sections from ``root`` along legs [(angle from +y toward +z [deg], length)]."""
    les = [np.array(root, float)]
    for ang, length in legs:
        a = R(ang)
        les.append(les[-1] + length * np.array([0.0, math.cos(a), math.sin(a)]))
    return [dict(le=le.tolist(), chord=chord, twist=twist, foil=foil) for le in les]


NACA = ["0006", "0012", "0018", "2412", "4415", "6409", "9405"]


def mirror_family(seed: int) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Seeded symmetric wing (§17.2): 1–3 panels; root LE on y = 0 or at y ∈ [1e-3, 0.4] m;
    first leg 0–80° dihedral; later legs turned by 60–200° so some come back across y = 0;
    chord 0.3–1.5 m with sweep; twist ±25°; NACA or the flat-bottom section. Seeds are
    ``zlib.crc32``-independent integers fed to ``numpy.random.default_rng``."""
    rng = np.random.default_rng(seed)
    npan = int(rng.integers(1, 4))
    root_y = 0.0 if rng.random() < 0.4 else float(rng.uniform(1e-3, 0.4))
    ang = float(rng.uniform(0.0, 80.0))
    le = np.array([0.0, root_y, 0.0])
    les = [le.copy()]
    for k in range(npan):
        if k > 0:
            ang += float(rng.uniform(60.0, 200.0)) * (1 if rng.random() < 0.7 else -1)
        length = float(rng.uniform(0.15, 1.5))
        nxt = les[-1] + np.array(
            [float(rng.uniform(-0.2, 0.6)) * length, length * math.cos(R(ang)),
             length * math.sin(R(ang))])  # fmt: skip
        les.append(nxt)
    foils = {f"n{c}": {"naca": c} for c in NACA} | {"flat": {"coordinates": flat_bottom()}}
    names = list(foils)
    secs = [
        dict(le=p.tolist(), chord=float(rng.uniform(0.3, 1.5)),
             twist=R(float(rng.uniform(-25.0, 25.0))), foil=names[int(rng.integers(len(names)))])
        for p in les
    ]  # fmt: skip
    return secs, foils


def seed_of(name: str) -> int:
    return zlib.crc32(name.encode())
