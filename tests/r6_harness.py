"""Helpers for the round-6 AVL re-check (validation/reports/avl-xfoil-verification.md §22).

Not a test file (its name matches no pytest pattern). Written independently of the fix round:
the overlap decisions here come from the round-5 exact oracle (``r5_overlap_oracle``), which
shares only the stated definition with ``aeroforge.solvers.aero.avl``.

* Geometry is a list of sections ``((x, y, z), chord)``; a wing is ``(sections, mirrored)``.
* ``self_pairs`` / ``cross_pairs``: every strictly overlapping near-parallel panel pair (oracle,
  no prefilter) with its separation and the chords that bound it.
* ``flag_*``: the rule d < 0.1 × scale with the **largest** chord (as implemented) or the
  **local** chord (largest of the four section chords bounding the pair), §22.1 R6-2.
* ``avl_truth``: the §22.1 ground truth (AVL-broken / AVL-converged) at 6 × 12, 12 × 24 and
  24 × 48.
"""

from __future__ import annotations

import contextlib
import itertools
import math
from dataclasses import dataclass, field

import r5_overlap_oracle as orc

from aeroforge.model import load_aircraft
from aeroforge.solvers import execute
from aeroforge.solvers.aero import avl
from aeroforge.solvers.aero._asb import FlightCondition
from aeroforge.solvers.base import SolverError

ADAPTER = avl.AvlAdapter()
LATTICES = ((6, 12), (12, 24), (24, 48))
NEAR = 0.1


# ------------------------------------------------------------------ models
def wing_dict(sections, mirrored=True, role="main_wing"):
    return {"role": role, "symmetric": bool(mirrored),
            "sections": [{"leading_edge": [float(v) for v in le], "chord": float(c),
                          "twist": 0.0, "airfoil": "af"} for le, c in sections]}


def model(wings, S=None, b=None, c=None):
    """``wings``: {id: (sections, mirrored) or (sections, mirrored, role)}."""
    ws = {}
    for k, w in wings.items():
        ws[k] = wing_dict(*w)
    main = next(iter(wings.values()))[0]
    cmax = max(ch for _, ch in main)
    span = 2 * max(abs(le[1]) for le, _ in main) or 1.0
    return load_aircraft({
        "schema_version": 1,
        "meta": {"name": "TEST-ONLY round-6 fixture", "data_status": "test_fixture",
                 "vehicle_class": "other"},
        "geometry": {"wings": ws,
                     "reference": {"area": float(S or span * cmax), "span": float(b or span),
                                   "chord": float(c or cmax),
                                   "moment_reference": [0.25 * cmax, 0.0, 0.0]}},
        "airfoils": {"af": {"naca": "0012"}}})


# ------------------------------------------------------------------ oracle pairs
@dataclass
class Pair:
    sep: float
    chords: tuple  # the four section chords bounding the two panels
    pa: tuple
    pb: tuple


def _quads_with_chords(sections):
    out = []
    for (l0, c0), (l1, c1) in itertools.pairwise(sections):
        q = (tuple(l0), (l0[0] + c0, l0[1], l0[2]), (l1[0] + c1, l1[1], l1[2]), tuple(l1))
        out.append((q, (c0, c1)))
    return out


def _mirror(sections):
    return [((le[0], -le[1], le[2]), c) for le, c in sections]


def self_pairs(sections):
    """Strictly overlapping near-parallel pairs within one surface's written half (oracle)."""
    qs = _quads_with_chords(sections)
    out = []
    for (qa, ca), (qb, cb) in itertools.combinations(qs, 2):
        if not orc.near_parallel(qa, qb):
            continue
        r = orc.pair(qa, qb, tie_check=False)
        if r.strict:
            out.append(Pair(r.sep, ca + cb, qa, qb))
    return out


def cross_pairs(sa, ma, sb, mb):
    """Strictly overlapping near-parallel pairs between two surfaces (both halves)."""
    qa = _quads_with_chords(sa) + (_quads_with_chords(_mirror(sa)) if ma else [])
    qb = _quads_with_chords(sb) + (_quads_with_chords(_mirror(sb)) if mb else [])
    out = []
    for (pa, ca), (pb, cb) in itertools.product(qa, qb):
        if not orc.near_parallel(pa, pb):
            continue
        r = orc.pair(pa, pb, tie_check=False)
        if r.strict:
            out.append(Pair(r.sep, ca + cb, pa, pb))
    return out


