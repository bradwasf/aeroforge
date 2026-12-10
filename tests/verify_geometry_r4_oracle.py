"""Round-4 verifier's independent validity oracle and step-face integrals (no tests here).

Expectations and tolerances: validation/reports/geometry-verification.md §13.1 (rows V1–V3,
O1), committed before any check was run. Helpers only; the tests are in
``verify_geometry_r4_numerics.py``.

Validity of a lofted wing shell, judged without ``aeroforge.geometry.loft``'s own checks:

* ``topology``: exact edge topology of the component (watertight, consistently oriented)
  and a positive divergence-theorem volume.
* ``self_intersections``: every mesh edge against every triangle it does not touch; a
  transversal crossing (end points strictly on opposite sides, beyond ``1e-9 × size``, and
  the crossing point strictly inside the triangle) is a self-intersection. Independent of
  any loft formula. Coplanar overlaps (a folded planar step face) are not transversal; they
  are counted by ``step_folds``.
* ``on_surface``: every station point of every panel is mapped back to its panel parameter
  ``u = (r − r_LE0)·ŝ / (Δr_LE·ŝ)`` (exact: ĉ, û ⟂ ŝ) and compared with the r3 oracle's
  exact panel (``_Panel``, NACA equations, chordwise parameter ``t_p = π p / n`` of ring
  position ``p``); it must lie on it (≤ 1e-9 m) and inside the oracle's own trimmed range
  ``[a, b]`` (crossings by ``_crossing``, bracket scan + brentq to 1e-15).
* ``dense``: g = (r − o)·n̂_out ≤ 1e-9 m at 8 193 points of each oracle generator over
  ``[a, b]`` for each joint plane (no second crossing, no overlap).
* ``rings``: the r3 ring checks G2/G3/G4.

Step face (§12.4 dispute, row O1): the strip P(s, t) = (1 − s) C₁(t) + s C₂(t) lies in the
mitre plane, so ‖P_s × P_t‖ = |α(t) + β(t) s| with α = n·(C₁' × D), β = n·((C₂' − C₁') × D),
D = C₂ − C₁. ``ruled``: ∫∫ |α + β s| ds dt with the inner integral in closed form;
``triangulated``: the limit of any triangulated strip (two triangles per quad, either
diagonal), ∫ (|α| + |α + β|) / 2 dt. They differ only where α and α + β have opposite signs:
there the rulings cross inside the strip and the strip folds over itself.
"""

# ruff: noqa: B023

# ruff: noqa: RUF002, RUF003  (mathematical notation: α, β, ρ, ∪ as in the report)

from __future__ import annotations

import itertools
import math

import numpy as np
import verify_geometry_r3_numerics as V
from numpy.polynomial.legendre import leggauss
from scipy.optimize import brentq

from aeroforge.geometry import MeshSettings, build_mesh, component_properties

DENSE = 8193
TOL_ON = 1e-9  # m: station point on the oracle surface / inside its plane


