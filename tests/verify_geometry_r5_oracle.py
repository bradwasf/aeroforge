"""Round-5 verifier's independent oracles and seeded generators (no tests here).

Expectations and tolerances: validation/reports/geometry-verification.md §15.1, committed
before any check was run. The tests are in ``verify_geometry_r5_*.py``. Nothing here calls
``aeroforge.geometry.mesh.self_intersections`` or ``aeroforge.geometry.step_face``.

* :func:`crossing_pairs` — exact triangle–triangle crossing test. Two triangles that share no
  vertex *cross* iff they are not coplanar, each has vertices strictly on both sides of the
  other's plane, and the open intervals in which their interiors meet the planes' common line
  overlap. Orientation signs come from a float determinant with a conservative error bound;
  every sign inside the bound, and every interval comparison that is not clear by a wide
  margin, is recomputed in ``fractions.Fraction`` (exact on binary64 inputs). Returns each
  crossing pair with its *depth*: the smaller of the two straddle depths (min over the two
  triangles of min(max distance above, max distance below the other's plane)) and of the
  overlap length on the common line.
* :func:`sym_diff_area` — exact |A △ B| of two closed polygons (even–odd rule) by vertical
  slab decomposition: every vertex abscissa and every exact edge crossing is a slab boundary,
  inside a slab no two edges cross, and the area is a sum of trapezoids in ``Fraction``.
* :func:`winding_number` — generalised winding number of a closed triangle mesh
  (Van Oosterom–Strackee solid angles).
* Seeded wing generators (``numpy.random.default_rng(seed)``): :func:`camber_wing`,
  :func:`uturn_tilt_wing`, :func:`symmetric_cross_wing`.
"""

from __future__ import annotations

import itertools
import math
from fractions import Fraction

import numpy as np

# ----------------------------------------------------------------------------- exact helpers

_EPS = 2.0**-52


def _fr(x) -> Fraction:
    return Fraction(float(x))


def _sub(a, b):
    return [a[0] - b[0], a[1] - b[1], a[2] - b[2]]


def _cross(a, b):
    return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _exact_pair(P: np.ndarray, Q: np.ndarray) -> float | None:
    """Exact crossing test of triangles P, Q ((3, 3) float). None: no crossing; else depth."""
    p = [[_fr(x) for x in row] for row in P]
    q = [[_fr(x) for x in row] for row in Q]
    np_ = _cross(_sub(p[1], p[0]), _sub(p[2], p[0]))
    nq = _cross(_sub(q[1], q[0]), _sub(q[2], q[0]))
    if all(c == 0 for c in np_) or all(c == 0 for c in nq):
        return None  # degenerate triangle: no interior
    dq = [_dot(np_, _sub(v, p[0])) for v in q]  # Q's vertices against P's plane (× |n_p|)
    dp = [_dot(nq, _sub(v, q[0])) for v in p]
    if not (max(dq) > 0 and min(dq) < 0 and max(dp) > 0 and min(dp) < 0):
        return None
    L = _cross(np_, nq)
    if all(c == 0 for c in L):
        return None

    def interval(t, d):
        pts = []
        for i in range(3):
            a, b = t[i], t[(i + 1) % 3]
            da, db = d[i], d[(i + 1) % 3]
            if da == 0:
                pts.append(a)
            if (da > 0 and db < 0) or (da < 0 and db > 0):
                s = da / (da - db)
                pts.append([a[k] + s * (b[k] - a[k]) for k in range(3)])
        ts = [_dot(L, x) for x in pts]
        return min(ts), max(ts)

    lp, hp = interval(p, dp)
    lq, hq = interval(q, dq)
    lo, hi = max(lp, lq), min(hp, hq)
    if not lo < hi:
        return None
    nl = math.sqrt(float(_dot(L, L)))
    npn, nqn = math.sqrt(float(_dot(np_, np_))), math.sqrt(float(_dot(nq, nq)))
    straddle_q = min(float(max(dq)), float(-min(dq))) / npn
    straddle_p = min(float(max(dp)), float(-min(dp))) / nqn
    return min(straddle_p, straddle_q, float(hi - lo) / nl)


def _aabb_pairs(lo: np.ndarray, hi: np.ndarray, chunk: int = 256) -> np.ndarray:
    """All pairs i < j of overlapping closed boxes (brute force, chunked)."""
    out = []
    m = len(lo)
    for s in range(0, m, chunk):
        e = min(m, s + chunk)
        ov = np.all((lo[s:e, None] <= hi[None]) & (lo[None] <= hi[s:e, None]), axis=2)
        i, j = np.nonzero(ov)
        i = i + s
        keep = i < j
        out.append(np.stack([i[keep], j[keep]], 1))
    return np.vstack(out) if out else np.zeros((0, 2), np.int64)


