"""Reference values from SciPy/NumPy for the core benchmark tests.

Writes ``crates/aeroforge-core/tests/data/core_atmos_scipy_reference.json``, read by
``crates/aeroforge-core/tests/verify_core_atmos_benchmarks.rs``. SciPy and NumPy are the
independent implementations; this script never imports AeroForge.

    uv run python validation/scripts/core_atmos_scipy_reference.py [--check]

``--check`` recomputes everything and compares with the committed file instead of writing it
(``tests/verify_core_atmos_reference_data.py`` runs that).

Every function evaluated here is re-implemented with the same formula in the Rust test; the
inputs (seeded) are stored in the file so both sides use identical arguments.
"""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import numpy as np
import scipy
from scipy.integrate import quad, solve_ivp
from scipy.integrate._ivp.rk import RK45, RkDenseOutput, rk_step
from scipy.interpolate import CubicSpline, RegularGridInterpolator, interp1d
from scipy.optimize import brentq, least_squares, root
from scipy.optimize._numdiff import approx_derivative
from scipy.spatial.transform import Rotation
from scipy.special import roots_legendre

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "crates/aeroforge-core/tests/data/core_atmos_scipy_reference.json"
SEED = 20261214


def rotation_refs(rng: np.random.Generator) -> dict:
    eul = []
    for _ in range(200):
        eul.append(
            [
                rng.uniform(-math.pi, math.pi),
                rng.uniform(-math.pi / 2 + 1e-3, math.pi / 2 - 1e-3),
                rng.uniform(-math.pi, math.pi),
            ]
        )
    for th in (0.0, math.pi / 2 - 1e-6, -math.pi / 2 + 1e-6):
        for ang in (0.0, math.pi, -math.pi + 1e-12):
            eul.append([ang, th, -ang])
    out_q, out_m, out_e = [], [], []
    for phi, th, psi in eul:
        r = Rotation.from_euler("ZYX", [psi, th, phi])
        out_q.append(r.as_quat(scalar_first=True).tolist())
        out_m.append(r.as_matrix().ravel().tolist())  # row-major
        z, y, x = r.as_euler("ZYX")
        out_e.append([x, y, z])
    quats = rng.normal(size=(200, 4))
    quats /= np.linalg.norm(quats, axis=1)[:, None]
    mats = [Rotation.from_quat(q, scalar_first=True).as_matrix().ravel().tolist() for q in quats]
    pairs_a = rng.normal(size=(100, 4))
    pairs_a /= np.linalg.norm(pairs_a, axis=1)[:, None]
    pairs_b = rng.normal(size=(100, 4))
    pairs_b /= np.linalg.norm(pairs_b, axis=1)[:, None]
    prods = [
        (Rotation.from_quat(a, scalar_first=True) * Rotation.from_quat(b, scalar_first=True))
        .as_quat(scalar_first=True)
        .tolist()
        for a, b in zip(pairs_a, pairs_b, strict=True)
    ]
    rv = rng.normal(size=(100, 3))
    rv *= (rng.uniform(0.0, 3.0, size=100) / np.linalg.norm(rv, axis=1))[:, None]
    exps = [Rotation.from_rotvec(v).as_quat(scalar_first=True).tolist() for v in rv]
    return {
        "euler": eul,
        "euler_quat": out_q,
        "euler_dcm": out_m,
        "euler_back": out_e,
        "quats": quats.tolist(),
        "quat_dcm": mats,
        "mul_a": pairs_a.tolist(),
        "mul_b": pairs_b.tolist(),
        "mul_ab": prods,
        "rotvec": rv.tolist(),
        "rotvec_quat": exps,
    }


# ------------------------------------------------------------------------------------- ODEs
def lorenz(t, y):
    return np.array(
        [10.0 * (y[1] - y[0]), y[0] * (28.0 - y[2]) - y[1], y[0] * y[1] - 8.0 / 3.0 * y[2]]
    )


def vdp5(t, y):
    return np.array([y[1], 5.0 * (1.0 - y[0] * y[0]) * y[1] - y[0]])


AREN_MU = 0.012277471
AREN_Y0 = [0.994, 0.0, 0.0, -2.00158510637908252240537862224]
AREN_T = 17.0652165601579625588917206249


