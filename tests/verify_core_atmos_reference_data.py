"""Provenance of ``crates/aeroforge-core/tests/data/core_atmos_scipy_reference.json``.

Re-runs ``validation/scripts/core_atmos_scipy_reference.py`` (SciPy/NumPy from the project lock)
and compares with the committed file. Closed-form and direct results (rotations, tableau,
Gauss–Legendre, brentq, interpolation, finite differences, quad) must agree to 1e-12 relative;
long ODE runs and iterative solvers, which can amplify one-ulp libm differences between
platforms, to 1e-6 relative (absolute 1e-12 for values near zero).

Where a relative test does not fit the quantity, the bound is the rounding scale of the
quantity itself (another platform's libm, BLAS or LAPACK rounds differently):

* rotations: absolute 1e-15. Every entry is a few products and sums of sines and cosines, at
  most 1 in magnitude, so a one-ulp libm difference moves it by a few 1e-16 absolute: an
  entry near zero (the Windows x64 run: 5.5e-4, moved 6.1e-16) cannot keep 1e-12 relative.
  ``verify_core_atmos_benchmarks.rs`` checks the crate against these at 2e-15 absolute.
* Gauss–Legendre weights (NumPy ``leggauss``, SciPy ``roots_legendre``): twice the committed
  weights' own relative error against 40-digit values (``core_reference.json``; for an n it
  lacks, computed here with ``decimal``). Both take their nodes from eigenvalue solves or
  asymptotic formulas that each platform's LAPACK and libm round differently, and are
  accurate only to that level (n = 100: 9.3e-12, n = 1000: 1.8e-8 relative), so two
  platforms' weights may differ by up to twice it (the Windows x64 run: 7.2e-12 at n = 100,
  2.4e-9 at n = 500). The Rust check allows the reference's own error against the 40-digit
  value for the same reason.
* QUADPACK error estimates (``abserr``): absolute 4ε|I| + 1e-15. Each is a difference of two
  quadrature sums, floored at 50ε∫|f|, so it carries rounding error of order ε∫|f| (the
  Windows x64 run: inv_sqrt 3.8e-15 against 5.8e-15). The Rust check adds it to a budget
  that already holds 4ε|I| + 1e-15.
* 3-point finite differences: the rounding bound of a central difference,
  8ε(m(x+h) + m(x−h))/(2h) + 8ε|d| with SciPy's step h = ε^(1/3)·max(1, |x|), where m is
  the sum of the magnitudes of the terms whose libm values may differ by an ulp (|f| for a
  single term): a one-ulp change of a term of f(x ± h) moves the quotient by about ε·m/h.
  Examples from the Windows runs: exp at 2.5 moved 4.8e-12 relative against a bound of
  1.2e-10; the gradient at point 2, whose terms (0.16, −0.99, 0.80) cancel to −0.024, moved
  9.2e-12 against 5.7e-10.
* Arenstorf orbit end-point errors (``err``, ``dop853_closure``): absolute 5e-9. Each is
  max|y(T) − y₀| over a state of order 1, so it moves by at most as much as y(T) does; with
  one-ulp perturbations of every right-hand-side evaluation, y(T) moved by up to 7.3e-10
  (RK45, tol 1e-12) and the DOP853 closure by 2.7e-10 (macOS, five seeds). The Rust check
  compares the crate's error with 10 times SciPy's (smallest: 3.9e-8).
"""

from __future__ import annotations

import importlib.util
import json
import math
from decimal import Decimal, localcontext
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "validation/scripts/core_atmos_scipy_reference.py"
MPMATH = ROOT / "crates/aeroforge-core/tests/data/core_reference.json"
LOOSE = ("arenstorf", "vdp5", "least_squares", "systems")
EPS = 2.0**-52