def crossing_pairs(vertices: np.ndarray, triangles: np.ndarray) -> dict[tuple[int, int], float]:
    """Exact crossing pairs (triangle index pairs i < j sharing no vertex) → depth (m)."""
    v = np.asarray(vertices, float)
    t = np.asarray(triangles, np.int64).reshape(-1, 3)
    P = v[t]
    lo, hi = P.min(axis=1), P.max(axis=1)
    pairs = _aabb_pairs(lo, hi)
    if not len(pairs):
        return {}
    i, j = pairs[:, 0], pairs[:, 1]
    shared = (t[i][:, :, None] == t[j][:, None, :]).any(axis=(1, 2))
    i, j = i[~shared], j[~shared]

    # float orientation of each vertex of one against the other's plane, with a conservative
    # absolute error bound (16 ε × the permanent of the difference vectors); a sign is only
    # trusted outside the bound
    def orient(a, b):
        e1 = P[a, 1] - P[a, 0]
        e2 = P[a, 2] - P[a, 0]
        n = np.cross(e1, e2)
        d = P[b] - P[a, 0][:, None, :]
        val = np.einsum("pj,pkj->pk", n, d)
        perm = np.einsum(
            "pj,pkj->pk",
            np.abs(e1)[:, [1, 2, 0]] * np.abs(e2)[:, [2, 0, 1]]
            + np.abs(e1)[:, [2, 0, 1]] * np.abs(e2)[:, [1, 2, 0]],
            np.abs(d),
        )
        bound = 16.0 * _EPS * perm + 1e-300
        sure_pos = val > bound
        sure_neg = val < -bound
        return sure_pos, sure_neg

    sp_q, sn_q = orient(i, j)
    sp_p, sn_p = orient(j, i)
    # surely not crossing: the vertices of one are all surely on one side of the other's
    # plane (no vertex surely positive or uncertain, or none surely negative or uncertain)
    q_no_pos = ~(sp_q | (~sp_q & ~sn_q)).any(axis=1)  # no vertex positive or uncertain
    q_no_neg = ~(sn_q | (~sp_q & ~sn_q)).any(axis=1)
    p_no_pos = ~(sp_p | (~sp_p & ~sn_p)).any(axis=1)
    p_no_neg = ~(sn_p | (~sp_p & ~sn_p)).any(axis=1)
    out_ = q_no_pos | q_no_neg | p_no_pos | p_no_neg
    cand = np.nonzero(~out_)[0]
    res: dict[tuple[int, int], float] = {}
    for k in cand:
        a, b = int(i[k]), int(j[k])
        dep = _exact_pair(P[a], P[b])
        if dep is not None:
            res[(min(a, b), max(a, b))] = dep
    return res


# ----------------------------------------------------------------------------- polygons


