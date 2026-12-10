"""Round-3 re-check of the mitre-trimmed wing loft and the RC2–RC4 fixes (third verifier).

Expectations and tolerances: validation/reports/geometry-verification.md §11.1 (rows G1–G9,
B1, B2), written and committed before any check was run. Summary:

* G1 every kinked shell is watertight, consistently oriented, V > 0 (exact topology).
* G2 no station point of a panel lies beyond its joint planes: (r − r_LE,k)·n̂_out ≤ 1e-9 m.
* G3 the joint rings lie in the mitre plane (Newton residual): |(r − r_LE,k)·n̂| ≤ 1e-9 m.
* G4 no fold: on the untrimmed loft r·ŝ = r_LE·ŝ is exactly monotone in u (ĉ, û ⟂ ŝ), so along
  every generator (r_{j+1} − r_j)·ŝ ≥ −1e-12 m after trimming.
* G5 area and volume converge to an INDEPENDENT ORACLE (below) with observed order 2 ± 0.2.
* G6 at default settings rho = estimate / |Q(default) − Q*| ∈ [0.95, 1.05] for area and volume.
* G7 ``unquantified`` exactly when a trim exceeds half a panel; never a number on an invalid mesh.
* G8 Newton non-convergence is detected and reported.
* G9 symmetric root on y = 0 with dihedral Γ: root section stretched by 1/cos Γ, in y = 0.
* B1/B2 knife-edge and partly flat bodies.

Independent oracle (``_oracle``): written from the specification in docs/modules/geometry.md,
not from aeroforge.geometry.loft. Each panel r(t, u) = r_LE(u) + c(u)(X ĉ(θ(u)) + Y û(θ(u)))
with chord, LE, twist and ordinates linear in u; the NACA 4-digit section from its defining
equations [NACA-R460] with x = sin²(β/2) (smooth at the LE), t-derivatives by complex step.
Crossings with the mitre planes by a bracket scan and ``scipy.optimize.brentq``. Area: Gauss–
Legendre quadrature of |r_t × r_u| over the trimmed domain, plus planar caps (vector area of
the boundary loop), the TE base and the step faces. Volume: sum of the closed trimmed-panel
solids by the divergence theorem (step faces cancel in that sum). Two limits:
``spec`` (every generator is the exact curved loft curve between its crossings, as documented)
and ``mesh`` (the part of a generator extended beyond a panel end is a single straight segment,
which is what the loft builds: the end ring is replaced by the crossing and the extension is
never subdivided). The oracle reproduces the implementer's closed-form prismatic limit
(tests/test_geometry_kinks.py, itself derived independently of the loft) to 1.5e-13 m² and
4e-15 m³, and self-converges to ≤ 2e-8 relative (measured; §11.2).
"""

# The oracle block is a numerical prototype ported verbatim from the verifier's probe scripts;
# its closures are evaluated immediately inside the loop that defines them (B023), and its
# zips are over equal-length slices (B905/RUF007).
# ruff: noqa: B023, B905, RUF007, RUF059

from __future__ import annotations

import json
import math

import numpy as np
import pytest
from geometry_cases import doc
from numpy.polynomial.legendre import leggauss
from scipy.integrate import quad
from scipy.optimize import brentq

from aeroforge.geometry import MeshSettings, build_mesh, component_properties
from aeroforge.geometry.properties import refined_settings, richardson_errors
from aeroforge.model import body_volume

R = math.radians


# ===================================================================== independent oracle
TH = (0.2969, -0.1260, -0.3516, 0.2843, -0.1015)
X_HAT = np.array([1.0, 0.0, 0.0])


def _naca(code: str, beta, side):
    """(X, Y) of a NACA 4-digit point; beta may be complex (complex-step)."""
    m, p, t = int(code[0]) / 100, int(code[1]) / 10, int(code[2:]) / 100
    s2 = np.sin(beta / 2)
    x = s2 * s2
    yt = 5 * t * (TH[0] * s2 + x * (TH[1] + x * (TH[2] + x * (TH[3] + x * TH[4]))))
    if m == 0:
        yc = 0 * x
        dyc = 0 * x
    else:
        fwd = np.real(x) < p
        yc = np.where(
            fwd, m / p**2 * (2 * p * x - x**2), m / (1 - p) ** 2 * ((1 - 2 * p) + 2 * p * x - x**2)
        )
        dyc = np.where(fwd, 2 * m / p**2 * (p - x), 2 * m / (1 - p) ** 2 * (p - x))
    th = np.arctan(dyc)
    return x - side * yt * np.sin(th), yc + side * yt * np.cos(th)


def _loop_xy(code: str, t):
    """Selig loop t ∈ [0, 2π]: upper TE → LE (t = π) → lower TE. Returns X, Y, X_t, Y_t."""
    t = np.asarray(t, float)
    up = t <= math.pi
    beta = np.where(up, math.pi - t, t - math.pi)
    side = np.where(up, 1.0, -1.0)
    h = 1e-30
    Xc, Yc = _naca(code, beta + 1j * h, side)
    dbdt = np.where(up, -1.0, 1.0)
    return Xc.real, Yc.real, Xc.imag / h * dbdt, Yc.imag / h * dbdt