# ----------------------------------------------------------------------------- mesh checks
def self_intersections(mesh, name: str, rel_eps: float = 1e-9, pairs: list | None = None) -> int:
    """Number of (edge, triangle) transversal crossings in component ``name`` (and patches).

    With ``pairs``, each crossing is appended as (edge vertex ids, triangle vertex ids).
    """
    tri = mesh.triangles[mesh.group(name)]
    vtx = mesh.vertices
    used = np.unique(tri)
    size = float(np.ptp(vtx[used], axis=0).max()) if len(used) else 1.0
    eps = rel_eps * max(size, 1.0)
    e = np.concatenate([tri[:, [0, 1]], tri[:, [1, 2]], tri[:, [2, 0]]])
    e = np.unique(np.sort(e, axis=1), axis=0)
    A, B, C = vtx[tri[:, 0]], vtx[tri[:, 1]], vtx[tri[:, 2]]
    N = np.cross(B - A, C - A)
    nn = np.linalg.norm(N, axis=1)
    ok = nn > 0
    N[ok] /= nn[ok, None]
    lo = np.minimum(np.minimum(A, B), C) - eps
    hi = np.maximum(np.maximum(A, B), C) + eps
    count = 0
    for k in range(0, len(e), 256):
        ee = e[k : k + 256]
        P0, P1 = vtx[ee[:, 0]], vtx[ee[:, 1]]
        elo, ehi = np.minimum(P0, P1), np.maximum(P0, P1)
        cand = np.all((elo[:, None, :] <= hi[None]) & (ehi[:, None, :] >= lo[None]), axis=2)
        shares = (ee[:, None, 0:1] == tri[None, :, :]).any(axis=2) | (
            ee[:, None, 1:2] == tri[None, :, :]
        ).any(axis=2)
        cand &= ~shares & ok[None, :]
        ei, ti = np.nonzero(cand)
        if not len(ei):
            continue
        d0 = np.einsum("ij,ij->i", P0[ei] - A[ti], N[ti])
        d1 = np.einsum("ij,ij->i", P1[ei] - A[ti], N[ti])
        cross = (d0 * d1 < 0) & (np.abs(d0) > eps) & (np.abs(d1) > eps)
        if not np.any(cross):
            continue
        ei, ti, d0, d1 = ei[cross], ti[cross], d0[cross], d1[cross]
        X = P0[ei] + (d0 / (d0 - d1))[:, None] * (P1[ei] - P0[ei])
        # X strictly inside the triangle: each sub-triangle's signed area along N, measured
        # as a height above the opposite edge, exceeds eps (signed areas, not normal
        # equations: those lose all precision on the skinny TE-base triangles)
        a_, b_, c_, n_ = A[ti], B[ti], C[ti], N[ti]

        def height(p, q, r):  # signed distance of r from the line pq, within the plane
            return np.einsum("ij,ij->i", np.cross(q - p, r - p), n_) / np.linalg.norm(q - p, axis=1)

        hit = (height(b_, c_, X) > eps) & (height(c_, a_, X) > eps) & (height(a_, b_, X) > eps)
        count += int(np.sum(hit))
        if pairs is not None:
            pairs += [(tuple(ee[a]), tuple(tri[b])) for a, b in zip(ei[hit], ti[hit], strict=True)]
    return count


def step_folds(rings: np.ndarray, normal: np.ndarray, i1: int, i2: int) -> tuple[int, float]:
    """Folded quads of the planar step strip between ring ``i1`` (C₁) and ``i2`` (C₂).

    A quad (C₁ᵢ, C₂ᵢ, C₂ᵢ₊₁, C₁ᵢ₊₁) is folded when its two triangles have opposite signed
    areas along the plane normal (they overlap). Returns (count, overlapped area in m²).
    """
    c1, c2 = rings[i1], rings[i2]
    t1 = np.cross(c2[:-1] - c1[:-1], c2[1:] - c1[:-1]) @ normal
    t2 = np.cross(c2[1:] - c1[:-1], c1[1:] - c1[:-1]) @ normal
    # round-off floor: triangles where C1 and C2 coincide (e.g. at the LE) have |area| ~ 1e-17
    # of either sign; only triangles above 1e-9 of the largest strip triangle count
    floor = 1e-9 * max(float(np.max(np.abs(t1))), float(np.max(np.abs(t2))), 1e-300)
    fold = (t1 * t2 < 0) & (np.abs(t1) > floor) & (np.abs(t2) > floor)
    return int(np.sum(fold)), float(np.sum(np.minimum(np.abs(t1), np.abs(t2))[fold]) / 2)


def step_te_crossings(rings: np.ndarray, normal: np.ndarray, i1: int, i2: int) -> int:
    """Strip edges (C₁ᵢC₂ᵢ and the diagonals C₁ᵢC₂ᵢ₊₁) that properly cross a TE closure
    segment (U₁L₁ or U₂L₂) in the mitre plane: the strip then overlaps the step's TE
    triangles (a coplanar overlap, which the transversal test cannot see)."""
    c1, c2 = rings[i1], rings[i2]
    e1 = normal / np.linalg.norm(normal)
    a1 = np.cross(e1, [1.0, 0.0, 0.0] if abs(e1[0]) < 0.9 else [0.0, 1.0, 0.0])
    a1 /= np.linalg.norm(a1)
    a2 = np.cross(e1, a1)

    def xy(p):
        return np.stack([p @ a1, p @ a2], axis=-1)

    P = np.concatenate([xy(c1[1:-1]), xy(c1[:-1])])
    Q = np.concatenate([xy(c2[1:-1]), xy(c2[1:])])
    size = float(np.ptp(np.concatenate([xy(c1), xy(c2)]), axis=0).max())
    eps = 1e-9 * max(size, 1e-300)
    count = 0
    for u, lo in ((c1[0], c1[-1]), (c2[0], c2[-1])):
        A, B = xy(u), xy(lo)

        def side(p, q, r):
            return (q[..., 0] - p[..., 0]) * (r[..., 1] - p[..., 1]) - (q[..., 1] - p[..., 1]) * (
                r[..., 0] - p[..., 0]
            )

        lab = max(float(np.linalg.norm(B - A)), 1e-300)
        s1, s2 = side(A, B, P) / lab, side(A, B, Q) / lab
        lpq = np.maximum(np.linalg.norm(Q - P, axis=1), 1e-300)
        s3, s4 = side(P, Q, A) / lpq, side(P, Q, B) / lpq
        hit = (s1 * s2 < 0) & (np.abs(s1) > eps) & (np.abs(s2) > eps)
        hit &= (s3 * s4 < 0) & (np.abs(s3) > eps) & (np.abs(s4) > eps)
        count += int(np.sum(hit))
    return count


