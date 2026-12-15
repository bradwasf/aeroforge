"""Loop families and the module-vs-oracle comparison of the round-5 re-check.

Not a test module. Written by the round-5 verifier; used by the scratch fuzz driver (all
loops) and by ``tests/verify_control_r5_margins.py`` (a gate-sized subset). Every loop is a
python-control object built from a seed; the oracle (``control_r5_oracle``) reads the data
back from that object, so it sees exactly what the module is handed.
"""

from __future__ import annotations

import math
import warnings
from fractions import Fraction as Fr

import control as ct
import control_r5_oracle as O
import numpy as np
import scipy.signal as sig

# ------------------------------------------------------------------------------------------
# families
# ------------------------------------------------------------------------------------------
DT_CHOICES = (0.01, 0.02, 0.05, 0.1)


def _tf(num, den, dt=None):
    return ct.tf(np.asarray(num, float), np.asarray(den, float), dt) if dt else \
        ct.tf(np.asarray(num, float), np.asarray(den, float))


def _maybe_ss(L, rng):
    if rng.random() < 0.5:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            return ct.ss(L)
    return L


def _plant_cont(rng, order, integrators):
    poles = [0.0] * integrators
    while len(poles) < order:
        if order - len(poles) >= 2 and rng.random() < 0.4:
            wn, z = 10 ** rng.uniform(-1, 1.5), rng.uniform(0.05, 0.9)
            poles += [complex(-z * wn, wn * math.sqrt(1 - z * z)),
                      complex(-z * wn, -wn * math.sqrt(1 - z * z))]
        else:
            poles.append(-10 ** rng.uniform(-1, 1.5))
    den = np.real(np.poly(poles))
    k = 10 ** rng.uniform(-1, 1) * abs(den[-1] if den[-1] else 1.0)
    return [k], den


def tustin_pid(seed):
    """Discrete PID (Tustin integrator at z = 1; derivative unfiltered at z = -1 or filtered)
    around a ZOH plant of order 1-3 (some with an integrator). Gains low or high."""
    rng = np.random.default_rng(seed)
    dt = float(rng.choice(DT_CHOICES))
    order = int(rng.integers(1, 4))
    num, den = _plant_cont(rng, order, int(rng.random() < 0.35))
    nd, dd, _ = sig.cont2discrete((num, den), dt, method="zoh")
    nd = np.trim_zeros(np.ravel(nd), "f")
    P = _tf(nd if nd.size else [0.0], dd, dt)
    hi = rng.random() < 0.5
    g = 10 ** (rng.uniform(0.0, 1.5) if hi else rng.uniform(-3.0, -1.0))
    kp, ki, kd = g * rng.uniform(0.2, 2), g * rng.uniform(0.05, 2), g * rng.uniform(0, 0.5)
    z = ct.tf([1, 0], [1], dt)
    C = kp + ki * dt / 2 * (z + 1) / (z - 1)
    mode = rng.integers(0, 3)
    if mode == 0:  # unfiltered Tustin derivative: pole at z = -1
        C = C + kd * 2 / dt * (z - 1) / (z + 1)
    elif mode == 1:
        tf_ = dt * rng.uniform(1, 10)
        C = C + kd * (z - 1) / ((dt / 2 + tf_) * z + (dt / 2 - tf_)) * 2
    L = ct.minreal(C * P, verbose=False) if rng.random() < 0.2 else C * P
    return _maybe_ss(L, rng), {"mode": int(mode), "hi": bool(hi)}


def cont_pid(seed):
    """Continuous PID with filtered derivative around plants with 0-2 integrators."""
    rng = np.random.default_rng(seed)
    order = int(rng.integers(1, 4))
    num, den = _plant_cont(rng, order, int(rng.integers(0, 3)) if order > 1 else 1)
    P = _tf(num, den)
    g = 10 ** rng.uniform(-3, 1.5)
    s = ct.tf("s")
    C = g * (rng.uniform(0.2, 2) + rng.uniform(0.05, 2) / s)
    if rng.random() < 0.6:
        C = C + g * rng.uniform(0, 1) * s / (rng.uniform(0.01, 0.5) * s + 1)
    return _maybe_ss(C * P, rng), {}