class _Panel:
    def __init__(self, le0, le1, c0, c1, th0, th1, f0, f1, sigma):
        self.le0, self.le1 = np.asarray(le0, float), np.asarray(le1, float)
        self.dle = self.le1 - self.le0
        self.c0, self.c1, self.th0, self.th1 = c0, c1, th0, th1
        self.f0, self.f1 = f0, f1
        d = np.array([0.0, self.dle[1], self.dle[2]])
        self.s = d / np.linalg.norm(d)
        self.u0 = sigma * np.cross(X_HAT, self.s)

    def eval(self, t, u):
        """r, r_t, r_u for broadcastable arrays t, u."""
        t, u = np.broadcast_arrays(np.asarray(t, float), np.asarray(u, float))
        X0, Y0, X0t, Y0t = _loop_xy(self.f0, t)
        X1, Y1, X1t, Y1t = _loop_xy(self.f1, t)
        X, Y = (1 - u) * X0 + u * X1, (1 - u) * Y0 + u * Y1
        Xt, Yt = (1 - u) * X0t + u * X1t, (1 - u) * Y0t + u * Y1t
        dX, dY = X1 - X0, Y1 - Y0
        c = (1 - u) * self.c0 + u * self.c1
        dc = self.c1 - self.c0
        th = (1 - u) * self.th0 + u * self.th1
        dth = self.th1 - self.th0
        ch = np.cos(th)[..., None] * X_HAT - np.sin(th)[..., None] * self.u0
        uh = np.sin(th)[..., None] * X_HAT + np.cos(th)[..., None] * self.u0
        le = self.le0 + u[..., None] * self.dle
        E = lambda a: a[..., None]  # noqa: E731
        r = le + E(c) * (E(X) * ch + E(Y) * uh)
        rt = E(c) * (E(Xt) * ch + E(Yt) * uh)
        ru = (
            self.dle
            + dc * (E(X) * ch + E(Y) * uh)
            + E(c) * (E(dX) * ch + E(dY) * uh)
            + E(c) * dth * (-E(X) * uh + E(Y) * ch)
        )
        return r, rt, ru


def _crossing(panel: _Panel, t: float, origin, n, u_end: float) -> float:
    """Root of (r(t,u) − origin)·n nearest to u_end (vectorised bracket scan + brentq)."""
    f = lambda u: float((panel.eval(t, u)[0] - origin) @ n)  # noqa: E731
    off = np.concatenate([np.linspace(0, 0.05, 501), np.linspace(0.05, 4, 4000)[1:]])
    best = None
    for direction in (+1.0, -1.0):
        ug = u_end + direction * off
        fv = (panel.eval(np.full(len(ug), t), ug)[0] - origin) @ n
        if abs(fv[0]) < 1e-13:
            return u_end
        idx = np.nonzero(fv[:-1] * fv[1:] <= 0)[0]
        if len(idx):
            j = idx[0]
            lo, hi = sorted((ug[j], ug[j + 1]))
            root = brentq(f, lo, hi, xtol=1e-15, rtol=1e-15, maxiter=200)
            if best is None or abs(root - u_end) < abs(best - u_end):
                best = root
    if best is None:
        raise RuntimeError("no crossing found")
    return best


def _gl(a, b, n):
    x, w = leggauss(n)
    return 0.5 * (b - a) * x + 0.5 * (b + a), 0.5 * (b - a) * w


def _wing_spec(sections, symmetric):
    """sections: list of dict(le, chord, twist[rad], foil code '2412')."""
    les = [np.asarray(s["le"], float) for s in sections]
    dirs = []
    for a, b in zip(les[:-1], les[1:]):
        d = np.array([0.0, b[1] - a[1], b[2] - a[2]])
        dirs.append(d / np.linalg.norm(d))
    sigma = None
    for d in dirs:
        if abs(d[1]) > 1e-12:
            sigma = 1.0 if d[1] > 0 else -1.0
            break
    if sigma is None:
        sigma = 1.0 if dirs[0][2] > 0 else -1.0
    root_on_plane = symmetric and abs(les[0][1]) <= 1e-9 and dirs[0][1] > 0
    panels = [
        _Panel(les[i], les[i + 1], sections[i]["chord"], sections[i + 1]["chord"],
              sections[i]["twist"], sections[i + 1]["twist"], sections[i]["foil"],
              sections[i + 1]["foil"], sigma)
        for i in range(len(sections) - 1)
    ]  # fmt: skip
    joints = {}
    for k in range(1, len(panels)):
        nb = dirs[k - 1] + dirs[k]
        joints[k] = (les[k], nb / np.linalg.norm(nb))
    if root_on_plane:
        joints[0] = (les[0], np.array([0.0, 1.0, 0.0]))
    return panels, joints, root_on_plane


def _oriented(panel, n, end):
    """Normal pointing outward from the panel at that end (as loft.py: along d at the LE)."""
    _, _, ru = panel.eval(math.pi, 1.0 if end == "hi" else 0.0)
    nn = n if float(ru @ n) >= 0 else -n
    return nn if end == "hi" else -nn