def arenstorf(t, y):
    mu, mup = AREN_MU, 1.0 - AREN_MU
    d1 = ((y[0] + mu) ** 2 + y[1] ** 2) ** 1.5
    d2 = ((y[0] - mup) ** 2 + y[1] ** 2) ** 1.5
    return np.array(
        [
            y[2],
            y[3],
            y[0] + 2.0 * y[3] - mup * (y[0] + mu) / d1 - mu * (y[0] - mup) / d2,
            y[1] - 2.0 * y[2] - mup * y[1] / d1 - mu * y[1] / d2,
        ]
    )


def integrate_refs() -> dict:
    tab = {
        "C": RK45.C.tolist(),
        "A": RK45.A.tolist(),
        "B": RK45.B.tolist(),
        "E": RK45.E.tolist(),
        "P": RK45.P.tolist(),
    }
    steps = []
    for name, fun, y0, hs in (
        ("lorenz", lorenz, [1.0, 1.0, 1.0], (0.01, 0.05)),
        ("vdp5", vdp5, [2.0, 0.0], (0.01, 0.1)),
    ):
        for h in hs:
            y = np.array(y0)
            f = fun(0.0, y)
            K = np.empty((RK45.n_stages + 1, y.size))
            y_new, _ = rk_step(fun, 0.0, y, f, h, RK45.A, RK45.B, RK45.C, K)
            dense = RkDenseOutput(0.0, h, y, K.T.dot(RK45.P))
            thetas = [0.1, 0.25, 0.5, 0.75, 0.9]
            steps.append(
                {
                    "problem": name,
                    "y0": y0,
                    "h": h,
                    "y1": y_new.tolist(),
                    "theta": thetas,
                    "dense": [dense(th * h).tolist() for th in thetas],
                }
            )
    aren = []
    for tol in (1e-8, 1e-10, 1e-12):
        s = solve_ivp(arenstorf, (0.0, AREN_T), AREN_Y0, method="RK45", rtol=tol, atol=tol)
        err = float(np.max(np.abs(s.y[:, -1] - np.array(AREN_Y0))))
        aren.append({"tol": tol, "err": err, "steps": len(s.t) - 1, "nfev": int(s.nfev)})
    ref853 = solve_ivp(arenstorf, (0.0, AREN_T), AREN_Y0, method="DOP853", rtol=1e-14, atol=1e-14)
    aren_closure = float(np.max(np.abs(ref853.y[:, -1] - np.array(AREN_Y0))))
    vref = solve_ivp(vdp5, (0.0, 10.0), [2.0, 0.0], method="DOP853", rtol=1e-14, atol=1e-14)
    vdp_ref = vref.y[:, -1].tolist()
    vdp = []
    for tol in (1e-6, 1e-8, 1e-10):
        s = solve_ivp(vdp5, (0.0, 10.0), [2.0, 0.0], method="RK45", rtol=tol, atol=tol)
        err = float(np.max(np.abs(s.y[:, -1] - vref.y[:, -1])))
        vdp.append({"tol": tol, "err": err, "steps": len(s.t) - 1})
    return {
        "tableau": tab,
        "steps": steps,
        "arenstorf": {
            "mu": AREN_MU,
            "y0": AREN_Y0,
            "T": AREN_T,
            "rk45": aren,
            "dop853_closure": aren_closure,
        },
        "vdp5": {"t_end": 10.0, "dop853_ref": vdp_ref, "rk45": vdp},
    }


# ------------------------------------------------------------------------------- quadrature
QUAD_CASES = [
    ("sqrt", 0.0, 1.0, lambda x: math.sqrt(x)),
    ("log", 0.0, 1.0, lambda x: math.log(x)),
    ("inv_sqrt", 0.0, 1.0, lambda x: 1.0 / math.sqrt(x)),
    ("peak", 0.0, 1.0, lambda x: 1.0 / ((x - 0.3) ** 2 + 1e-4)),
    ("cos100", 0.0, 1.0, lambda x: math.cos(100.0 * x)),
    ("kink", 0.0, 1.0, lambda x: abs(x - 1.0 / 3.0)),
    ("gauss", -3.0, 3.0, lambda x: math.exp(-x * x)),
    ("xsinx", 0.0, math.pi, lambda x: x * math.sin(x)),
]