# ------------------------------------------------------------------------- surface checks
def _ring_t(n: int) -> np.ndarray:
    """Oracle chordwise parameter of each Selig ring position (cosine stations, x = sin²β/2)."""
    return math.pi * np.arange(2 * n + 1) / n


def validity(secs, sym: bool, s: MeshSettings | None = None, dense: int = DENSE) -> dict:
    """Independent validity metrics of the lofted wing ``secs`` (single wing named "w")."""
    s = s or MeshSettings()
    ac = V._model(secs, sym)
    m = build_mesh(ac, s)
    comp = next(c for c in m.components if c.name == "w")
    p = component_properties(m, ac)[0]
    out: dict = {
        "watertight": bool(p.topology.watertight),
        "volume": p.volume,
        "closed": comp.closed,
        "tags": dict(comp.tags),
        "warnings": list(m.warnings),
    }
    out["self_intersections"] = self_intersections(m, "w")
    panels, joints, rop = V._wing_spec(secs, sym)
    per = s.spanwise_subdivisions + 1
    rings = m.sections[0].rings
    if rop:
        rings = rings[len(panels) * per - 1 :]
    n = s.airfoil_intervals
    tp = _ring_t(n)
    on = beyond = dense_g = 0.0
    out_of_range = 0
    invalid = set(comp.tags.get("mitre_invalid", ()))
    folds = te_cross = 0
    fold_area = 0.0
    for i, pa in enumerate(panels):
        rr = rings[i * per : (i + 1) * per]
        planes = {}
        for end, k in (("lo", i), ("hi", i + 1)):
            if k in joints and k not in invalid:
                o, nrm = joints[k]
                planes[end] = (o, V._oriented(pa, nrm, end))
        # oracle trimmed range of each generator
        a = np.zeros(len(tp))
        b = np.ones(len(tp))
        for end, (o, nrm) in planes.items():
            u_end = 0.0 if end == "lo" else 1.0
            for j, t in enumerate(tp):
                try:
                    u = V._crossing(pa, t, o, nrm, u_end)
                except RuntimeError:
                    u = math.nan
                (a if end == "lo" else b)[j] = u
        # every station point on the oracle surface, inside [a, b]
        ds = pa.dle @ pa.s
        for j, t in enumerate(tp):
            pts = rr[:, j, :]
            u = (pts - pa.le0) @ pa.s / ds
            r = pa.eval(np.full(len(u), t), u)[0]
            on = max(on, float(np.max(np.linalg.norm(r - pts, axis=1))))
            tol_u = 1e-9 / max(abs(ds), 1e-300)
            out_of_range += int(np.sum((u < a[j] - tol_u) | (u > b[j] + tol_u)))
            if planes and dense:
                uu = np.linspace(a[j], b[j], dense)
                rd = pa.eval(np.full(dense, t), uu)[0]
                for o, nrm in planes.values():
                    dense_g = max(dense_g, float(np.max((rd - o) @ nrm)))
        for o, nrm in planes.values():
            beyond = max(beyond, float(np.max((rr - o) @ nrm)))
    # step faces between consecutive panels (non-symmetric layout: ring per - 1 and per)
    for k in range(1, len(panels)):
        if k in joints and k not in invalid:
            i1, i2 = k * per - 1, k * per
            c, ar = step_folds(rings, joints[k][1], i1, i2)
            folds += c
            fold_area += ar
            te_cross += step_te_crossings(rings, joints[k][1], i1, i2)
    out.update(on_surface=on, out_of_range=out_of_range, dense_g=dense_g, beyond=beyond)
    out.update(step_folds=folds, step_fold_area=fold_area * (2.0 if sym else 1.0))
    out["step_te_crossings"] = te_cross
    out["rings"] = V._ring_checks(ac, secs, sym, s)
    return out