def _rand_stable_poles(rng, n, dt):
    out = []
    while len(out) < n:
        if n - len(out) >= 2 and rng.random() < 0.5:
            if dt:
                r, th = rng.uniform(0.2, 0.999), rng.uniform(0.01, math.pi * 0.99)
                out += [r * complex(math.cos(th), math.sin(th)),
                        r * complex(math.cos(th), -math.sin(th))]
            else:
                wn, z = 10 ** rng.uniform(-1.5, 2), 10 ** rng.uniform(-3, -0.05)
                out += [complex(-z * wn, wn * math.sqrt(1 - z * z)),
                        complex(-z * wn, -wn * math.sqrt(1 - z * z))]
        else:
            out.append(rng.uniform(-0.99, 0.999) if dt else -10 ** rng.uniform(-1.5, 2))
    return out


def _gain_to_band(num, den, dt, rng):
    """Scale ``num`` so that ``max |L|`` lands in 10^[-0.5, 0.8] on a grid."""
    w = np.geomspace(1e-3, (math.pi / dt) * 0.999 if dt else 1e3, 400)
    z = np.exp(1j * w * dt) if dt else 1j * w
    with np.errstate(all="ignore"):
        m = np.nanmax(np.abs(np.polyval(num, z) / np.polyval(den, z)))
    if not np.isfinite(m) or m == 0:
        return num
    return np.asarray(num) * 10 ** rng.uniform(-0.5, 0.8) / m


def modal(seed):
    rng = np.random.default_rng(seed)
    dt = float(rng.choice(DT_CHOICES)) if rng.random() < 0.5 else None
    n = int(rng.integers(1, 13))
    poles = _rand_stable_poles(rng, n, dt)
    zeros = _rand_stable_poles(rng, int(rng.integers(0, n)), dt) if rng.random() < 0.7 else []
    den = np.real(np.poly(poles))
    num = np.real(np.poly(zeros)) if zeros else np.array([1.0])
    num = _gain_to_band(num, den, dt, rng)
    L = _tf(num, den, dt)
    if rng.random() < 0.5:  # dense similarity of a modal realisation
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            S = ct.ss(L)
            T = rng.normal(size=(n, n)) + np.eye(n) * rng.uniform(0, 3)
            if abs(np.linalg.cond(T)) < 1e6:
                Ti = np.linalg.inv(T)
                S = ct.ss(Ti @ S.A @ T, Ti @ S.B, S.C @ T, S.D, dt or 0)
            return S, {"n": n}
    return L, {"n": n}


def companion_tf(seed):
    rng = np.random.default_rng(seed)
    dt = float(rng.choice(DT_CHOICES)) if rng.random() < 0.5 else None
    n = int(rng.integers(1, 16))
    den = np.real(np.poly(_rand_stable_poles(rng, n, dt)))
    num = rng.normal(size=int(rng.integers(1, n + 1)))
    num = _gain_to_band(num, den, dt, rng)
    L = _tf(num, den, dt)
    if rng.random() < 0.25:  # nonzero feedthrough
        L = L + rng.choice([-1, 1]) * rng.uniform(0.01, 0.99)
    return _maybe_ss(L, rng), {"n": n}


def boundary_poles(seed):
    """Poles at s = 0 or z = +-1 (1-2 of them), zeros at z = +-1, plus random modes."""
    rng = np.random.default_rng(seed)
    dt = float(rng.choice(DT_CHOICES)) if rng.random() < 0.6 else None
    n0 = int(rng.integers(0, 8))
    poles = _rand_stable_poles(rng, n0, dt)
    if dt:
        poles += [1.0] * int(rng.integers(0, 3)) + [-1.0] * int(rng.integers(0, 2))
        if len(poles) == n0:
            poles.append(1.0)
        zeros = [1.0] * int(rng.integers(0, 2)) + [-1.0] * int(rng.integers(0, 2))
    else:
        poles += [0.0] * int(rng.integers(1, 3))
        zeros = []
    zeros += list(_rand_stable_poles(rng, int(rng.integers(0, max(1, len(poles) - len(zeros)))),
                                     dt))
    zeros = zeros[: len(poles)]
    den = np.real(np.poly(poles))
    num = np.real(np.poly(zeros)) if zeros else np.array([1.0])
    num = num * 10 ** rng.uniform(-3, 1)
    return _maybe_ss(_tf(num, den, dt), rng), {}


