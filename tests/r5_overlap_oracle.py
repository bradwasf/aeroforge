"""Exact rational oracle for the AVL writer's overlap detection (round-5 re-check, §20.1 R5-3).

Written independently of ``aeroforge.solvers.aero.avl``: it shares only the *definition* stated
in the docstrings of ``_pair_separation`` and ``surface_overlaps``, not the code.

* Coordinates are converted to ``Fraction`` exactly (every float is a dyadic rational).
* Panel B is projected orthogonally on panel A's plane with rational arithmetic
  (p − ((p − a0)·n_a / n_a·n_a) n_a), so the projection is exact.
* Clipping is by half-planes inside A's plane, in 3-D: a point p is on the inner side of the
  directed edge a → a + e of a polygon oriented positively about n_a when
  (e × (p − a))·n_a ≥ t |e| |n_a|, t being the inset distance. The irrational factor |e| |n_a|
  (and t, which contains a largest edge length) is evaluated with ``decimal`` at 60 digits and
  converted to ``Fraction``; everything else is exact. Results are exact up to ties within
  ~1e-55 relative.
* Separation of a point v of A's plane from B's sheet: |n_b·(v − b0)| / |n_b| (distance to B's
  plane), largest over the vertices of the un-inset common polygon.
* Near-parallel: (n_a·n_b)² ≥ cos²30° (n_a·n_a)(n_b·n_b) with cos²30° = 3/4 exactly.

This module is a helper, not a test file (its name matches no pytest pattern).
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass
from decimal import Decimal, localcontext
from fractions import Fraction as F

EDGE_TOL_REL = F(1, 10**6)  # stated tolerance: 1e-6 × the panel's largest edge
COINCIDENT_REL = F(1, 10**13)
NEAR_REL = F(1, 10)
UNCORED_REL = F(1, 10**3)
COS2_PAR = F(3, 4)  # cos²(30°)


def _sqrt(q: F) -> F:
    if q == 0:
        return F(0)
    with localcontext() as ctx:
        ctx.prec = 60
        r = (Decimal(q.numerator) / Decimal(q.denominator)).sqrt()
    return F(r)


def V(p):
    return tuple(F(float(c)) for c in p)


def sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def add(a, b):
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def mul(a, s):
    return (a[0] * s, a[1] * s, a[2] * s)


def dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def normal(q):
    """Unnormalised normal of a planar quad (diagonal cross product)."""
    return cross(sub(q[2], q[0]), sub(q[3], q[1]))


def signed_area2(poly, n):
    """2 × area of a polygon in a plane with normal n, times |n| (sign: orientation about n)."""
    s = (F(0), F(0), F(0))
    for p, q in zip(poly, poly[1:] + poly[:1], strict=True):
        s = add(s, cross(p, q))
    return dot(s, n)


def largest_edge(q):
    return max(_sqrt(dot(sub(q[(i + 1) % 4], q[i]), sub(q[(i + 1) % 4], q[i]))) for i in range(4))


def clip(subject, clipper, n, nn_sqrt, inset):
    """``subject`` clipped by convex ``clipper`` (both in the plane with normal n, clipper
    positively oriented about n), clipper edges moved inward by ``inset`` [m]."""
    out = list(subject)
    m = len(clipper)
    for i in range(m):
        a, b = clipper[i], clipper[(i + 1) % m]
        e = sub(b, a)
        off = inset * _sqrt(dot(e, e)) * nn_sqrt if inset else F(0)
        if not out:
            break
        inp, out = out, []

        def side(p, a=a, e=e, off=off):
            return dot(cross(e, sub(p, a)), n) - off

        for j in range(len(inp)):
            p, q = inp[j], inp[(j + 1) % len(inp)]
            sp, sq = side(p), side(q)
            if sp >= 0:
                out.append(p)
            if (sp >= 0) != (sq >= 0):
                out.append(add(p, mul(sub(q, p), sp / (sp - sq))))
    return out


@dataclass
class PairResult:
    strict: bool
    sep: float  # inf when no common area
    area: float
    tie: bool  # strict verdict changes when the insets move by ±1e-9 relative


def pair(qa, qb, *, tie_check: bool = True) -> PairResult:
    """Oracle for one panel pair: B projected on A's plane (the stated definition)."""
    qa, qb = [V(p) for p in qa], [V(p) for p in qb]
    na, nb = normal(qa), normal(qb)
    nna = dot(na, na)
    if nna == 0 or dot(nb, nb) == 0:
        return PairResult(False, float("inf"), 0.0, False)
    a0 = qa[0]
    pb = [sub(p, mul(na, dot(sub(p, a0), na) / nna)) for p in qb]
    ca = qa if signed_area2(qa, na) > 0 else qa[::-1]
    cb = pb if signed_area2(pb, na) > 0 else pb[::-1]
    nn_sqrt = _sqrt(nna)
    poly = clip(cb, ca, na, nn_sqrt, F(0))
    if len(poly) < 3 or signed_area2(poly, na) <= 0:
        return PairResult(False, float("inf"), 0.0, False)
    area = float(signed_area2(poly, na) / 2 / nn_sqrt)
    nbb = dot(nb, nb)
    sep2 = max(dot(nb, sub(v, qb[0])) ** 2 / nbb for v in poly)
    sep = float(_sqrt(sep2))
    ta, tb = EDGE_TOL_REL * largest_edge(qa), EDGE_TOL_REL * largest_edge(qb)

    def strict_at(k):
        core = clip(clip(cb, ca, na, nn_sqrt, ta * k), cb, na, nn_sqrt, tb * k)
        return len(core) >= 3 and signed_area2(core, na) > 0

    s = strict_at(F(1))
    tie = tie_check and (strict_at(F(1) - F(1, 10**9)) != strict_at(F(1) + F(1, 10**9)))
    return PairResult(s, sep, area, tie)