def quadrature_refs() -> dict:
    gl_np = {}
    for n in (1, 2, 3, 5, 8, 16, 20, 32, 64, 100):
        x, w = np.polynomial.legendre.leggauss(n)
        gl_np[str(n)] = {"x": x.tolist(), "w": w.tolist()}
    gl_sp = {}
    for n in (150, 500, 1000):
        x, w = roots_legendre(n)
        gl_sp[str(n)] = {"x": x.tolist(), "w": w.tolist()}
    adaptive = {}
    for name, a, b, f in QUAD_CASES:
        val, err = quad(f, a, b, epsabs=1e-13, epsrel=1e-13, limit=1000)
        adaptive[name] = {"a": a, "b": b, "value": val, "abserr": err}
    return {"leggauss": gl_np, "roots_legendre": gl_sp, "adaptive": adaptive}


# ------------------------------------------------------------------------------------ roots
def _cbrt(x: float) -> float:
    return math.copysign(abs(x) ** (1.0 / 3.0), x) if x != 0 else 0.0


BRENT_CASES = [
    ("cos_minus_x", 0.0, 1.0, lambda x: math.cos(x) - x),
    ("wallis", 2.0, 3.0, lambda x: x**3 - 2.0 * x - 5.0),
    ("triple", 0.0, 3.0, lambda x: (x - 1.0) ** 3),
    ("ninth_root", 0.0, 1.0, lambda x: float(np.cbrt(np.cbrt(x)) - np.cbrt(np.cbrt(0.5)))),
    ("tanh_cubed", 0.0, 2.0, lambda x: math.tanh(x - 0.7) ** 3),
    ("exp3", -1.0, 5.0, lambda x: math.exp(x) - 3.0),
    ("scaled", 0.0, 10.0, lambda x: 1e8 * (x - 1.2345678)),
    ("sin", 3.0, 4.0, lambda x: math.sin(x)),
]


def osborne1(x):
    t = np.arange(33, dtype=float) * 10.0
    y = 1e-1 * np.array(
        [
            8.44,
            9.08,
            9.32,
            9.36,
            9.25,
            9.08,
            8.81,
            8.5,
            8.18,
            7.84,
            7.51,
            7.18,
            6.85,
            6.58,
            6.28,
            6.03,
            5.8,
            5.58,
            5.38,
            5.22,
            5.06,
            4.9,
            4.78,
            4.67,
            4.57,
            4.48,
            4.38,
            4.31,
            4.24,
            4.2,
            4.14,
            4.11,
            4.06,
        ]
    )
    return x[0] + x[1] * np.exp(-x[3] * t) + x[2] * np.exp(-x[4] * t) - y


def meyer(x):
    t = 5.0 + 45.0 * (1.0 + np.arange(16, dtype=float))
    y = np.array(
        [
            3.478e4,
            2.861e4,
            2.365e4,
            1.963e4,
            1.637e4,
            1.372e4,
            1.154e4,
            9.744e3,
            8.261e3,
            7.03e3,
            6.005e3,
            5.147e3,
            4.427e3,
            3.82e3,
            3.307e3,
            2.872e3,
        ]
    )
    return x[0] * np.exp(x[1] / (t + x[2])) - y


def kowalik(x):
    u = np.array(
        [4.0, 2.0, 1.0, 5.0e-1, 2.5e-1, 1.67e-1, 1.25e-1, 1.0e-1, 8.33e-2, 7.14e-2, 6.25e-2]
    )
    y = np.array(
        [
            1.957e-1,
            1.947e-1,
            1.735e-1,
            1.6e-1,
            8.44e-2,
            6.27e-2,
            4.56e-2,
            3.42e-2,
            3.23e-2,
            2.35e-2,
            2.46e-2,
        ]
    )
    return x[0] * (u**2 + x[1] * u) / (u**2 + x[2] * u + x[3]) - y


LSQ_CASES = [
    ("osborne1", osborne1, [0.5, 1.5, -1.0, 1e-2, 2e-2], 33, 5.464895e-5),
    ("meyer", meyer, [2e-2, 4e3, 2.5e2], 16, 87.94585),
    ("kowalik_osborne", kowalik, [0.25, 0.39, 0.415, 0.39], 11, 3.075057e-04),
]


def rosenbrock(x):
    return np.array([10.0 * (x[1] - x[0] ** 2), 1.0 - x[0]])