def d_near_one(seed):
    rng = np.random.default_rng(seed)
    dt = float(rng.choice(DT_CHOICES)) if rng.random() < 0.5 else None
    n = int(rng.integers(1, 9))
    den = np.real(np.poly(_rand_stable_poles(rng, n, dt)))
    num = _gain_to_band(rng.normal(size=n), den, dt, rng) * 10 ** rng.uniform(-3, 0)
    d = float(rng.choice([-1, 1])) * (1 - 2.0 ** -int(rng.integers(1, 50)))
    if rng.random() < 0.1:
        d = float(rng.choice([-1.0, 1.0]))
    L = _tf(num, den, dt) + d
    return _maybe_ss(L, rng), {"D": d}


def near_cancel(seed):
    rng = np.random.default_rng(seed)
    dt = float(rng.choice(DT_CHOICES)) if rng.random() < 0.5 else None
    n = int(rng.integers(2, 11))
    poles = _rand_stable_poles(rng, n, dt)
    k = int(rng.integers(0, n))
    p = poles[k]
    eps = 10 ** -rng.uniform(4, 13)
    zeros = [p + eps * (1 if rng.random() < 0.5 else -1) * (1 + 0j)]
    if abs(np.imag(p)) > 0:
        zeros.append(np.conj(zeros[0]))
    zeros += _rand_stable_poles(rng, int(rng.integers(0, max(1, n - len(zeros)))), dt)
    zeros = zeros[:n]
    den = np.real(np.poly(poles))
    num = _gain_to_band(np.real(np.poly(zeros)), den, dt, rng)
    return _maybe_ss(_tf(num, den, dt), rng), {}


def clustered(seed):
    rng = np.random.default_rng(seed)
    dt = float(rng.choice(DT_CHOICES)) if rng.random() < 0.5 else None
    m = int(rng.integers(2, 7))
    base = _rand_stable_poles(rng, 2, dt)
    eps = 10 ** -rng.uniform(3, 8)
    poles = []
    for i in range(m):
        poles += [base[0] + eps * i, np.conj(base[0] + eps * i)] if abs(np.imag(base[0])) \
            else [base[0] * (1 + eps * i)]
    den = np.real(np.poly(poles))
    num = _gain_to_band(rng.normal(size=int(rng.integers(1, len(poles) + 1))), den, dt, rng)
    return _maybe_ss(_tf(num, den, dt), rng), {}


def spread(seed):
    """Dense state space with entries N(0,1) 2^k, k in [-e, e], e <= 60, n <= 12."""
    rng = np.random.default_rng(seed)
    dt = float(rng.choice(DT_CHOICES)) if rng.random() < 0.5 else None
    n = int(rng.integers(1, 13))
    e = int(rng.integers(5, 61))
    A = rng.normal(size=(n, n)) * 2.0 ** rng.integers(-e, e + 1, (n, n))
    if dt:
        A = A / (np.max(np.abs(np.linalg.eigvals(A))) * rng.uniform(1.0, 1.5) + 1e-300)
    else:
        A = A - np.eye(n) * (np.max(np.abs(np.linalg.eigvals(A))) * rng.uniform(0.0, 1.2))
    B = rng.normal(size=(n, 1)) * 2.0 ** rng.integers(-e, e + 1, (n, 1))
    C = rng.normal(size=(1, n)) * 2.0 ** rng.integers(-e, e + 1, (1, n))
    D = rng.normal() if rng.random() < 0.3 else 0.0
    return ct.ss(A, B, C, D, dt or 0), {"e": e}


def high_order(seed):
    rng = np.random.default_rng(seed)
    dt = float(rng.choice(DT_CHOICES)) if rng.random() < 0.5 else None
    n = int(rng.integers(13, 21))
    den = np.real(np.poly(_rand_stable_poles(rng, n, dt)))
    zeros = _rand_stable_poles(rng, int(rng.integers(0, n)), dt)
    num = _gain_to_band(np.real(np.poly(zeros)) if zeros else [1.0], den, dt, rng)
    return _maybe_ss(_tf(num, den, dt), rng), {"n": n}