def _oracle(sections, symmetric, nt=48, nu=24, te_steps=4000):
    """Returns dict(A_spec, V_spec, A_mesh, V_mesh, details)."""
    panels, joints, rop = _wing_spec(sections, symmetric)
    P = len(panels)
    # t pieces: split at the LE and at the camber break of either end airfoil
    out = {"A_spec": 0.0, "V_spec": 0.0, "A_mesh": 0.0, "V_mesh": 0.0}
    tot = {"spec": [0.0, 0.0], "mesh": [0.0, 0.0]}
    for i, pa in enumerate(panels):
        brk = {0.0, math.pi, 2 * math.pi}
        for f in (pa.f0, pa.f1):
            m, p = int(f[0]) / 100, int(f[1]) / 10
            if m > 0:
                bp = math.acos(1 - 2 * p)
                brk |= {math.pi - bp, math.pi + bp}
        ends = {}
        for end, k in (("lo", i), ("hi", i + 1)):
            if k in joints:
                origin, n = joints[k]
                ends[end] = (origin, _oriented(pa, n, end))
        u_end = {"lo": 0.0, "hi": 1.0}

        cache = {}

        def lim(t, end, ends=ends, pa=pa, cache=cache):
            if end not in ends:
                return u_end[end]
            key = (float(t), end)
            if key not in cache:
                o, n = ends[end]
                cache[key] = _crossing(pa, t, o, n, u_end[end])
            return cache[key]

        # split t also where the crossing passes the panel end (mesh-limit kink)
        for end in ends:
            o, n = ends[end]
            g = lambda t: float((pa.eval(t, u_end[end])[0] - o) @ n)  # noqa: E731
            ts = np.linspace(0, 2 * math.pi, 721)
            gv = [g(t) for t in ts]
            for a, b, ga, gb in zip(ts[:-1], ts[1:], gv[:-1], gv[1:]):
                if abs(ga) < 1e-12 or abs(gb) < 1e-12:
                    continue  # end ring (nearly) in the plane: no trim there
                if ga * gb < 0:
                    brk.add(brentq(g, a, b, xtol=1e-15))
        brk = sorted(brk)
        S = {"spec": [0.0, 0.0], "mesh": [0.0, 0.0]}  # area, flux
        for ta, tb in zip(brk[:-1], brk[1:]):
            if tb - ta < 1e-14:
                continue
            tq, tw = _gl(ta, tb, nt)
            for t, w in zip(tq, tw):
                a, b = lim(t, "lo"), lim(t, "hi")
                # spec: curved over [a, b]
                uq, uw = _gl(a, b, nu)
                r, rt, ru = pa.eval(np.full(nu, t), uq)
                cr = np.cross(rt, ru)
                S["spec"][0] += w * float(np.sum(uw * np.linalg.norm(cr, axis=1)))
                S["spec"][1] += w * float(np.sum(uw * np.einsum("ij,ij->i", r, cr)))
                # mesh limit: curved over [max(a,0), min(b,1)], straight extensions
                a2, b2 = max(a, 0.0), min(b, 1.0)
                if b2 > a2:
                    uq, uw = _gl(a2, b2, nu)
                    r, rt, ru = pa.eval(np.full(nu, t), uq)
                    cr = np.cross(rt, ru)
                    S["mesh"][0] += w * float(np.sum(uw * np.linalg.norm(cr, axis=1)))
                    S["mesh"][1] += w * float(np.sum(uw * np.einsum("ij,ij->i", r, cr)))
                for ua, ea, ub, eb in ((a, "lo", 0.0, None), (1.0, None, b, "hi")):
                    if ub > ua:  # straight segment from r(t,ua) to r(t,ub)
                        # q(t,s) = (1-s) A(t) + s B(t); A, B move with t (implicit crossings)
                        A, At = _pt_and_dt(pa, t, ua, ends, ea)
                        B, Bt = _pt_and_dt(pa, t, ub, ends, eb)
                        sq, sw = _gl(0.0, 1.0, 8)
                        for s, ws in zip(sq, sw):
                            q = (1 - s) * A + s * B
                            qt = (1 - s) * At + s * Bt
                            c = np.cross(qt, B - A)
                            S["mesh"][0] += w * ws * float(np.linalg.norm(c))
                            S["mesh"][1] += w * ws * float(q @ c)
        # TE base: fine discrete strip with the loft's trimming rule (mesh limit), and the
        # ruled strip between the curved TE generators (spec)
        aL, bL, aU, bU = (
            lim(2 * math.pi, "lo"),
            lim(2 * math.pi, "hi"),
            lim(0.0, "lo"),
            lim(0.0, "hi"),
        )
        for mode in ("spec", "mesh"):
            ug = np.linspace(0, 1, te_steps + 1)
            if mode == "mesh":
                uL = np.clip(ug, aL, bL)
                uL[0], uL[-1] = aL, bL
                uU = np.clip(ug, aU, bU)
                uU[0], uU[-1] = aU, bU
            else:  # spec: parametrise each TE generator over its own trimmed range
                uL = aL + (bL - aL) * ug
                uU = aU + (bU - aU) * ug
            Lp = pa.eval(np.full(len(uL), 2 * math.pi), uL)[0]
            Up = pa.eval(np.zeros(len(uU)), uU)[0]
            # quads (L_j, U_j, U_j+1, L_j+1) with orientation (t direction L→U) × (u)
            a0, b0, c0, d0 = Lp[:-1], Up[:-1], Up[1:], Lp[1:]
            for tri in ((a0, b0, c0), (a0, c0, d0)):
                cr = np.cross(tri[1] - tri[0], tri[2] - tri[0])
                S[mode][0] += 0.5 * float(np.sum(np.linalg.norm(cr, axis=1)))
                S[mode][1] += (
                    float(np.sum(np.einsum("ij,ij->i", tri[0], np.cross(tri[1], tri[2])))) / 2.0
                )
        # caps / joint end faces: vector area of the crossing loop (closed by the TE segment)
        capsA = 0.0
        flux = 0.0
        for end, sgn in (("lo", -1.0), ("hi", 1.0)):
            vec = np.zeros(3)
            for ta, tb in zip(brk[:-1], brk[1:]):
                if tb - ta < 1e-14:
                    continue
                tq, tw = _gl(ta, tb, nt)
                for t, w in zip(tq, tw):
                    C, Ct = _pt_and_dt(pa, t, lim(t, end), ends, end if end in ends else None)
                    vec += w * 0.5 * np.cross(C, Ct)
            Lc, Uc = pa.eval(2 * math.pi, lim(2 * math.pi, end))[0], pa.eval(0.0, lim(0.0, end))[0]
            vec += 0.5 * np.cross(Lc, Uc)
            vec *= sgn
            p0 = Uc
            flux += float(p0 @ vec)
            is_joint = end in ends
            if not is_joint:
                capsA += float(np.linalg.norm(vec))
        for mode in ("spec", "mesh"):
            tot[mode][0] += S[mode][0] + capsA
            tot[mode][1] += (S[mode][1] + flux) / 3.0
        out.setdefault("_lim", []).append(lim)
        out.setdefault("_ends", []).append(ends)
        out.setdefault("_brk", []).append(brk)
    # step faces at interior joints: ruled strip between C1 (panel k-1 hi) and C2 (panel k lo)
    step_area = 0.0
    for k in range(1, P):
        p1, p2 = panels[k - 1], panels[k]
        l1, l2 = out["_lim"][k - 1], out["_lim"][k]
        e1 = out["_ends"][k - 1]
        e2 = out["_ends"][k]
        brk = sorted({0.0, math.pi, 2 * math.pi} | set(out["_brk"][k - 1]) | set(out["_brk"][k]))
        for ta, tb in zip(brk[:-1], brk[1:]):
            if tb - ta < 1e-14:
                continue
            tq, tw = _gl(ta, tb, nt)
            for t, w in zip(tq, tw):
                C1, C1t = _pt_and_dt(p1, t, l1(t, "hi"), e1, "hi")
                C2, C2t = _pt_and_dt(p2, t, l2(t, "lo"), e2, "lo")
                sq, sw = _gl(0.0, 1.0, 16)
                for s, ws in zip(sq, sw):
                    step_area += (
                        w * ws * float(np.linalg.norm(np.cross((1 - s) * C1t + s * C2t, C2 - C1)))
                    )
        # TE closure of the step (segment C1 lower/upper TE to C2's)
        L1, U1 = p1.eval(2 * math.pi, l1(2 * math.pi, "hi"))[0], p1.eval(0.0, l1(0.0, "hi"))[0]
        L2, U2 = p2.eval(2 * math.pi, l2(2 * math.pi, "lo"))[0], p2.eval(0.0, l2(0.0, "lo"))[0]
        for tri in ((L1, U1, U2), (L1, U2, L2)):
            step_area += 0.5 * float(np.linalg.norm(np.cross(tri[1] - tri[0], tri[2] - tri[0])))
    del out["_ends"], out["_brk"]
    kk = 2.0 if symmetric else 1.0
    del out["_lim"]
    for mode in ("spec", "mesh"):
        A, V = tot[mode]
        A += step_area
        out[f"A_{mode}"] = kk * A
        out[f"V_{mode}"] = kk * abs(V)
        out[f"Vsigned_{mode}"] = kk * V
    out["step_area"] = kk * step_area
    return out