def powell_singular(x):
    return np.array(
        [
            x[0] + 10.0 * x[1],
            math.sqrt(5.0) * (x[2] - x[3]),
            (x[1] - 2.0 * x[2]) ** 2,
            math.sqrt(10.0) * (x[0] - x[3]) ** 2,
        ]
    )


def helical(x):
    th = math.atan(x[1] / x[0]) / (2.0 * math.pi)
    if x[0] < 0.0:
        th += 0.5
    return np.array([10.0 * (x[2] - 10.0 * th), 10.0 * (math.hypot(x[0], x[1]) - 1.0), x[2]])


SYS_CASES = [
    ("rosenbrock", rosenbrock, [-1.2, 1.0], [1.0, 1.0]),
    ("powell_singular", powell_singular, [3.0, -1.0, 0.0, 1.0], [0.0, 0.0, 0.0, 0.0]),
    ("helical_valley", helical, [-1.0, 0.0, 0.0], [1.0, 0.0, 0.0]),
]


def roots_refs() -> dict:
    br = {}
    for name, a, b, f in BRENT_CASES:
        r, info = brentq(
            f, a, b, xtol=1e-12, rtol=4 * np.finfo(float).eps, maxiter=200, full_output=True
        )
        br[name] = {"a": a, "b": b, "root": r, "iterations": info.iterations}
    lsq = {}
    for name, fun, x0, m, fopt in LSQ_CASES:
        s = least_squares(fun, x0, method="lm", xtol=1e-15, ftol=1e-15, gtol=1e-15, max_nfev=100000)
        lsq[name] = {
            "x0": x0,
            "m": m,
            "fopt_published": fopt,
            "x": s.x.tolist(),
            "f": float(np.sum(s.fun**2)),
        }
    sys_ = {}
    for name, fun, x0, xstar in SYS_CASES:
        s = root(fun, x0, method="hybr", options={"xtol": 1e-14})
        sys_[name] = {
            "x0": x0,
            "x_closed_form": xstar,
            "x": s.x.tolist(),
            "success": bool(s.success),
        }
    return {"brent": br, "least_squares": lsq, "systems": sys_}


# ---------------------------------------------------------------------------------- interp
def interp_refs(rng: np.random.Generator) -> dict:
    sets = []
    for _ in range(5):
        dx = np.exp(rng.uniform(0.0, math.log(50.0), size=19))
        x = np.concatenate([[0.0], np.cumsum(dx)])
        x = x / x[-1] * 10.0 - 3.0
        y = np.sin(0.8 * x) + 0.1 * x * x + rng.normal(scale=0.3, size=20)
        xq = np.concatenate([x, rng.uniform(x[0], x[-1], size=480)])
        xq = np.clip(xq, x[0], x[-1])
        cs = CubicSpline(x, y, bc_type="natural")
        d = cs.derivative()
        lin = np.interp(xq, x, y)
        span = x[-1] - x[0]
        xe = np.concatenate(
            [x[0] - rng.uniform(0, 0.5 * span, 20), x[-1] + rng.uniform(0, 0.5 * span, 20)]
        )
        ext = interp1d(x, y, kind="linear", fill_value="extrapolate")(xe)
        sets.append(
            {
                "x": x.tolist(),
                "y": y.tolist(),
                "xq": xq.tolist(),
                "spline": cs(xq).tolist(),
                "spline_d": d(xq).tolist(),
                "linear": lin.tolist(),
                "xe": xe.tolist(),
                "linear_extrap": ext.tolist(),
            }
        )
    grids = []
    for nd in (1, 2, 3, 4):
        axes = []
        for _ in range(nd):
            n = int(rng.integers(3, 7))
            a = np.sort(rng.uniform(-2.0, 3.0, size=n))
            a = np.unique(a)
            axes.append(a)
        shape = tuple(len(a) for a in axes)
        vals = rng.normal(size=shape) * 3.0 + 1.0
        lo = np.array([a[0] for a in axes])
        hi = np.array([a[-1] for a in axes])
        span = hi - lo
        q = rng.uniform(lo - 0.2 * span, hi + 0.2 * span, size=(300, nd))
        rgi = RegularGridInterpolator(
            axes, vals, method="linear", bounds_error=False, fill_value=None
        )
        lin = rgi(q)
        clamp = rgi(np.clip(q, lo, hi))
        grids.append(
            {
                "axes": [a.tolist() for a in axes],
                "values": vals.ravel(order="C").tolist(),  # row-major, last axis fastest
                "q": q.tolist(),
                "linear": lin.tolist(),
                "clamp": clamp.tolist(),
            }
        )
    return {"sets": sets, "grids": grids}