def _load():
    spec = importlib.util.spec_from_file_location("core_atmos_scipy_reference", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _c10_bound(fp: float, fm: float, h: float, d: float) -> float:
    return 8.0 * EPS * (abs(fp) + abs(fm)) / (2.0 * abs(h)) + 8.0 * EPS * abs(d)


def _vec_terms(x) -> list[float]:
    """Term magnitudes of the script's ``vec_fun`` components."""
    return [abs(x[0] * x[0] * x[1]) + abs(math.sin(x[2])),
            abs(math.exp(x[0] * x[2])) + abs(x[1] ** 3)]


def _scal_terms(x) -> float:
    """Term magnitude of the script's ``scal_fun``."""
    return abs(x[0] * x[0] * x[1]) + abs(math.sin(x[2])) + abs(math.exp(0.3 * x[0] * x[2]))


def _numdiff_bounds(mod, nd: dict) -> dict[str, float]:
    """Absolute bound per finite-difference value (path → bound)."""
    out: dict[str, float] = {}
    step = EPS ** (1.0 / 3.0)
    for name, rows in nd["derivative"].items():
        f = mod.SCALAR_FUNS[name]
        for i, (x, d) in enumerate(rows):
            h = step * max(1.0, abs(x))
            out[f"/numdiff/derivative/{name}[{i}][1]"] = _c10_bound(f(x + h), f(x - h), h, d)
    for k, p in enumerate(nd["points"]):
        for c in range(3):
            h = step * max(1.0, abs(p[c]))
            pp, pm = list(p), list(p)
            pp[c] += h
            pm[c] -= h
            vp, vm = _vec_terms(pp), _vec_terms(pm)
            for i in range(2):
                out[f"/numdiff/jacobian[{k}][{3 * i + c}]"] = _c10_bound(
                    vp[i], vm[i], h, nd["jacobian"][k][3 * i + c])
            out[f"/numdiff/gradient[{k}][{c}]"] = _c10_bound(
                _scal_terms(pp), _scal_terms(pm), h, nd["gradient"][k][c])
    return out


def _gl_weights_40(nodes: list[float]) -> list[Decimal]:
    """Gauss–Legendre weights to about 40 digits: Newton on the Legendre recurrence from the
    given float nodes (quadratic convergence from 1e-15), then w = 2/((1 − x²)P'ₙ(x)²)."""
    n = len(nodes)
    out = []
    with localcontext() as ctx:
        ctx.prec = 50
        for x0 in nodes:
            x = Decimal(x0)
            for it in range(4):
                p0, p1 = Decimal(1), x
                for k in range(1, n):
                    p0, p1 = p1, ((2 * k + 1) * x * p1 - k * p0) / (k + 1)
                dp = n * (x * p1 - p0) / (x * x - 1)
                if it < 3:
                    x -= p1 / dp
            out.append(2 / ((1 - x * x) * dp * dp))
    return out


def _weight_bounds(quad: dict) -> dict[str, float]:
    """Relative bound per Gauss–Legendre weight set: twice the committed weights' largest
    relative error against 40-digit values (path prefix → bound)."""
    mp = json.loads(MPMATH.read_text())["gauss_legendre"]
    out: dict[str, float] = {}
    for key in ("leggauss", "roots_legendre"):
        for n, v in quad[key].items():
            w, nn = v["w"], int(n)
            if n in mp:
                ref = {i: float(wm) for k, wm in enumerate(mp[n]["w"]) for i in (nn - 1 - k, k)}
            else:
                ref = {i: float(wm) for i, wm in enumerate(_gl_weights_40(v["x"]))}
            err = max(abs(w[i] - wm) / wm for i, wm in ref.items())
            out[f"/quadrature/{key}/{n}/w["] = 2.0 * err
    return out


def _tolerance(path: str, extra: dict[str, float], weights: dict[str, float],
               integrals: dict[str, float]) -> tuple[float, float]:
    """``(rel_tol, abs_tol)`` for the value at ``path``."""
    loose = any(f"/{k}" in path for k in LOOSE)
    rel, ab = (1e-6, 1e-12) if loose else (1e-12, 1e-300)
    if path.startswith("/rotation/"):
        ab = max(ab, 1e-15)
    elif path.startswith("/integrate/arenstorf/") and path.endswith(("/err", "dop853_closure")):
        ab = max(ab, 5e-9)
    elif path.startswith("/quadrature/adaptive/") and path.endswith("/abserr"):
        ab = max(ab, 4.0 * EPS * abs(integrals[path[: -len("abserr")] + "value"]) + 1e-15)
    elif path in extra:
        ab = max(ab, extra[path])
    else:
        for prefix, r in weights.items():
            if path.startswith(prefix):
                rel = max(rel, r)
    return rel, ab


def _diff(a, b, path, out, tol=lambda path: (1e-12, 1e-300)):
    if isinstance(a, dict):
        assert set(a) == set(b), path
        for k in a:
            _diff(a[k], b[k], f"{path}/{k}", out, tol)
    elif isinstance(a, list):
        assert len(a) == len(b), path
        for i, (x, y) in enumerate(zip(a, b, strict=True)):
            _diff(x, y, f"{path}[{i}]", out, tol)
    elif isinstance(a, bool) or isinstance(a, str):
        if not path.endswith("SOURCE"):
            assert a == b, path
    elif (
        isinstance(a, int)
        and isinstance(b, int)
        and not path.endswith(("iterations", "steps", "nfev"))
    ):
        assert a == b, path
    elif isinstance(a, (int, float)):
        if path.endswith(("iterations", "steps", "nfev")):
            return
        rel, ab = tol(path)
        if not math.isclose(a, b, rel_tol=rel, abs_tol=ab):
            out.append(f"{path}: {a!r} vs {b!r} (rel {rel:.1e}, abs {ab:.1e})")


def test_scipy_reference_file_is_reproducible():
    mod = _load()
    fresh = mod.build()
    committed = json.loads(mod.OUT.read_text())
    extra = _numdiff_bounds(mod, committed["numdiff"])
    weights = _weight_bounds(committed["quadrature"])
    integrals = {f"/quadrature/adaptive/{k}/value": v["value"]
                 for k, v in committed["quadrature"]["adaptive"].items()}
    bad: list[str] = []
    _diff(committed, json.loads(json.dumps(fresh)), "", bad,
          lambda path: _tolerance(path, extra, weights, integrals))
    assert not bad, f"{len(bad)} differences:\n" + "\n".join(bad)