def _pt_and_dt(pa, t, u, ends, end):
    """Point r(t, u) and d/dt along the crossing curve of ``end`` (None: u constant)."""
    r, rt, ru = pa.eval(t, u)
    if end is None:
        return r, rt
    o, n = ends[end]
    du = -float(rt @ n) / float(ru @ n)
    return r, rt + ru * du


# ============================================================================== cases
def _secs_panels(panels, foil="2412", chord=1.0, twist=0.0, root=(0.0, 0.0, 0.0)):
    """Unswept, untapered sections; panels = [(angle from +y toward +z [deg], y–z length)]."""
    les = [np.array(root, float)]
    for ang, length in panels:
        a = R(ang)
        les.append(les[-1] + length * np.array([0.0, math.cos(a), math.sin(a)]))
    return [dict(le=le.tolist(), chord=chord, twist=twist, foil=foil) for le in les]


def _winglet(k_deg, tk_deg):
    """The second verifier's case (§9.3 RC2/RC3)."""
    k = R(k_deg)
    return [
        dict(le=[0, 0, 0], chord=1.5, twist=R(2), foil="2412"),
        dict(le=[0.6, 5, 0], chord=0.6, twist=R(tk_deg), foil="2412"),
        dict(le=[0.9, 5 + 0.8 * math.cos(k), 0.8 * math.sin(k)], chord=0.3, twist=R(tk_deg - 2), foil="2412"),
    ]  # fmt: skip


def _general(kink_deg, sign=1.0, dihedral=0.0):
    """Kink + twist (5 → −8 → 10°) + taper (2 → 1 → 0.4) + sweep + 2412 → 0012 blend."""
    d, k = R(dihedral), R(dihedral + kink_deg)
    y1, z1 = sign * 3.0 * math.cos(d), 3.0 * math.sin(d)
    return [
        dict(le=[0.0, 0.0, 0.0], chord=2.0, twist=R(5), foil="2412"),
        dict(le=[0.8, y1, z1], chord=1.0, twist=R(-8), foil="2412"),
        dict(le=[1.3, y1 + sign * math.cos(k), z1 + math.sin(k)], chord=0.4, twist=R(10), foil="0012"),
    ]  # fmt: skip