def _orient2(a, b, c):
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def sym_diff_area(A: np.ndarray, B: np.ndarray) -> float:
    """Exact |A △ B| (m²) of two closed polygons ((n, 2) arrays, edge n−1 → 0 included),
    even–odd rule, by slab decomposition in ``Fraction`` (returned as float).

    Slab boundaries: every vertex abscissa and the abscissa of every proper crossing of two
    edges (exact). Inside a slab no two edges cross, so sorting the active edges by their
    mid-slab ordinate and toggling each polygon's parity gives the exact trapezoids.
    """
    edges = []  # ((x0, y0), (x1, y1), poly) as Fractions, x0 < x1 (vertical edges dropped)
    xs: set[Fraction] = set()
    for poly, Pg in ((0, A), (1, B)):
        pts = [(_fr(x), _fr(y)) for x, y in np.asarray(Pg, float)]
        xs |= {p[0] for p in pts}
        for k in range(len(pts)):
            a, b = pts[k], pts[(k + 1) % len(pts)]
            if a[0] == b[0]:
                continue
            if a[0] > b[0]:
                a, b = b, a
            edges.append((a, b, poly))
    ne = len(edges)
    ex = np.array([[float(a[0]), float(a[1]), float(b[0]), float(b[1])] for a, b, _ in edges])
    ylo, yhi = np.minimum(ex[:, 1], ex[:, 3]), np.maximum(ex[:, 1], ex[:, 3])
    order = np.argsort(ex[:, 0], kind="stable")
    x0s = ex[order, 0]
    wmax = float(np.max(ex[:, 2] - ex[:, 0])) if ne else 0.0
    for s in range(ne):
        lo_i = np.searchsorted(x0s, ex[s, 0] - wmax, side="left")
        hi_i = np.searchsorted(x0s, ex[s, 2], side="right")
        cand = order[lo_i:hi_i]
        cand = cand[(cand > s) & (ex[cand, 2] >= ex[s, 0]) & (ylo[cand] <= yhi[s])
                    & (ylo[s] <= yhi[cand])]  # fmt: skip
        a, b, _ = edges[s]
        for t in cand:
            c, d, _ = edges[int(t)]
            o1, o2 = _orient2(a, b, c), _orient2(a, b, d)
            if not o1 * o2 < 0:
                continue
            o3, o4 = _orient2(c, d, a), _orient2(c, d, b)
            if o3 * o4 < 0:
                u = o1 / (o1 - o2)
                xs.add(c[0] + u * (d[0] - c[0]))
    xs_sorted = sorted(xs)
    starts: dict[Fraction, list[int]] = {}
    ends: dict[Fraction, list[int]] = {}
    for k, (a, b, _) in enumerate(edges):
        starts.setdefault(a[0], []).append(k)
        ends.setdefault(b[0], []).append(k)
    active: set[int] = set()
    total = Fraction(0)
    for xa, xb in itertools.pairwise(xs_sorted):
        active.difference_update(ends.get(xa, ()))
        active.update(starts.get(xa, ()))
        if len(active) < 2:
            continue
        rows = []
        for e in active:
            a, b, poly = edges[e]
            sl = (b[1] - a[1]) / (b[0] - a[0])
            ya = a[1] + sl * (xa - a[0])
            yb = a[1] + sl * (xb - a[0])
            rows.append((ya + yb, ya, yb, poly))
        rows.sort(key=lambda r: r[0])
        par = [0, 0]
        acc = Fraction(0)
        for k in range(len(rows) - 1):
            par[rows[k][3]] ^= 1
            if par[0] != par[1]:
                acc += (rows[k + 1][1] - rows[k][1]) + (rows[k + 1][2] - rows[k][2])
        total += (xb - xa) * acc / 2
    return float(total)


def polygon_area(P: np.ndarray) -> float:
    """Exact |shoelace| area (float)."""
    pts = [(_fr(x), _fr(y)) for x, y in np.asarray(P, float)]
    s = Fraction(0)
    for k in range(len(pts)):
        a, b = pts[k], pts[(k + 1) % len(pts)]
        s += a[0] * b[1] - b[0] * a[1]
    return float(abs(s) / 2)


def plane_basis(points: np.ndarray) -> tuple[np.ndarray, np.ndarray, float]:
    """Origin, (3, 3) basis (rows e1, e2, n) of the best-fit plane, and max off-plane distance."""
    o = points.mean(axis=0)
    _, _, vt = np.linalg.svd(points - o, full_matrices=False)
    off = float(np.max(np.abs((points - o) @ vt[2])))
    return o, vt, off


# ----------------------------------------------------------------------------- mesh helpers


def winding_number(vertices: np.ndarray, triangles: np.ndarray, x: np.ndarray) -> np.ndarray:
    """Generalised winding numbers of points ``x`` ((k, 3)) w.r.t. the oriented mesh."""
    P = vertices[triangles]
    out = np.zeros(len(x))
    for k, p in enumerate(x):
        a, b, c = P[:, 0] - p, P[:, 1] - p, P[:, 2] - p
        la, lb, lc = (np.linalg.norm(z, axis=1) for z in (a, b, c))
        num = np.einsum("ij,ij->i", a, np.cross(b, c))
        den = (la * lb * lc + np.einsum("ij,ij->i", a, b) * lc
               + np.einsum("ij,ij->i", b, c) * la + np.einsum("ij,ij->i", c, a) * lb)  # fmt: skip
        out[k] = float(np.sum(2.0 * np.arctan2(num, den))) / (4.0 * math.pi)
    return out


def edge_use(triangles: np.ndarray) -> dict[str, int]:
    """Counts of undirected edges by use: boundary (1), manifold-consistent (2, opposite
    directions), inconsistent (2, same direction) and non-manifold (> 2)."""
    t = np.asarray(triangles, np.int64)
    d = np.concatenate([t[:, [0, 1]], t[:, [1, 2]], t[:, [2, 0]]])
    key = np.sort(d, axis=1)
    fwd = d[:, 0] < d[:, 1]
    uk, inv, cnt = np.unique(key, axis=0, return_inverse=True, return_counts=True)
    nf = np.bincount(inv.reshape(-1), weights=fwd, minlength=len(uk))
    return {
        "boundary": int(np.sum(cnt == 1)),
        "consistent": int(np.sum((cnt == 2) & (nf == 1))),
        "inconsistent": int(np.sum((cnt == 2) & (nf != 1))),
        "nonmanifold": int(np.sum(cnt > 2)),
    }