def invalid_reasons(v: dict) -> list[str]:
    """Which independent checks the shell fails (empty: valid)."""
    bad = []
    if not v["watertight"]:
        bad.append("not watertight")
    if v["volume"] is not None and not v["volume"] > 0:
        bad.append("volume <= 0")
    if v["self_intersections"]:
        bad.append(f"{v['self_intersections']} self-intersections")
    if not v["on_surface"] <= TOL_ON:
        bad.append(f"off surface {v['on_surface']:.2e}")
    if v["out_of_range"]:
        bad.append(f"{v['out_of_range']} points outside the oracle range")
    if not v["dense_g"] <= TOL_ON:
        bad.append(f"dense g {v['dense_g']:.2e}")
    rc = v["rings"]
    if not (rc["G2"] <= 1e-9 and rc["G3"] <= 1e-9 and rc["G4"] >= -1e-12):
        bad.append(f"rings {rc}")
    return bad


# ----------------------------------------------------------------------------- step faces
def _step_curves(panels, joints, k):
    p1, p2 = panels[k - 1], panels[k]
    o, n = joints[k]
    n1, n2 = V._oriented(p1, n, "hi"), V._oriented(p2, n, "lo")

    def ab(t: float) -> tuple[float, float]:
        u1, u2 = V._crossing(p1, t, o, n1, 1.0), V._crossing(p2, t, o, n2, 0.0)
        C1, C1t = V._pt_and_dt(p1, t, u1, {"hi": (o, n1)}, "hi")
        C2, C2t = V._pt_and_dt(p2, t, u2, {"lo": (o, n2)}, "lo")
        D = C2 - C1
        return float(np.cross(C1t, D) @ n), float(np.cross(C2t - C1t, D) @ n)

    def te() -> float:
        L1 = p1.eval(2 * math.pi, V._crossing(p1, 2 * math.pi, o, n1, 1.0))[0]
        U1 = p1.eval(0.0, V._crossing(p1, 0.0, o, n1, 1.0))[0]
        L2 = p2.eval(2 * math.pi, V._crossing(p2, 2 * math.pi, o, n2, 0.0))[0]
        U2 = p2.eval(0.0, V._crossing(p2, 0.0, o, n2, 0.0))[0]
        return sum(
            0.5 * float(np.linalg.norm(np.cross(q[1] - q[0], q[2] - q[0])))
            for q in ((L1, U1, U2), (L1, U2, L2))
        )

    return ab, te


def _inner(al: float, be: float) -> float:
    """∫₀¹ |α + β s| ds, exact."""
    if be != 0.0 and 0.0 < -al / be < 1.0:
        return (al * al + (al + be) ** 2) / (2.0 * abs(be))
    return abs(al + 0.5 * be)