def flag_largest(pairs, cmax):
    return bool(pairs) and min(p.sep for p in pairs) < NEAR * cmax


def flag_local(pairs):
    return any(p.sep < NEAR * max(p.chords) for p in pairs)


def flag_local_min(pairs):
    """Sensitivity variant: the smaller of the two panels' largest chords."""
    return any(p.sep < NEAR * min(max(p.chords[:2]), max(p.chords[2:])) for p in pairs)


# ------------------------------------------------------------------ AVL
def _spec(nchord=12, nspan=24, convergence=False, allow=True, alpha=5.0):
    return {"conditions": [FlightCondition(velocity=30.0, alpha=math.radians(alpha), beta=0.0)],
            "convergence": convergence,
            "options": {"nchord": nchord, "nspan": nspan, "allow_uncored_overlap": allow}}


@dataclass
class Truth:
    broken: bool
    why: list = field(default_factory=list)
    cl: list = field(default_factory=list)
    cd: list = field(default_factory=list)
    #: AVL refused a lattice for too few spanwise vortices for the section count (independent
    #: of any overlap): the case is not assessable (§22.3)
    na: bool = False


def avl_truth(ac) -> Truth:
    """§22.1 ground truth: B1–B5 at 6 × 12, 12 × 24, 24 × 48 (study off, opt-in set)."""
    cl, cd, why = [], [], []
    for nc, ns in LATTICES:
        try:
            o = execute(ADAPTER, ac, _spec(nc, ns))
        except SolverError as e:  # SolverInputError is a subclass: also B1
            if "Insufficient number of spanwise vortices" in str(e):
                return Truth(False, [f"NA {nc}x{ns}: too few spanwise vortices"], [], [], True)
            why.append(f"B1 {nc}x{ns}: {type(e).__name__}: {str(e)[:90]}")
            cl.append(math.nan)
            cd.append(math.nan)
            continue
        a, d = float(o.values["CL"][0]), float(o.values["CD"][0])
        if not (math.isfinite(a) and math.isfinite(d)):
            why.append(f"B1 {nc}x{ns}: non-finite")
        cl.append(a)
        cd.append(d)
    if not why:
        if min(cl) <= 0:
            why.append("B2 CL<=0")
        if min(cd) <= 0:
            why.append("B3 CD<=0")
        if abs(cl[2] - cl[1]) > 0.02 * abs(cl[2]) or abs(cl[1] - cl[0]) > 0.05 * abs(cl[2]):
            why.append(f"B4 CL steps {abs(cl[1] - cl[0]) / abs(cl[2]):.3g}/"
                       f"{abs(cl[2] - cl[1]) / abs(cl[2]):.3g}")
        if abs(cd[2] - cd[1]) > 0.10 * cd[2]:
            why.append(f"B5 CD step {abs(cd[2] - cd[1]) / cd[2]:.3g}")
    return Truth(bool(why), why, cl, cd)


def adapter_flag(ac, run=False):
    """What the adapter reports with default settings: 'raise' (translation), 'near' (flag),
    'run-raise' (SolverError at run time, study on, no opt-in) or ''."""
    try:
        g = avl.aircraft_to_avl(ac)
    except SolverError as e:
        return "raise", str(e)
    if any(f.code == avl.FLAG_NEAR_COINCIDENT for f in g.flags):
        return "near", g
    if run:
        try:
            execute(ADAPTER, ac, {"conditions": [FlightCondition(
                velocity=30.0, alpha=math.radians(5.0), beta=0.0)]})
        except SolverError as e:
            return "run-raise", str(e)
    return "", g


@contextlib.contextmanager
def half_model():
    """AVL's own symmetry (iYsym = 1) instead of YDUPLICATE (memory note; §20.2 R5-4)."""
    orig_t = avl.aircraft_to_avl
    orig_text = avl.AvlGeometry.to_avl_text

    def t(*a, **k):
        g = orig_t(*a, **k)
        for s in g.surfaces:
            s.duplicate = False
        return g

    def text(self):
        s = orig_text(self)
        assert "0 0 0.0                 | iYsym" in s
        return s.replace("0 0 0.0                 | iYsym", "1 0 0.0                 | iYsym")

    avl.aircraft_to_avl = t
    avl.AvlGeometry.to_avl_text = text
    try:
        yield
    finally:
        avl.aircraft_to_avl = orig_t
        avl.AvlGeometry.to_avl_text = orig_text