def t_junctions(vertices: np.ndarray, triangles: np.ndarray, near: np.ndarray, tol: float) -> int:
    """Vertices (among those flagged ``near``) lying within ``tol`` of the interior of an edge
    of a triangle that has a vertex ``near``, without being an end of that edge or a vertex of
    a triangle that uses that edge (T-junctions)."""
    t = np.asarray(triangles, np.int64)
    sel = near[t].any(axis=1)
    e = np.unique(np.sort(np.concatenate([t[sel][:, [0, 1]], t[sel][:, [1, 2]],
                                          t[sel][:, [2, 0]]]), axis=1), axis=0)  # fmt: skip
    vid = np.nonzero(near)[0]
    if not len(vid) or not len(e):
        return 0
    a, b = vertices[e[:, 0]], vertices[e[:, 1]]
    ab = b - a
    L2 = np.einsum("ij,ij->i", ab, ab)
    bad = 0
    for s in range(0, len(vid), 512):
        vv = vid[s : s + 512]
        X = vertices[vv]
        tt = np.einsum("vij,ij->vi", X[:, None] - a[None], ab) / np.where(L2 > 0, L2, 1)[None]
        proj = a[None] + tt[..., None] * ab[None]
        dist = np.linalg.norm(X[:, None] - proj, axis=2)
        Lr = np.sqrt(L2)[None]
        inner = (tt * Lr > tol) & ((1 - tt) * Lr > tol)
        isend = (vv[:, None] == e[None, :, 0]) | (vv[:, None] == e[None, :, 1])
        cand = inner & (dist <= tol) & ~isend
        for vi, ei in zip(*np.nonzero(cand), strict=True):
            # not a T-junction if the vertex and the edge belong to one triangle (a sliver:
            # its third vertex lies within tol of the edge, e.g. 6.7e-10 m on symcross 710185)
            u, w, x = int(e[ei, 0]), int(e[ei, 1]), int(vv[vi])
            if not np.any((t == u).any(axis=1) & (t == w).any(axis=1) & (t == x).any(axis=1)):
                bad += 1
    return bad


def joint_ring_pairs(rings: np.ndarray, rel: float = 1e-9) -> list[int]:
    """Indices j such that rings j and j+1 are distinct and lie in one plane (a step face)."""
    out = []
    size = float(np.ptp(rings.reshape(-1, 3), axis=0).max())
    for j in range(len(rings) - 1):
        both = np.vstack([rings[j], rings[j + 1]])
        if np.allclose(rings[j], rings[j + 1], rtol=0, atol=1e-15):
            continue
        _, _, off = plane_basis(both)
        if off <= rel * max(size, 1.0):
            out.append(j)
    return out


def plane_triangles(vertices, triangles, o, n, tol=1e-9) -> np.ndarray:
    """Mask of triangles whose three vertices are within ``tol`` of the plane (o, n)."""
    n = np.asarray(n, float) / np.linalg.norm(n)
    d = np.abs((vertices - o) @ n)
    return (d[triangles] <= tol).all(axis=1)


def tri_area(vertices, triangles) -> float:
    p = vertices[triangles]
    return 0.5 * float(
        np.sum(np.linalg.norm(np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]), axis=1))
    )


# ----------------------------------------------------------------------------- generators

_CAMBER_FOILS = ["6412", "6409", "7412", "7515", "8412", "8510", "9412", "9512", "6312", "9615"]


def _chain(angles_deg, lengths, chords, twists_rad, sweeps, foils, root=(0.0, 0.0, 0.0)):
    les = [np.array(root, float)]
    for a, ln, sw in zip(angles_deg, lengths, sweeps, strict=True):
        r = math.radians(a)
        les.append(les[-1] + np.array([sw, ln * math.cos(r), ln * math.sin(r)]))
    return [
        dict(le=le.tolist(), chord=float(c), twist=float(tw), foil=f)
        for le, c, tw, f in zip(les, chords, twists_rad, foils, strict=True)
    ]