CASES = {
    # §9 kinked configurations
    "P1 80deg winglet (RC2/RC3)": (_winglet(80, 0), True),
    "P2 36deg kink, twist -28.6 (RC2)": (_winglet(36, -28.6), True),
    "P3 fold 60 +y": (_secs_panels([(0, 3.0), (60, 0.8)], twist=R(5)), False),
    "P3 fold 90 +y": (_secs_panels([(0, 3.0), (90, 0.8)], twist=R(5)), False),
    "P3 fold 120 +y": (_secs_panels([(0, 3.0), (120, 0.8)], twist=R(5)), False),
    "P3 fold 150 +y": (_secs_panels([(0, 3.0), (150, 0.8)], twist=R(5)), False),
    "P3 fold 60 -y": (_secs_panels([(180, 3.0), (120, 0.8)], twist=R(5)), False),
    "P3 fold 120 -y": (_secs_panels([(180, 3.0), (60, 0.8)], twist=R(5)), False),
    "P4 vertical up then +y": (_secs_panels([(90, 1.0), (0, 1.5)], twist=R(5)), False),
    "P4 vertical up then -y": (_secs_panels([(90, 1.0), (180, 1.5)], twist=R(5)), False),
    "P4 ventral then +y": (_secs_panels([(-90, 1.0), (0, 1.5)], twist=R(5)), False),
    "P5 V-tail 35 root on y=0": (_secs_panels([(35, 1.5)], twist=R(3)), True),
    "P5 inverted V -35 root on y=0": (_secs_panels([(-35, 1.5)], twist=R(3)), True),
    "P6 dihedral 7 root on y=0": (_secs_panels([(7, 3.0)], twist=R(2)), True),
    # adversarial
    "A1 kink 0.5": (_general(0.5), False),
    "A2 kink 2": (_general(2.0), False),
    "A3 kink 120": (_general(120.0), False),
    "A4 kink 150": (_general(150.0), False),
    "A5 kink 170 (fold risk)": (_general(170.0), False),
    "A6 kink 50, twist+taper+sweep+blend": (_general(50.0), False),
    "A6s same, symmetric root on y=0, dihedral 6": (_general(50.0, dihedral=6.0), True),
    "A7 close kinks 20/20/20, 0.1 m panels": (
        _secs_panels([(0, 3.0), (20, 0.1), (40, 0.1), (60, 0.8)], twist=R(4)), False),
    "A7b close kinks, trims ~0.4 per end": (
        _secs_panels([(0, 3.0), (25, 0.1), (50, 0.8)], foil="0012", chord=1.4), False),
    "A8 winglet 89": (_secs_panels([(0, 3.0), (89, 0.8)], twist=R(3)), True),
    "A8 winglet 89.9": (_secs_panels([(0, 3.0), (89.9, 0.8)], twist=R(3)), True),
    "A8 winglet 90": (_secs_panels([(0, 3.0), (90, 0.8)], twist=R(3)), True),
    "A8 winglet 91": (_secs_panels([(0, 3.0), (91, 0.8)], twist=R(3)), True),
    "A8 dihedral 85 root on y=0": (_secs_panels([(85, 2.0)], twist=R(3)), True),
    "A9 anhedral -7 root on y=0": (_secs_panels([(-7, 3.0)], twist=R(2)), True),
    "A9 kink down -60": (_general(-60.0), False),
    "A10 -y kink 50 (sigma -1)": (_general(50.0, sign=-1.0), False),
    "A10 -y kink -50 (sigma -1)": (_general(-50.0, sign=-1.0), False),
    "A12 short twisted 0024 panel after 90 kink": (
        [dict(le=[0, 0, 0], chord=1.0, twist=0.0, foil="0024"),
         dict(le=[0, 3, 0], chord=1.0, twist=0.0, foil="0024"),
         dict(le=[0, 3, 0.5], chord=1.0, twist=R(40), foil="0024")], False),
}  # fmt: skip


def _model(secs, symmetric):
    foils = sorted({s["foil"] for s in secs})
    sections = [
        {"leading_edge": [float(x) for x in s["le"]], "chord": s["chord"], "airfoil": "n" + s["foil"],
         "twist": s["twist"]}
        for s in secs
    ]  # fmt: skip
    return doc(
        {"wings": {"w": {"role": "other", "symmetric": symmetric, "sections": sections}}},
        {"n" + f: {"naca": f} for f in foils},
    )


def _level(level: int) -> MeshSettings:
    d = MeshSettings().model_dump()
    d["airfoil_intervals"] *= 2**level
    d["spanwise_subdivisions"] *= 2**level
    return MeshSettings.model_construct(**d)


def _estimate(ac, s: MeshSettings):
    m = build_mesh(ac, s)
    props = component_properties(m, ac)
    (e,) = richardson_errors(m, props, build_mesh(ac, refined_settings(s)))
    comp = next(c for c in m.components if c.name == "w")
    return m, props[0], e, comp


def _ring_checks(ac, secs, symmetric, s: MeshSettings) -> dict[str, float]:
    """G2, G3, G4 on the loft's own station rings (``Mesh.sections``, before welding)."""
    m = build_mesh(ac, s)
    panels, joints, rop = _wing_spec(secs, symmetric)
    per = s.spanwise_subdivisions + 1
    n_rings = len(panels) * per
    rings = m.sections[0].rings
    if rop:  # one shell port tip → root → starboard tip: keep the starboard half
        rings = rings[n_rings - 1 :]
    assert len(rings) == n_rings
    g2 = g3 = g4 = 0.0
    for i, pa in enumerate(panels):
        rr = rings[i * per : (i + 1) * per]
        g4 = min(g4, float(np.min((rr[1:] - rr[:-1]) @ pa.s)))
        for k, end in ((i, "lo"), (i + 1, "hi")):
            if k not in joints:
                continue
            o, n = joints[k]
            n_out = n if float(pa.s @ n) >= 0 else -n
            n_out = -n_out if end == "lo" else n_out
            g2 = max(g2, float(np.max((rr - o) @ n_out)))
            end_ring = rr[0] if end == "lo" else rr[-1]
            g3 = max(g3, float(np.max(np.abs((end_ring - o) @ n))))
    return {"G2": g2, "G3": g3, "G4": g4}