def near_parallel(qa, qb) -> bool:
    na, nb = normal([V(p) for p in qa]), normal([V(p) for p in qb])
    return dot(na, nb) ** 2 >= COS2_PAR * dot(na, na) * dot(nb, nb)


def quads(sections, duplicate):
    """Section-to-section panels LE_i, TE_i, TE_i+1, LE_i+1 (chord along +x), both halves."""
    out = []
    for sgn in ((1.0, -1.0) if duplicate else (1.0,)):
        pts = [((le[0], sgn * le[1], le[2]), (le[0] + c, sgn * le[1], le[2]))
               for le, c in sections]
        for (l0, t0), (l1, t1) in itertools.pairwise(pts):
            out.append((l0, t0, t1, l1))
    return out


@dataclass
class Verdict:
    raises: bool
    near: dict  # (a, b) → (d, uncored)
    ties: int


def overlaps(surfs, components=None) -> Verdict:
    """Oracle for ``surface_overlaps`` over **all** panel pairs (no prefilter).

    ``surfs``: list of (id, sections [(le, chord), ...], duplicate)."""
    near, ties = {}, 0
    for (wa, sa, da), (wb, sb, db) in itertools.combinations(surfs, 2):
        c = max(max(ch for _, ch in sa), max(ch for _, ch in sb))
        d = float("inf")
        for qa in quads(sa, da):
            for qb in quads(sb, db):
                if not near_parallel(qa, qb):
                    continue
                r = pair(qa, qb)
                ties += r.tie
                if r.strict:
                    d = min(d, r.sep)
        if d == float("inf"):
            continue
        if d <= float(COINCIDENT_REL) * c:
            return Verdict(True, near, ties)
        same = components is not None and components.get(wa) == components.get(wb)
        if d < float(NEAR_REL) * c:
            near[(wa, wb)] = (d, d <= float(UNCORED_REL) * c or same)
    return Verdict(False, near, ties)
