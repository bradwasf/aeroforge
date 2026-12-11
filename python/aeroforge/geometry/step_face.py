"""Exposed step face of a mitre joint (verification R4-G2).

At a trimmed joint the inboard panel ends on the closed outline ``A`` (ring C₁) and the
outboard panel starts on ``B`` (ring C₂), both in the joint plane. The solid of the inboard
panel touches the plane on the region ``D_A`` bounded by ``A`` (closed by the trailing-edge
base), the outboard one on ``D_B``. The union of the two is exposed in the plane exactly on the
symmetric difference ``D_A △ D_B``, which is therefore the step face. (The ruled strip
``A(t) → B(t)`` between equal ring positions covers ``D_A ∩ D_B`` too, and can fold; its area
is not the wetted area.)

:func:`step_face` computes ``D_A △ D_B`` as an exact polygon boolean of the two ring polygons:
the planar arrangement of their edges (crossings and touching vertices inserted), its faces by
a half-edge walk, each face classified as inside or outside ``A`` and ``B`` from the orientation
of its own boundary edges (a point-in-polygon test only for a face that has no edge of one of
the outlines), and the faces in exactly one of them triangulated by ear clipping. The result is
checked: the faces inside ``A`` must add up to the area of ``A``, those inside ``B`` to the area
of ``B``, the triangles of each face to the face, and no two arrangement edges may cross; any
inconsistency raises :class:`StepFaceError` (the caller then keeps the strip and leaves the
area unquantified).

Orientation (:func:`orient_like_strip`): the strip's triangles add up to the vector area
``S(A) − S(B)`` (``S``: the vector area of a ring in ring order), so the region in ``A`` only is
oriented along ``S(A)`` and the region in ``B`` only against ``S(B)``. Their vector areas then add
up to ``|D_A − D_B| − |D_B − D_A| = S(A) − S(B)`` (set differences) as well: the enclosed volume is unchanged, and each
outline edge is traversed in the same direction as by the strip triangle it replaces, so the
face joins the skin consistently. A ring edge carrying crossings or touching vertices is split
there in the adjacent skin triangle (``splits``), so the mesh stays watertight.
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass, field

import numpy as np

__all__ = ["StepFace", "StepFaceError", "orient_like_strip", "step_face"]


class StepFaceError(ValueError):
    """The exposed step face could not be computed consistently (see the message)."""


@dataclass(frozen=True)
class StepFace:
    """Triangulated ``D_A △ D_B`` in local vertex ids.

    Ids ``[0, R)`` are the points of ring ``A``, ``[R, 2R)`` those of ``B``, ``2R + i`` the new
    point ``points[i]`` (a crossing of the two outlines).
    """

    points: np.ndarray  # (m, 3)
    triangles: np.ndarray  # (t, 3), counter-clockwise in the face's own 2-D basis
    in_a: np.ndarray  # (t,) bool: True = the triangle is in A only, False = in B only
    splits: dict[tuple[int, int], list[int]] = field(default_factory=dict)
    """Ring edge ``(u, v)`` (ids after ``alias``) → the ids inserted on it, ordered from u to v."""
    alias: dict[int, int] = field(default_factory=dict)
    """Ring point → the coincident point that replaces it (within the merge tolerance)."""
    area: float = 0.0
    """``|D_A △ D_B|`` (m²) of the arrangement."""


def _orient2(p: np.ndarray, q: np.ndarray, r: np.ndarray) -> np.ndarray:
    """Twice the signed area of (p, q, r) (broadcasting over leading axes)."""
    return (q[..., 0] - p[..., 0]) * (r[..., 1] - p[..., 1]) - (q[..., 1] - p[..., 1]) * (
        r[..., 0] - p[..., 0]
    )


def _shoelace(p: np.ndarray) -> float:
    return 0.5 * float(np.sum(p[:, 0] * np.roll(p[:, 1], -1) - np.roll(p[:, 0], -1) * p[:, 1]))


def _inside(poly: np.ndarray, x: np.ndarray) -> bool:
    """Even–odd point-in-polygon test of point ``x`` (closed polygon ``poly``)."""
    a, b = poly, np.roll(poly, -1, axis=0)
    straddle = (a[:, 1] > x[1]) != (b[:, 1] > x[1])
    with np.errstate(divide="ignore", invalid="ignore"):
        xc = a[:, 0] + (x[1] - a[:, 1]) * (b[:, 0] - a[:, 0]) / (b[:, 1] - a[:, 1])
    return bool(np.sum(straddle & (xc > x[0])) % 2)


class _Union:
    def __init__(self, n: int) -> None:
        self.p = list(range(n))

    def find(self, i: int) -> int:
        while self.p[i] != i:
            self.p[i] = self.p[self.p[i]]
            i = self.p[i]
        return i

    def join(self, i: int, j: int) -> None:
        a, b = self.find(i), self.find(j)
        if a != b:
            self.p[max(a, b)] = min(a, b)  # the smaller id (ring A first) represents the group


def _ear_clip(ids: list[int], xy: np.ndarray, eps: float) -> list[tuple[int, int, int]]:
    """Triangulate a counter-clockwise weakly simple polygon (vertex ids into ``xy``).

    An ear is a strictly convex corner whose triangle contains no other polygon vertex (closed
    test; vertices at the position of a corner, i.e. pinch points, excepted). Each pass clips
    every ear that is not next to another clipped ear (the remaining ears stay ears). A
    remainder without an ear must have negligible area; it is closed by a fan.
    """
    poly = list(ids)
    out: list[tuple[int, int, int]] = []
    while len(poly) > 3:
        m = len(poly)
        P = xy[poly]
        prv, nxt = np.roll(P, 1, axis=0), np.roll(P, -1, axis=0)
        convex = _orient2(prv, P, nxt) > eps
        cand = np.nonzero(convex)[0]
        ear = np.zeros(m, bool)
        if len(cand):
            a, b, c = prv[cand][:, None], P[cand][:, None], nxt[cand][:, None]
            V = P[None]
            inside = (
                (_orient2(a, b, V) >= -eps)
                & (_orient2(b, c, V) >= -eps)
                & (_orient2(c, a, V) >= -eps)
            )
            pid = np.asarray(poly)
            corner = np.stack([np.roll(pid, 1)[cand], pid[cand], np.roll(pid, -1)[cand]], 1)
            inside &= ~(pid[None, :, None] == corner[:, None, :]).any(axis=2)
            ear[cand] = ~inside.any(axis=1)
        if not ear.any():
            if abs(_shoelace(P)) > eps * m:
                raise StepFaceError("ear clipping found no ear on a face of non-negligible area")
            out += [(poly[0], poly[i], poly[i + 1]) for i in range(1, m - 1)]
            return out
        take = np.zeros(m, bool)
        for i in np.nonzero(ear)[0]:
            if not take[(i - 1) % m] and not (i == m - 1 and take[0]):
                take[i] = True
        for i in np.nonzero(take)[0]:
            out.append((poly[(i - 1) % m], poly[i], poly[(i + 1) % m]))
        poly = [v for i, v in enumerate(poly) if not take[i]]
    if len(poly) == 3:
        out.append((poly[0], poly[1], poly[2]))
    return out


def step_face(A: np.ndarray, B: np.ndarray, merge_tol: float) -> StepFace:
    """The exposed step face ``D_A △ D_B`` between rings ``A`` and ``B`` (module docstring).

    ``A``, ``B``: (R, 3) closed outlines (edge R−1 → 0 included) in one plane, at the same
    joint. ``merge_tol`` (m): points closer than this are one point, and a point closer than
    this to an edge lies on it. Raises :class:`StepFaceError` when the result is inconsistent.
    """
    A = np.asarray(A, float)
    B = np.asarray(B, float)
    R = len(A)
    P3 = np.vstack([A, B])
    o = P3.mean(axis=0)
    diam = float(np.linalg.norm(np.ptp(P3, axis=0)))
    empty = StepFace(np.zeros((0, 3)), np.zeros((0, 3), np.int64), np.zeros(0, bool))
    if diam <= merge_tol:
        return empty
    _, _, vt = np.linalg.svd(P3 - o, full_matrices=False)
    nrm = vt[2]
    off_plane = float(np.max(np.abs((P3 - o) @ nrm)))
    if off_plane > 1e-6 * diam:
        raise StepFaceError(f"the two outlines are not in one plane ({off_plane:.1e} m)")
    # 2-D basis fixed by the outlines, not by the SVD's signs (mirror images of the input get
    # identical coordinates, so a mirrored wing gets the mirrored triangulation): the first
    # axis points toward ring point 0, the second makes A run counter-clockwise
    e1 = vt[0] if float((A[0] - o) @ vt[0]) >= 0.0 else -vt[0]
    basis = np.stack([e1, np.cross(nrm, e1)])
    xy = (P3 - o) @ basis.T  # (2R, 2)
    if _shoelace(xy[:R]) < 0.0:
        basis[1] = -basis[1]
        xy[:, 1] = -xy[:, 1]
    sa, sb = _shoelace(xy[:R]), _shoelace(xy[R:])
    area_tol = 1e-12 * diam * diam
    if sa * sb < 0.0 and min(abs(sa), abs(sb)) > area_tol:
        raise StepFaceError("the two outlines run in opposite directions")

    # merge coincident ring points
    uf = _Union(2 * R)
    d = np.linalg.norm(xy[:, None] - xy[None], axis=2)
    for i, j in zip(*np.nonzero(np.triu(d <= merge_tol, 1)), strict=True):
        uf.join(int(i), int(j))
    rep = np.array([uf.find(i) for i in range(2 * R)])

    # ring edges: (start, end) ids, polygon (0 = A, 1 = B)
    k = np.arange(R)
    es = np.r_[k, R + k]
    ee = np.r_[(k + 1) % R, R + (k + 1) % R]
    poly_of = np.r_[np.zeros(R, int), np.ones(R, int)]
    p0, p1 = xy[es], xy[ee]
    seg = p1 - p0
    ln = np.linalg.norm(seg, axis=1)
    live = rep[es] != rep[ee]

    # points on edges: (edge, parameter, point id); touching ring points first
    on_edge: list[list[tuple[float, int]]] = [[] for _ in range(2 * R)]
    with np.errstate(divide="ignore", invalid="ignore"):
        t = np.einsum("evc,ec->ev", xy[None] - p0[:, None], seg) / (ln * ln)[:, None]
        dist = np.abs(_orient2(p0[:, None], p1[:, None], xy[None])) / ln[:, None]
    touch = (
        live[:, None]
        & (dist <= merge_tol)
        & (t * ln[:, None] > merge_tol)
        & ((1.0 - t) * ln[:, None] > merge_tol)
    )
    touch &= (rep[None, :] != rep[es][:, None]) & (rep[None, :] != rep[ee][:, None])
    for e, v in zip(*np.nonzero(touch), strict=True):
        on_edge[e].append((float(t[e, v]), int(rep[v])))

    # proper crossings between an A edge and a B edge (end points strictly on opposite sides
    # of the other edge's line); a crossing within the merge tolerance of a point is merged
    # with it below, so a near-touching pair becomes a touching point on the other edge
    ia, ib = np.nonzero(live[:R, None] & live[None, R:])
    ib = ib + R
    shared = (rep[es[ia]] == rep[es[ib]]) | (rep[es[ia]] == rep[ee[ib]])
    shared |= (rep[ee[ia]] == rep[es[ib]]) | (rep[ee[ia]] == rep[ee[ib]])
    ia, ib = ia[~shared], ib[~shared]
    d1 = _orient2(p0[ib], p1[ib], p0[ia]) / ln[ib]
    d2 = _orient2(p0[ib], p1[ib], p1[ia]) / ln[ib]
    d3 = _orient2(p0[ia], p1[ia], p0[ib]) / ln[ia]
    d4 = _orient2(p0[ia], p1[ia], p1[ib]) / ln[ia]
    hit = (d1 * d2 < 0) & (d3 * d4 < 0)
    ia, ib, d1, d2, d3, d4 = ia[hit], ib[hit], d1[hit], d2[hit], d3[hit], d4[hit]
    ta = d1 / (d1 - d2)
    tb = d3 / (d3 - d4)
    X3 = 0.5 * (
        (P3[es[ia]] + ta[:, None] * (P3[ee[ia]] - P3[es[ia]]))
        + (P3[es[ib]] + tb[:, None] * (P3[ee[ib]] - P3[es[ib]]))
    )
    Xy = (X3 - o) @ basis.T
    nx = len(X3)
    # merge crossings with each other and with ring points
    all_xy = np.vstack([xy, Xy])
    uf2 = _Union(2 * R + nx)
    for i in range(2 * R):
        uf2.join(i, int(rep[i]))
    if nx:
        dx = np.linalg.norm(Xy[:, None] - all_xy[None], axis=2)
        for i, j in zip(*np.nonzero(dx <= merge_tol), strict=True):
            if 2 * R + i != j:
                uf2.join(2 * R + int(i), int(j))
    rep2 = np.array([uf2.find(i) for i in range(2 * R + nx)])
    for x in range(nx):
        on_edge[ia[x]].append((float(ta[x]), int(rep2[2 * R + x])))
        on_edge[ib[x]].append((float(tb[x]), int(rep2[2 * R + x])))

    # sub-edges; an edge of both outlines is not on the boundary of D_A △ D_B
    splits: dict[tuple[int, int], list[int]] = {}
    sub: dict[tuple[int, int], list[tuple[int, int, int]]] = {}  # undirected → (poly, u, v)
    for e in range(2 * R):
        u, v = int(rep2[es[e]]), int(rep2[ee[e]])
        if u == v:
            continue
        mids: list[int] = []
        for _, pid in sorted(on_edge[e]):
            if pid not in (u, v) and (not mids or mids[-1] != pid):
                mids.append(pid)
        if len(set(mids)) != len(mids):
            raise StepFaceError("a point lies twice on one outline edge")
        if mids:
            key = (u, v)
            back = (v, u)
            if (key in splits and splits[key] != mids) or (
                back in splits and splits[back] != mids[::-1]
            ):
                raise StepFaceError("coincident outline edges are split differently")
            splits[key] = mids
        chain = [u, *mids, v]
        for a, b in itertools.pairwise(chain):
            sub.setdefault((min(a, b), max(a, b)), []).append((int(poly_of[e]), a, b))
    # an edge of both outlines stays in the arrangement (it can separate D_A ∩ D_B from the
    # outside); it never bounds the step face, the two skins meet there directly
    edges: list[tuple[int, int, int]] = []  # directed in ring order: (poly, u, v)
    for key, lst in sub.items():
        polys = sorted(p for p, _, _ in lst)
        if polys not in ([0], [1], [0, 1]):
            raise StepFaceError(f"outline edge {key} occurs {len(lst)} times in one outline")
        edges += lst

    alias = {i: int(rep2[i]) for i in range(2 * R) if rep2[i] != i}
    used_x = sorted({p for _, a, b in edges for p in (a, b) if p >= 2 * R})
    if all(len(lst) == 2 for lst in sub.values()):
        return StepFace(np.zeros((0, 3)), np.zeros((0, 3), np.int64), np.zeros(0, bool),
                        {k_: v_ for k_, v_ in splits.items()}, alias)  # fmt: skip

    # no two arrangement edges may cross (consistency of the crossings found above)
    E = np.array(sorted({(min(a, b), max(a, b)) for _, a, b in edges}))
    q0, q1 = all_xy[E[:, 0]], all_xy[E[:, 1]]
    i_, j_ = np.triu_indices(len(E), 1)
    disjoint = (E[i_][:, :, None] != E[j_][:, None, :]).all(axis=(1, 2))
    i_, j_ = i_[disjoint], j_[disjoint]
    o1 = _orient2(q0[j_], q1[j_], q0[i_])
    o2 = _orient2(q0[j_], q1[j_], q1[i_])
    o3 = _orient2(q0[i_], q1[i_], q0[j_])
    o4 = _orient2(q0[i_], q1[i_], q1[j_])
    if np.any((o1 * o2 < -(area_tol**2)) & (o3 * o4 < -(area_tol**2))):
        raise StepFaceError("the arrangement of the two outlines is not planar")

    # half-edge faces (face to the left of each half-edge)
    nbr: dict[int, list[int]] = {}
    for a, b in E:
        nbr.setdefault(int(a), []).append(int(b))
        nbr.setdefault(int(b), []).append(int(a))
    order: dict[int, list[int]] = {}
    for a, lst_ in nbr.items():
        ang = [np.arctan2(*(all_xy[b] - all_xy[a])[::-1]) for b in lst_]
        order[a] = [lst_[i] for i in np.argsort(ang)]
    owner: dict[tuple[int, int], list[tuple[int, bool]]] = {}
    for p, a, b in edges:
        owner.setdefault((a, b), []).append((p, True))
        owner.setdefault((b, a), []).append((p, False))
    seen: set[tuple[int, int]] = set()
    faces: list[list[tuple[int, int]]] = []
    for he in owner:
        if he in seen:
            continue
        cyc = []
        h = he
        while h not in seen:
            seen.add(h)
            cyc.append(h)
            a, b = h
            ring = order[b]
            h = (b, ring[(ring.index(a) - 1) % len(ring)])
        if h != he:
            raise StepFaceError("a face walk did not close")
        faces.append(cyc)

    n_outer = sum(1 for cyc in faces if _shoelace(all_xy[[a for a, _ in cyc]]) <= 0.0)
    if n_outer != 1:
        # disjoint or nested outlines (a face would have a hole); C₁ and C₂ of a joint always
        # share the leading-edge point, so their arrangement is connected
        raise StepFaceError("the two outlines do not meet (no common point)")
    signs = (
        np.sign(sa) if abs(sa) > area_tol else np.sign(sb),
        np.sign(sb) if abs(sb) > area_tol else np.sign(sa),
    )
    in_area = [0.0, 0.0]
    tris: list[tuple[int, int, int]] = []
    in_a: list[bool] = []
    exposed = 0.0
    tol = merge_tol * (float(np.sum(ln[:R])) + float(np.sum(ln[R:]))) + area_tol
    for cyc in faces:
        ids = [a for a, _ in cyc]
        farea = _shoelace(all_xy[ids])
        if farea <= 0.0:
            continue  # the outer face (one per connected part of the arrangement)
        verdict: list[set[bool]] = [set(), set()]
        for h in cyc:
            for p, fwd in owner[h]:
                verdict[p].add(bool(fwd == (signs[p] > 0)))
        tri_f: list[tuple[int, int, int]] | None = None
        inside = []
        for p in (0, 1):
            if len(verdict[p]) > 1:
                raise StepFaceError("a face is on both sides of one outline")
            if verdict[p]:
                inside.append(verdict[p].pop())
            else:
                tri_f = tri_f or _ear_clip(ids, all_xy, area_tol)
                big = max(tri_f, key=lambda tr: abs(_orient2(*all_xy[list(tr)])))
                x = all_xy[list(big)].mean(axis=0)
                inside.append(_inside(xy[:R] if p == 0 else xy[R:], x))
        for p in (0, 1):
            if inside[p]:
                in_area[p] += farea
        if inside[0] == inside[1]:
            continue
        if any(len(owner[h]) == 2 for h in cyc):
            raise StepFaceError(
                "the outlines share an edge with the exposed face on both sides (the two skins "
                "and the face would meet on one edge)"
            )
        tri_f = tri_f or _ear_clip(ids, all_xy, area_tol)
        ta_ = np.array(tri_f)
        tarea = 0.5 * _orient2(all_xy[ta_[:, 0]], all_xy[ta_[:, 1]], all_xy[ta_[:, 2]])
        if np.any(tarea < -tol) or abs(float(np.sum(tarea)) - farea) > tol:
            raise StepFaceError("the triangulation of a face does not cover it exactly")
        tris += tri_f
        in_a += [inside[0]] * len(tri_f)
        exposed += farea
    for p, s in ((0, sa), (1, sb)):
        if abs(in_area[p] - abs(s)) > tol:
            raise StepFaceError(
                f"the faces inside outline {'AB'[p]} add up to {in_area[p]:.9g} m², "
                f"not to its area {abs(s):.9g} m²"
            )

    # local ids: ring points keep theirs, crossings become 2R + index into points
    xmap = {x: 2 * R + i for i, x in enumerate(used_x)}

    def loc(i: int) -> int:
        return xmap.get(i, i)

    pts = X3[[x - 2 * R for x in used_x]] if used_x else np.zeros((0, 3))
    T = np.array([[loc(i) for i in tr] for tr in tris], np.int64).reshape(-1, 3)
    sp = {(loc(a), loc(b)): [loc(i) for i in m_] for (a, b), m_ in splits.items()}
    return StepFace(pts, T, np.array(in_a, bool), sp, alias, exposed)


def orient_like_strip(
    pts: np.ndarray, tri: np.ndarray, in_first: np.ndarray, first: np.ndarray, second: np.ndarray
) -> np.ndarray:
    """Orient step triangles as the strip ``first → second`` they replace (module docstring).

    ``pts``: vertex coordinates indexed by ``tri``; ``in_first``: the triangle is in the region
    of the ring ``first`` only (else ``second`` only). Rings in ring order, as in the shell row.
    """
    if not len(tri):
        return tri

    def vec_area(r: np.ndarray) -> np.ndarray:
        return 0.5 * np.sum(np.cross(r, np.roll(r, -1, axis=0)), axis=0)

    s1, s2 = vec_area(first), vec_area(second)
    n = s1 + s2  # both outlines run the same way (checked by step_face)
    p = pts[tri]
    tn = np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]) @ n
    want = np.where(in_first, np.sign(s1 @ n), -np.sign(s2 @ n))
    return np.where((tn * want < 0)[:, None], tri[:, ::-1], tri)