def balance_edge(seed):
    """Realisations whose diagonal balancing would under/overflow (R4-D5), or be exact."""
    rng = np.random.default_rng(seed)
    dt = float(rng.choice(DT_CHOICES)) if rng.random() < 0.5 else None
    n = int(rng.integers(2, 7))
    kind = int(rng.integers(0, 4))
    A = rng.normal(size=(n, n)) * 0.3
    A -= np.eye(n) * (1.0 if not dt else -0.0)
    if dt:
        A /= max(1.0, 1.5 * np.max(np.abs(np.linalg.eigvals(A))))
    B = rng.normal(size=(n, 1))
    C = rng.normal(size=(1, n))
    i, j = rng.integers(0, n, 2)
    if kind == 0:  # huge/tiny off-diagonal pair: balancing scales by ~2^±500
        A[i, (i + 1) % n] = 2.0 ** int(rng.integers(400, 1000))
        A[(i + 1) % n, i] = 2.0 ** -int(rng.integers(400, 1000))
    elif kind == 1:  # subnormal entries in B / C
        B[i, 0] = 2.0 ** -int(rng.integers(1023, 1070))
        C[0, j] = 2.0 ** int(rng.integers(500, 1000))
    elif kind == 2:  # entries near DBL_MAX and the smallest normal
        A[i, j] = 2.0 ** 1020 * rng.uniform(1, 1.9)
        B[(i + 1) % n, 0] = 2.0 ** -1020
    # kind 3: ordinary data (balancing exact)
    return ct.ss(A, B, C, 0.0, dt or 0), {"kind": kind}


def _balancing_inexact(A, B, C):
    """Own check: would scipy's power-of-two balancing round any entry (subnormal, zero, inf)?"""
    import scipy.linalg as sla

    with np.errstate(all="ignore"):
        _, sc = sla.matrix_balance(A, permute=False, separate=True)
        s = np.asarray(sc[0], float)
        outs = [(A, A / s[:, None] * s[None, :]), (B, B / s[:, None]), (C, C * s[None, :])]
    tiny = np.finfo(float).tiny
    for x, y in outs:
        if not np.all(np.isfinite(y)):
            return True
        nz = x != 0
        if np.any((np.abs(y) < tiny) & nz) or np.any((np.abs(x) < tiny) & nz):
            return True
    return False