# --------------------------------------------------------------------------------- numdiff
SCALAR_FUNS = {
    "sin": math.sin,
    "exp": math.exp,
    "cube": lambda x: x * x * x,
    "log1p_sq": lambda x: math.log(1.0 + x * x),
    "runge": lambda x: 1.0 / (1.0 + x * x),
}


def vec_fun(x):
    return np.array([x[0] * x[0] * x[1] + math.sin(x[2]), math.exp(x[0] * x[2]) - x[1] ** 3])


def scal_fun(x):
    return x[0] * x[0] * x[1] + math.sin(x[2]) + math.exp(0.3 * x[0] * x[2])


def numdiff_refs(rng: np.random.Generator) -> dict:
    xs = [0.0, 0.3, -1.7, 2.5, 40.0, -1000.0]
    der = {}
    for name, f in SCALAR_FUNS.items():
        rows = []
        for x in xs:
            if name == "exp" and abs(x) > 40.0:
                continue
            d = approx_derivative(
                lambda v, f=f: np.array([f(v[0])]), np.array([x]), method="3-point"
            )
            rows.append([x, float(np.ravel(d)[0])])
        der[name] = rows
    pts = rng.uniform(-1.5, 1.5, size=(5, 3)).tolist()
    jac = [approx_derivative(vec_fun, np.array(p), method="3-point").ravel().tolist() for p in pts]
    grad = [
        approx_derivative(scal_fun, np.array(p), method="3-point").ravel().tolist() for p in pts
    ]
    return {"derivative": der, "points": pts, "jacobian": jac, "gradient": grad}


def build() -> dict:
    rng = np.random.default_rng(SEED)
    return {
        "SOURCE": (
            f"Generated by validation/scripts/core_atmos_scipy_reference.py with SciPy {scipy.__version__}, "
            f"NumPy {np.__version__}; seed {SEED}. Independent implementations: scipy.spatial.transform, "
            "scipy.integrate (RK45, DOP853, quad/QUADPACK), numpy.polynomial.legendre, scipy.special, "
            "scipy.optimize (brentq, least_squares lm/MINPACK, root hybr/MINPACK, approx_derivative), "
            "scipy.interpolate."
        ),
        "rotation": rotation_refs(rng),
        "integrate": integrate_refs(),
        "quadrature": quadrature_refs(),
        "roots": roots_refs(),
        "interp": interp_refs(rng),
        "numdiff": numdiff_refs(rng),
    }


def _close(a, b, path="") -> list[str]:
    """Compare two JSON trees; floats to 1e-12 relative (platform libm differences)."""
    bad = []
    if isinstance(a, dict):
        if set(a) != set(b):
            return [f"{path}: keys differ"]
        for k in a:
            bad += _close(a[k], b[k], f"{path}/{k}")
    elif isinstance(a, list):
        if len(a) != len(b):
            return [f"{path}: lengths differ"]
        for i, (x, y) in enumerate(zip(a, b, strict=True)):
            bad += _close(x, y, f"{path}[{i}]")
    elif isinstance(a, float) or isinstance(b, float):
        if not math.isclose(float(a), float(b), rel_tol=1e-12, abs_tol=1e-300):
            bad.append(f"{path}: {a!r} != {b!r}")
    elif (
        a != b
        and not path.endswith("SOURCE")
        and not path.endswith("iterations")
        and not path.endswith("steps")
        and not path.endswith("nfev")
    ):
        bad.append(f"{path}: {a!r} != {b!r}")
    return bad


def main() -> int:
    data = build()
    if "--check" in sys.argv:
        committed = json.loads(OUT.read_text())
        bad = _close(committed, data)
        for b in bad[:20]:
            print(b)
        print(f"{len(bad)} differences")
        return 1 if bad else 0
    OUT.write_text(json.dumps(data, indent=1) + "\n")
    print(f"wrote {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