def camber_wing(seed: int):
    """High-camber family: NACA 6–9 % camber, 3–5 sections, cumulative kinks to ±175°,
    twist steps ±30°, taper 0.3–1.5, small sweep; non-symmetric. Returns (sections, False)."""
    rng = np.random.default_rng(seed)
    n = int(rng.integers(3, 6))
    ang = [float(rng.uniform(-20, 20))]
    for _ in range(n - 2):
        ang.append(ang[-1] + float(rng.choice([-1, 1]) * rng.uniform(30, 175)))
    lengths = [float(rng.uniform(1.0, 3.5))] + [float(rng.uniform(0.3, 2.5)) for _ in range(n - 2)]
    c0 = float(rng.uniform(0.8, 2.0))
    chords = [c0]
    for _ in range(n - 1):
        chords.append(chords[-1] * float(rng.uniform(0.3, 1.5)))
    tw = [math.radians(float(rng.uniform(-5, 5)))]
    for _ in range(n - 1):
        tw.append(tw[-1] + math.radians(float(rng.uniform(-30, 30))))
    sweeps = [float(rng.uniform(-0.3, 0.8)) for _ in range(n - 1)]
    foils = [str(rng.choice(_CAMBER_FOILS)) for _ in range(n)]
    return _chain(ang, lengths, chords, tw, sweeps, foils), False


def uturn_tilt_wing(theta_deg: float, foil: str = "0012"):
    """A U-turn: panel 1 along +y (length 3, chord 1), panel 2 straight down (0.6 m), panel 3
    back toward −y tilted up by ``theta_deg`` (length 2.4). As θ grows, panel 3's outboard
    end approaches panel 1's lower surface and then passes through it (non-adjacent panels;
    the joints stay valid). Bisection on θ gives near-touching and grazing cases. Non-symmetric.
    """
    return _chain([0.0, -90.0, 180.0 - theta_deg], [3.0, 0.6, 2.4], [1.0] * 4, [0.0] * 4,
                  [0.0, 0.0, 0.0], [foil] * 4), False  # fmt: skip


def symmetric_cross_wing(seed: int):
    """Symmetric wing whose outboard panel turns back toward (and possibly through) the mirror
    plane y = 0: inboard panel dihedral 0–40°, outboard panel turning by 100–175°."""
    rng = np.random.default_rng(seed)
    d0 = float(rng.uniform(0, 40))
    k = float(rng.choice([-1, 1]) * rng.uniform(100, 175))
    l0 = float(rng.uniform(0.6, 2.0))
    l1 = float(rng.uniform(0.5, 3.0)) * l0
    chords = [float(rng.uniform(0.8, 1.5))] * 3
    tw = [0.0, math.radians(float(rng.uniform(-10, 10))), math.radians(float(rng.uniform(-20, 20)))]
    foils = [str(rng.choice(["0012", "2412", "6412"])) for _ in range(3)]
    root = (0.0, 0.05, 0.0)
    return _chain([d0, d0 + k], [l0, l1], chords, tw, [0.1, 0.1], foils, root=root), True


# ----------------------------------------------------------------------------- exact exposed area


def oracle_exposed_area(secs, sym: bool, k: int = 1, n: int = 8000) -> float:
    """|D₁ △ D₂| at joint ``k`` (one side) of the r3 oracle's exact crossing loops C₁, C₂
    (``verify_geometry_r3_numerics``: ``_Panel``, ``_crossing``), each sampled at ``n``
    points in the chordwise parameter and closed by the TE segment, by :func:`sym_diff_area`.
    The inscribed polygons converge as O(n⁻²): on A3/A4/A9 the value at n = 8 000 is within
    1e-8 m² of the n → ∞ extrapolation (§15.3)."""
    import verify_geometry_r3_numerics as V

    panels, joints, _ = V._wing_spec(secs, sym)
    p1, p2 = panels[k - 1], panels[k]
    o, nn = joints[k]
    n1, n2 = V._oriented(p1, nn, "hi"), V._oriented(p2, nn, "lo")
    ts = np.linspace(0, 2 * math.pi, n + 1)[:-1]
    C1 = np.array([p1.eval(t, V._crossing(p1, t, o, n1, 1.0))[0] for t in ts])
    C2 = np.array([p2.eval(t, V._crossing(p2, t, o, n2, 0.0))[0] for t in ts])
    e = np.asarray(nn, float) / np.linalg.norm(nn)
    a1 = np.cross(e, [1.0, 0.0, 0.0])
    a1 /= np.linalg.norm(a1)
    a2 = np.cross(e, a1)
    P1 = np.c_[(C1 - o) @ a1, (C1 - o) @ a2]
    P2 = np.c_[(C2 - o) @ a1, (C2 - o) @ a2]
    return sym_diff_area(P1, P2)