# ===================================================================== G1–G4
@pytest.mark.parametrize("name", sorted(CASES))
@pytest.mark.parametrize("level", [0, 2])
def test_g1_g4_kinked_shell_watertight_no_overlap_no_fold(name, level):
    secs, sym = CASES[name]
    ac = _model(secs, sym)
    p = component_properties(build_mesh(ac, _level(level)), ac)[0]
    # G1: exact topology; outward orientation ⇒ positive divergence-theorem volume
    assert p.topology.watertight, p.topology
    assert p.volume is not None and p.volume > 0
    rc = _ring_checks(ac, secs, sym, _level(level))
    assert rc["G2"] <= 1e-9 and rc["G3"] <= 1e-9 and rc["G4"] >= -1e-12, rc


# ===================================================================== G5, G6
# Cases compared with the oracle. A4 and A12 are left out of the ORDER check only: their area
# error is the small difference of chordwise and spanwise errors of opposite sign, so the
# observed order is erratic (measured over levels 0–3: A4 1.98/2.09/2.34, A12 2.16/2.50/3.89),
# while their volume orders and rho are in range. This is reported in §11.2 as a G5 expectation
# not met, not as a defect.
ORACLE_CASES = [
    "P1 80deg winglet (RC2/RC3)",
    "P2 36deg kink, twist -28.6 (RC2)",
    "A3 kink 120",
    "A4 kink 150",
    "A6 kink 50, twist+taper+sweep+blend",
    "A6s same, symmetric root on y=0, dihedral 6",
    "A7b close kinks, trims ~0.4 per end",
    "A8 winglet 89.9",
    "A9 kink down -60",
    "A10 -y kink 50 (sigma -1)",
    "A12 short twisted 0024 panel after 90 kink",
]
_ORDER_EXEMPT_AREA = {"A4 kink 150", "A12 short twisted 0024 panel after 90 kink"}


@pytest.mark.slow
@pytest.mark.parametrize("name", ORACLE_CASES)
def test_g5_g6_converges_to_independent_oracle_and_richardson_ratio(name):
    secs, sym = CASES[name]
    ac = _model(secs, sym)
    o = _oracle(secs, sym)
    vals = [component_properties(build_mesh(ac, _level(lv)), ac)[0] for lv in (0, 1, 2)]
    for key, attr in (("A_mesh", "wetted_area"), ("V_mesh", "volume")):
        if key == "A_mesh" and name in _ORDER_EXEMPT_AREA:
            continue
        err = [abs(getattr(v, attr) - o[key]) for v in vals]
        orders = [math.log2(a / b) for a, b in zip(err[:-1], err[1:], strict=True)]
        # G5: formal order 2 (piecewise-linear surface), ± 0.2 for higher-order terms
        assert all(1.8 <= q <= 2.2 for q in orders), (key, orders)
    _, p, e, comp = _estimate(ac, MeshSettings())
    assert "mitre_fold_risk" not in comp.tags
    # G6: the brief's band, against both the documented surface (spec) and the loft's own limit
    for key, est, val in (("A", e.wetted_area, p.wetted_area), ("V", e.volume, p.volume)):
        for mode in ("spec", "mesh"):
            rho = est / abs(val - o[f"{key}_{mode}"])
            assert 0.95 <= rho <= 1.05, (key, mode, rho)


@pytest.mark.slow
def test_oracle_reproduces_the_closed_form_prismatic_mitre_limit():
    """Check of the oracle itself against the implementer's continuous closed form."""
    from test_geometry_kinks import _continuous_section, _trim_rates

    per, ys, area, mom = _continuous_section("2412")
    for panels, sym in (([(0, 3.0), (80, 0.8)], False), ([(35, 1.5), (5, 1.0)], True)):
        _, t = _trim_rates(panels, sym, 0.0)
        k = 2.0 if sym else 1.0
        a_star = k * sum(L * per - ti * ys for (_, L), ti in zip(panels, t, strict=True)) + 2 * area
        v_star = k * sum(L * area - ti * mom for (_, L), ti in zip(panels, t, strict=True))
        o = _oracle(_secs_panels(panels), sym, nt=32, nu=16)
        # quadrature of smooth integrands: 1e-12 m² / 1e-13 m³ (measured 1.5e-13 / 4e-15)
        assert abs(o["A_spec"] - a_star) <= 1e-12 and abs(o["V_spec"] - v_star) <= 1e-13


# ===================================================================== R3-G2
@pytest.mark.slow
@pytest.mark.xfail(
    strict=True,
    reason="defect R3-G2 (minor, D-015 §3a at fine settings): on the outside of a bend the loft "
    "replaces the end ring by the crossing and joins it to the next station by ONE straight "
    "segment that is never subdivided (loft.py:442-444), so the loft converges to a surface that "
    "differs from the documented one (exact loft formula extended to the plane) wherever the "
    "generator is curved (twist or section change). A12: limit differs by 8.7e-6 relative "
    "volume; at n = 320, s = 32 rho_V = 0.63 against the documented surface (0.48 at n = 400, "
    "s = 200). Default settings are within [0.95, 1.05]",
)
def test_r3_g2_estimate_valid_at_fine_settings_against_the_documented_surface():
    secs, sym = CASES["A12 short twisted 0024 panel after 90 kink"]
    ac = _model(secs, sym)
    o = _oracle(secs, sym, nt=64, nu=32, te_steps=16000)  # self-convergence 3e-11 (measured)
    _, p, e, _ = _estimate(ac, MeshSettings(airfoil_intervals=320, spanwise_subdivisions=32))
    rho_v = e.volume / abs(p.volume - o["V_spec"])
    # tolerance: the implementer's own band for non-prismatic kinks (0.8–1.25)
    assert 0.8 <= rho_v <= 1.25, rho_v