def balance_uf(seed):
    """Realisations whose balancing would under/overflow (R4-D5): a pair of off-diagonal
    entries 2^(+-k) forces scales near 2^(+-k/2), and B / C entries sit where the scaled
    value leaves the normal range. Redrawn until my own check says balancing is inexact."""
    rng = np.random.default_rng(seed)
    dt = float(rng.choice(DT_CHOICES)) if rng.random() < 0.5 else None
    for _ in range(200):
        n = int(rng.integers(2, 9))
        A = rng.normal(size=(n, n)) * 0.3
        if dt:
            A /= max(1.0, 1.5 * np.max(np.abs(np.linalg.eigvals(A))))
        else:
            A -= np.eye(n)
        B = rng.normal(size=(n, 1))
        C = rng.normal(size=(1, n))
        i = int(rng.integers(0, n - 1))
        k = int(rng.integers(100, 1000))
        A[i, i + 1] = 2.0 ** k * rng.uniform(1, 2)
        A[i + 1, i] = 2.0 ** -k * rng.uniform(1, 2)
        side = rng.integers(0, 3)
        e = -int(rng.integers(1022 - k // 2 - 30, 1075))
        if side == 0:
            B[i, 0] = 2.0 ** max(e, -1074)
        elif side == 1:
            C[0, i + 1] = 2.0 ** max(e, -1074)
        else:
            A[int(rng.integers(0, n)), i] = 2.0 ** max(e, -1074)
        if _balancing_inexact(A, B, C):
            return ct.ss(A, B, C, 0.0, dt or 0), {"k": k, "side": int(side)}
    raise RuntimeError("no inexact-balancing draw")


FAMILIES = {
    "tustin_pid": tustin_pid, "cont_pid": cont_pid, "modal": modal,
    "companion_tf": companion_tf, "boundary_poles": boundary_poles, "d_near_one": d_near_one,
    "near_cancel": near_cancel, "clustered": clustered, "spread": spread,
    "high_order": high_order, "balance_edge": balance_edge, "balance_uf": balance_uf,
}


# ------------------------------------------------------------------------------------------
# data as handed in, and the oracle's view of it
# ------------------------------------------------------------------------------------------
def dt_of(L):
    return None if L.dt in (0, None) or L.dt is True else float(L.dt)


def oracle_tf(L):
    if isinstance(L, ct.TransferFunction):
        return O.tf_from_coeffs(np.ravel(L.num[0][0]), np.ravel(L.den[0][0]))
    A = np.asarray(L.A, float)
    n = A.shape[0]
    return O.tf_from_ss(A.tolist(), np.asarray(L.B, float).reshape(n).tolist(),
                        np.asarray(L.C, float).reshape(n).tolist(),
                        float(np.asarray(L.D).ravel()[0]))


def order_of(L):
    if isinstance(L, ct.TransferFunction):
        d = np.trim_zeros(np.ravel(L.den[0][0]), "f")
        return d.size - 1
    return int(np.asarray(L.A).shape[0])


# ------------------------------------------------------------------------------------------
# comparison
# ------------------------------------------------------------------------------------------
PEAK_TIGHT = Fr(3, 10 ** 10)


def _in(lo_o, hi_o, lo_m, hi_m):
    """Oracle bounds inside the module's (exact rational comparison; inf allowed)."""
    def le(a, b):  # a <= b with floats possibly inf
        if isinstance(a, float) and math.isinf(a):
            return a < 0 or (isinstance(b, float) and math.isinf(b) and b > 0)
        if isinstance(b, float) and math.isinf(b):
            return b > 0
        return Fr(a) <= Fr(b)
    return le(lo_m, lo_o) and le(hi_o, hi_m)


def compare(L, lti, fr):
    """Run module and oracle on ``L``; return a dict of counts and issue strings."""
    import time

    dt = dt_of(L)
    res = {"issues": [], "n": order_of(L), "dt": dt}
    t0 = time.perf_counter()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        cr = lti.crossovers(L)
        mg = lti.loop_margins(L)
        r = fr.realisation(L)
        st_m = fr.closed_loop_stable(r)
        lp = r.rational()
    res["t_module"] = time.perf_counter() - t0
    res["method"] = cr.method
    res["flags"] = sorted({(f["code"], f.get("reason")) for f in cr.flags}
                          | {(f["code"], f.get("reason")) for f in mg.flags})
    t0 = time.perf_counter()
    num, den = oracle_tf(L)
    if lp is not None and not O.same_tf(list(lp.num), list(lp.den), num, den):
        res["issues"].append("tf_mismatch")
    if cr.method != "exact":
        res["issues"].append(f"not_exact:{res['flags']}")
        res["t_oracle"] = time.perf_counter() - t0
        return res
    oc = O.crossings(num, den, dt)
    # degeneracies
    reasons = [f.get("reason") for f in cr.flags if f["code"] == "crossing_unresolved"]
    exp = []
    if oc["identically_one"]:
        exp.append("identically_one")
    if oc["identically_real"]:
        exp.append("identically_real")
    exp += ["tangency"] * (oc["gain_tangent"] + oc["phase_tangent"])
    if sorted(reasons) != sorted(exp):
        res["issues"].append(f"flags:{sorted(reasons)}!={sorted(exp)}")
    # gain crossings
    mg_w, mg_b, mg_pm = cr.omega_gc, cr.omega_gc_bounds, cr.pm_bounds
    res["n_gain"] = len(oc["gain"])
    if len(mg_w) != len(oc["gain"]):
        res["issues"].append(f"gain_count:{len(mg_w)}!={len(oc['gain'])}")
    else:
        for k, c in enumerate(oc["gain"]):
            if not _in(c["w"][0], c["w"][1], float(mg_b[k, 0]), float(mg_b[k, 1])):
                res["issues"].append(f"gain_bracket:{k}")
            lo, hi = float(mg_pm[k, 0]), float(mg_pm[k, 1])
            plo, phi = c["margin"]
            sh = 360 * round((float(plo + phi) / 2 - (lo + hi) / 2) / 360)
            if not _in(plo - sh, phi - sh, lo, hi):
                res["issues"].append(f"pm_enclosure:{k}:{float(plo)}:{lo}:{hi}")
    # phase crossings
    mp_w, mp_b, mp_gm = cr.omega_pc, cr.omega_pc_bounds, cr.gm_bounds
    res["n_phase"] = len(oc["phase"])
    if len(mp_w) != len(oc["phase"]):
        res["issues"].append(f"phase_count:{len(mp_w)}!={len(oc['phase'])}")
    else:
        for k, c in enumerate(oc["phase"]):
            if c.get("endpoint"):
                ok = float(mp_b[k, 0]) == float(mp_b[k, 1]) == (
                    0.0 if c["w"][0] == 0 else math.inf if c["w"][0] == math.inf
                    else math.pi / dt)
            else:
                ok = _in(c["w"][0], c["w"][1], float(mp_b[k, 0]), float(mp_b[k, 1]))
            if not ok:
                res["issues"].append(f"phase_bracket:{k}")
            if not _in(c["margin"][0], c["margin"][1], float(mp_gm[k, 0]), float(mp_gm[k, 1])):
                res["issues"].append(f"gm_enclosure:{k}")
    # stability
    st_o = O.stable(O.padd(num, den), dt)
    res["stable"] = st_o
    if st_o != bool(st_m) or st_m is None:
        if not (st_m is None and len(O.padd(num, den)) < len(den)):
            res["issues"].append(f"stability:{st_m}!={st_o}")
    if st_o and st_m:
        res["issues"] += check_peaks(num, den, dt, mg)
    res["t_oracle"] = time.perf_counter() - t0
    return res


def check_peaks(num, den, dt, mg):
    issues = []
    q = O.padd(num, den)
    fallback = {f["message"].split(":")[0] for f in mg.flags
                if f["code"] == "unverified" and f.get("kind") == "peak"}
    if any(f["code"] == "peak_failed" for f in mg.flags):  # flagged, values not available
        return ["fallback:peak_failed"]
    for name, P, Q, val, up in (
            ("Ms", den, q, mg.ms, mg.ms_upper), ("Mt", num, q, mg.mt, mg.mt_upper)):
        if name in fallback:  # flagged float fallback (R4-D3 contract): recorded, not judged
            issues.append(f"fallback:{name}")
            continue
        lo, hi = O.sup_ratio(P, Q, dt)
        if not (math.isfinite(up) and up > 0) and hi > 0:
            issues.append(f"{name}_upper_not_positive:{up}")
            continue
        if Fr(up) < lo:
            issues.append(f"{name}_upper_below_sup:{up}<{float(lo)}")
        if Fr(val) > hi:
            issues.append(f"{name}_value_above_sup:{val}>{float(hi)}")
        if hi > 0 and (Fr(up) - lo > PEAK_TIGHT * lo or hi - Fr(val) > PEAK_TIGHT * hi):
            issues.append(f"{name}_loose:{val}:{up}:{float(lo)}")
    # |S - 1/2| = |(D - N) / (2 (N + D))| through the disk margin's alpha bounds
    lo, hi = O.sup_ratio(O.psub(den, num), O.pscale(q, 2), dt)
    a_lo, a_hi = mg.disk.alpha_bounds
    if "disk margin" in fallback:
        issues.append("fallback:disk")
    elif lo > 0:
        if not (Fr(a_lo) <= 1 / hi and (math.isinf(a_hi) or 1 / lo <= Fr(a_hi))):
            issues.append(f"alpha_bounds:{a_lo}:{a_hi}:{float(1 / hi)}")
        if Fr(a_hi) - Fr(a_lo) > 4 * PEAK_TIGHT * Fr(a_lo):
            issues.append(f"alpha_loose:{a_lo}:{a_hi}")
    if not fallback and (mg.disk.method != "exact" or mg.disk.flags or mg.method != "exact"):
        issues.append(f"peak_flags:{mg.disk.method}:{mg.disk.flags}")
    return issues