def step_face_areas(secs, sym: bool, k: int = 1, order: int = 48, scan: int = 2000) -> dict:
    """Step-face area at joint ``k``: ruled and triangulated limits, plus the TE closure.

    The outer integral is split at the airfoil breaks of both panels and at every root of α
    and α + β (kinks of the integrands), so Gauss–Legendre converges exponentially on each
    piece. The value is for one side of the wing (×2 is applied for symmetric wings by the
    caller when comparing totals).
    """
    panels, joints, _ = V._wing_spec(secs, sym)
    ab, te = _step_curves(panels, joints, k)
    brk = {0.0, math.pi, 2 * math.pi}
    for pa in (panels[k - 1], panels[k]):
        for f in (pa.f0, pa.f1):
            mm, pp = int(f[0]) / 100, int(f[1]) / 10
            if mm > 0:
                bp = math.acos(1 - 2 * pp)
                brk |= {math.pi - bp, math.pi + bp}
    brk = sorted(brk)
    pieces = []
    for ta, tb in itertools.pairwise(brk):
        ts = np.linspace(ta, tb, scan + 1)[1:-1]
        vals = np.array([ab(t) for t in ts])
        cuts = {ta, tb}
        for which in (0, 1):
            col = vals[:, 0] if which == 0 else vals[:, 0] + vals[:, 1]
            for j in np.nonzero(col[:-1] * col[1:] < 0)[0]:
                fn = (lambda t: ab(t)[0]) if which == 0 else (lambda t: sum(ab(t)))
                cuts.add(brentq(fn, ts[j], ts[j + 1], xtol=1e-15))
        c = sorted(cuts)
        pieces += list(itertools.pairwise(c))
    x, w = leggauss(order)
    ruled = tri = fold_t = 0.0
    for a, b in pieces:
        for t, wt in zip(0.5 * (b - a) * x + 0.5 * (a + b), 0.5 * (b - a) * w, strict=True):
            al, be = ab(t)
            ruled += wt * _inner(al, be)
            tri += wt * 0.5 * (abs(al) + abs(al + be))
            fold_t += wt * float(al * (al + be) < 0)
    return {"ruled": ruled, "triangulated": tri, "te": te(), "fold_t": fold_t}


def exposed_step_area(secs, sym: bool, k: int = 1, n_curve: int = 2000, grid: int = 2000) -> float:
    """Exposed area |D₁ △ D₂| of the joint plane at joint ``k`` (one side of the wing).

    D₁, D₂: the regions bounded by the crossing loops C₁, C₂ (closed by the TE segment), from
    the r3 oracle's exact panels and crossings. The union of the two trimmed panel solids
    touches the plane exactly on D₁ ∪ D₂ and is exposed there only where one of them is, so
    this is the wetted area the step face stands for. Rasterised with point-in-polygon on a
    ``grid²`` lattice (matplotlib.path); on A4 it agrees with an exact polygon boolean
    (shapely, run outside the project environment, §13.3) to 4e-6 m² at 3000².
    """
    from matplotlib.path import Path as MPath

    panels, joints, _ = V._wing_spec(secs, sym)
    p1, p2 = panels[k - 1], panels[k]
    o, n = joints[k]
    n1, n2 = V._oriented(p1, n, "hi"), V._oriented(p2, n, "lo")
    ts = np.linspace(0, 2 * math.pi, n_curve + 1)
    C1 = np.array([p1.eval(t, V._crossing(p1, t, o, n1, 1.0))[0] for t in ts])
    C2 = np.array([p2.eval(t, V._crossing(p2, t, o, n2, 0.0))[0] for t in ts])
    e = n / np.linalg.norm(n)
    a1 = np.cross(e, [1.0, 0.0, 0.0])
    a1 /= np.linalg.norm(a1)
    a2 = np.cross(e, a1)
    P1 = np.c_[(C1 - o) @ a1, (C1 - o) @ a2]
    P2 = np.c_[(C2 - o) @ a1, (C2 - o) @ a2]
    lo, hi = np.minimum(P1.min(0), P2.min(0)), np.maximum(P1.max(0), P2.max(0))
    xs, ys = np.linspace(lo[0], hi[0], grid), np.linspace(lo[1], hi[1], grid)
    X, Y = np.meshgrid(xs, ys)
    pts = np.c_[X.ravel(), Y.ravel()]
    in1, in2 = MPath(P1).contains_points(pts), MPath(P2).contains_points(pts)
    return float(np.sum(in1 ^ in2)) * (xs[1] - xs[0]) * (ys[1] - ys[0])


def mesh_step_area(rings: np.ndarray, i1: int, i2: int) -> float:
    """Area of the mesh's step face between ring ``i1`` (C₁) and ``i2`` (C₂): the strip quads
    as two triangles each, and the two TE closure triangles, as the loft builds them."""
    c1, c2 = rings[i1], rings[i2]
    tri = [(c1[:-1], c2[:-1], c2[1:]), (c1[:-1], c2[1:], c1[1:])]
    a = sum(0.5 * float(np.sum(np.linalg.norm(np.cross(q - p, r - p), axis=1))) for p, q, r in tri)
    for p, q, r in ((c1[-1], c1[0], c2[0]), (c1[-1], c2[0], c2[-1])):
        a += 0.5 * float(np.linalg.norm(np.cross(q - p, r - p)))
    return a