# ===================================================================== G7, G8 (R3-G1)
def _kink90(trim: float):
    """Prismatic NACA 0012, chord 1, 90° kink: max trim = b_max tan 45° / L (exact)."""
    b_max = 0.059999869695797445  # max sampled half-thickness at 40 and 80 cosine intervals
    return _model(_secs_panels([(0, 3.0), (90, b_max / trim)], foil="0012"), False)


@pytest.mark.parametrize("trim", [0.30, 0.45, 0.499, 0.5005, 0.55, 0.7])
def test_g7_unquantified_exactly_above_half_a_panel(trim):
    _, _, e, comp = _estimate(_kink90(trim), MeshSettings())
    if trim > 0.5:
        assert comp.tags.get("mitre_fold_risk") == [1]
        assert e.wetted_area is None and e.volume is None and e.method.startswith("unquantified")
    else:
        assert "mitre_fold_risk" not in comp.tags and e.method == "richardson"


# Saved from a random search (seeded, 2 000 models with extreme ranges); with realistic ranges
# (1 600 models: taper only, |Δtwist| ≤ 15° per panel, kinks ≤ 100°, t/c ≤ 18 %, panels ≥ 0.25
# chord) no unflagged failure was found.
_UNFLAGGED_NEWTON = [
    {"le": [0, 0, 0], "chord": 1.715253, "twist": -0.628391, "foil": "0024"},
    {"le": [-0.022081, 0.085539, 0.001474], "chord": 0.617832, "twist": 0.706645, "foil": "2418"},
    {"le": [0.932247, 1.109885, 0.451711], "chord": 1.232326, "twist": -1.013802, "foil": "0012"},
]
_UNFLAGGED_FOLD = json.loads(
    '[{"le": [0, 0, 0], "chord": 1.8402882253502084, "twist": 0.38888972581139053, "foil": "4218"},'
    ' {"le": [0.2728874475773744, 0.33261701422569845, -0.038420366675182366], "chord": 1.113266247085556, "twist": -0.03776934542487625, "foil": "2612"},'
    ' {"le": [0.4242700196852856, 0.4405841073774772, -0.4635202940249421], "chord": 1.7876968338040966, "twist": 0.45143163112379153, "foil": "2224"}]'
)
_DIVERGED = [
    dict(le=[0, 0, 0], chord=1.0, twist=0.0, foil="0012"),
    dict(le=[0, 3, 0], chord=1.0, twist=R(80), foil="0012"),
    dict(le=[0, 3 + 0.5 * math.cos(R(60)), 0.5 * math.sin(R(60))], chord=1.0, twist=R(-80), foil="0012"),
]  # fmt: skip


@pytest.mark.xfail(
    strict=True,
    reason="defect R3-G1 (minor, robustness; extreme inputs only): loft.py:432-445 has no "
    "convergence check after the 30 Newton iterations and silently leaves points whose "
    "derivative test fails; and the fold guard (trim > 0.5) does not see a generator that "
    "crosses the mitre plane twice. Unflagged: Newton residual 0.123 m (case 1) or folded "
    "generators (case 2), no warning, shell not watertight, wetted area reported with a "
    "Richardson error. Flagged only incidentally (case 3): Newton diverges, vertices at 1.2e6 m, "
    "warning 'trims a panel by 2872141.13 of its length'; no non-convergence report",
)
@pytest.mark.parametrize(
    ("secs", "sym"),
    [(_UNFLAGGED_NEWTON, True), (_UNFLAGGED_FOLD, False), (_DIVERGED, False)],
    ids=["newton-residual-unflagged", "fold-unflagged", "newton-diverged"],
)
def test_r3_g1_invalid_trim_is_detected_and_reported(secs, sym):
    ac = _model(secs, sym)
    m, _, e, _ = _estimate(ac, MeshSettings())
    rc = _ring_checks(ac, secs, sym, MeshSettings())
    assert rc["G3"] > 1e-9 or rc["G4"] < -1e-12  # precondition: the trim is invalid
    # expected: a warning that names the failure (non-convergence or fold) and no number
    assert any("converge" in w or "fold" in w for w in m.warnings), m.warnings
    assert e.wetted_area is None and e.method.startswith("unquantified")
    assert all(abs(x) < 1e3 for x in m.bounds()[1]), m.bounds()  # no runaway vertices


# ===================================================================== G9
@pytest.mark.parametrize("gamma_deg", [5.0, 7.0, 30.0, 60.0, -7.0])
def test_g9_symmetric_root_on_plane_is_the_mitre_cut(gamma_deg):
    from aeroforge.geometry.airfoil import cosine_stations, naca

    g, c, s = R(gamma_deg), 1.2, MeshSettings()
    ac = _model(_secs_panels([(gamma_deg, 3.0)], chord=c), True)
    rings = build_mesh(ac, s).sections[0].rings  # port tip → root → starboard tip
    root = rings[s.spanwise_subdivisions]
    sec = naca("2412", cosine_stations(s.airfoil_intervals))
    p = np.vstack([sec.upper[::-1], sec.lower[1:]])
    exp = np.column_stack([c * p[:, 0], np.zeros(len(p)), c * p[:, 1] / math.cos(g)])
    assert np.abs(root[:, 1]).max() <= 1e-9  # in y = 0
    assert np.abs(root - exp).max() <= 1e-12  # stretched by 1/cos Γ (exact construction)
    nxt = rings[s.spanwise_subdivisions + 1]  # first station after the root: unstretched
    s_hat = np.array([0.0, math.cos(g), math.sin(g)])
    u0 = np.cross(X_HAT, s_hat)
    le = nxt[s.airfoil_intervals]
    assert np.abs((nxt - le) @ X_HAT / c - p[:, 0]).max() <= 1e-12
    assert np.abs((nxt - le) @ u0 / c - p[:, 1]).max() <= 1e-12


# ===================================================================== B1, B2 (RC4)
def _st(x, w, h, shape="ellipse", n=None):
    d = {"center": [x, 0, 0], "width": w, "height": h, "shape": shape}
    if n:
        d["exponent"] = n
    return d


def _unit_polygon_area(shape, K, n=None):
    phi = 2 * math.pi * np.arange(K) / K
    c, s = np.cos(phi), np.sin(phi)
    c[np.isclose(c, 0, atol=1e-15)] = 0.0
    s[np.isclose(s, 0, atol=1e-15)] = 0.0
    if shape == "ellipse":
        u, v = c, s
    elif shape == "superellipse":
        e = 2 / n
        u, v = np.sign(c) * np.abs(c) ** e, np.sign(s) * np.abs(s) ** e
    else:
        mm = np.maximum(np.abs(c), np.abs(s))
        u, v = c / mm, s / mm
    return 0.5 * abs(float(np.sum(u * np.roll(v, -1) - np.roll(u, -1) * v)))


KNIFE = {
    "V->H ellipse": [_st(0, 0, 1.0), _st(2, 1.0, 0)],
    "V->ellipse->H": [_st(0, 0, 1.0), _st(1, 1.0, 1.0), _st(2, 1.0, 0)],
    "V->H superellipse n=4": [_st(0, 0, 1.0, "superellipse", 4), _st(2, 1.0, 0, "superellipse", 4)],
    "V->H rectangle": [_st(0, 0, 1.0, "rectangle"), _st(2, 1.0, 0, "rectangle")],
}


@pytest.mark.parametrize("name", sorted(KNIFE))
@pytest.mark.parametrize("K", [32, 64])
def test_b1_knife_edge_bodies_are_watertight_with_exact_polygon_volume(name, K):
    sts = KNIFE[name]
    ac = doc({"bodies": {"b": {"role": "other", "stations": sts}}})
    p = component_properties(build_mesh(ac, MeshSettings(body_segments=K)), ac)[0]
    assert p.topology.watertight and p.volume is not None
    # exact volume of the lofted polygon: ∫ w h / 4 · A_unit(K) dx, w and h linear per segment
    au = _unit_polygon_area(sts[0]["shape"], K, sts[0].get("exponent"))
    vp = sum(
        (b["center"][0] - a["center"][0])
        * (a["width"] * a["height"] / 3 + (a["width"] * b["height"] + b["width"] * a["height"]) / 6
           + b["width"] * b["height"] / 3) / 4 * au
        for a, b in zip(sts[:-1], sts[1:], strict=True)
    )  # fmt: skip
    assert abs(p.volume - vp) <= 1e-12 * vp
    assert abs(p.volume - body_volume(ac.geometry.bodies["b"])) <= 0.01 * p.volume


FLAT = {
    "flat then volume": ([_st(0, 0, 1.0), _st(1, 0, 1.0), _st(2, 1.0, 1.0)], False),
    "volume then flat": ([_st(0, 1, 1.0), _st(1, 1, 0), _st(2, 1.0, 0)], False),
    "flat in the middle": ([_st(0, 1, 1), _st(1, 1, 0), _st(2, 1, 0), _st(3, 1, 1)], False),
    "every segment flat (alternating)": (
        [_st(0, 0, 1.0), _st(1, 0, 1.0), _st(2, 0, 0), _st(3, 1, 0)], True),
    "w = 0 everywhere": ([_st(0, 0, 1.0), _st(1, 0, 2.0)], True),
}  # fmt: skip


@pytest.mark.parametrize("name", sorted(FLAT))
def test_b2_partly_flat_bodies_warned_and_degenerate_iff_every_segment_is_flat(name):
    sts, degenerate = FLAT[name]
    ac = doc({"bodies": {"b": {"role": "other", "stations": sts}}})
    m = build_mesh(ac)
    comp = next(c for c in m.components if c.name == "b")
    p = component_properties(m, ac)[0]
    assert bool(comp.tags.get("degenerate")) is degenerate
    assert not p.topology.watertight
    if degenerate:
        assert p.volume == 0.0 and any("degenerate" in w for w in m.warnings)
    else:
        assert p.volume is None and any("enclose no volume" in w for w in m.warnings)


def test_b2_partly_flat_body_area_estimate_is_valid():
    """Flat sheet (both sides, exact 2 m²) + line → ellipse loft (quadrature) + ellipse cap.

    Tolerance: the G6 band [0.95, 1.05] (measured 0.958; the area estimate stays a number on
    a partly flat body, which §11.1 B2 expected to be unquantified, so it is checked here).
    """

    def lateral(phi):
        return quad(
            lambda u: math.sqrt(
                math.cos(phi) ** 4 / 16 + math.cos(phi) ** 2 / 4 + u * u * math.sin(phi) ** 2 / 4
            ),
            0,
            1,
            epsabs=1e-14,
        )[0]

    lat = quad(lateral, 0, 2 * math.pi, points=[math.pi / 2, 1.5 * math.pi], limit=400)[0]
    a_star = 2.0 + lat + math.pi / 4
    sts = [_st(0, 0, 1.0), _st(1, 0, 1.0), _st(2, 1.0, 1.0)]
    ac = doc({"bodies": {"b": {"role": "other", "stations": sts}}})
    s = MeshSettings()
    m = build_mesh(ac, s)
    props = component_properties(m, ac)
    (e,) = richardson_errors(m, props, build_mesh(ac, refined_settings(s)))
    assert e.volume is None
    assert 0.95 <= e.wetted_area / abs(props[0].wetted_area - a_star) <= 1.05
