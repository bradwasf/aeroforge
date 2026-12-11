"""Round-3 verifier (PR #41): LE-radius claim on an own nose family with exact |b/a| (VB-2/VB-3)
and the coverage of the claim at typical file resolutions (R3.6).

Nose family (own construction): half-thickness
    y_t(x) = a√x + b·x + (b₀ − b)·x(1 − x)⁴ … written as NACA 0012 thickness + Δb·x(1 − x)⁴,
so the nose is y = a√x + b·x + O(x²) with a = 5t·0.2969 and b = −5t·0.126 + Δb, and the exact
LE radius is r = a²/2 (the x² and higher terms enter x(y) at O(y⁴)). Δb is chosen for a target
b/a. Point sets: β ∈ [−π, π], x = (1 − cos β)/2, y = sign(β)·y_t(x); β_k = (k + off)·π/n.

Usage: uv run python validation/scripts/airfoil_import_r3_le_study.py {family|coverage|floors}
"""

from __future__ import annotations

import collections
import math
import sys
from pathlib import Path

import numpy as np

from aeroforge.airfoil import normalise_coordinates, repanel
from aeroforge.airfoil.repanel import LE_KINK_RATIO_MAX

T = 0.12
A = 5 * T * 0.2969
B0 = -5 * T * 0.1260


def yt(x: np.ndarray, ba: float) -> np.ndarray:
    db = ba * A - B0
    return 5 * T * (0.2969 * np.sqrt(x) - 0.1260 * x - 0.3516 * x**2 + 0.2843 * x**3
                    - 0.1015 * x**4) + db * x * (1 - x) ** 4


def loop(ba: float, n: int, off: float, jitter: float = 0.0, seed: int = 0) -> np.ndarray | None:
    k = np.arange(-n, n + 1, dtype=float) + off
    if jitter:
        k = k + np.random.default_rng(seed).uniform(-jitter, jitter, k.size)
    b = np.clip(k * math.pi / n, -math.pi, math.pi)
    b[0], b[-1] = math.pi, -math.pi  # TE upper first (β from +π to −π: Selig order)
    b = np.unique(b)[::-1]
    x = 0.5 * (1 - np.cos(b))
    y = np.sign(b) * yt(x, ba)
    if np.any(yt(np.linspace(1e-6, 1, 20001), ba) <= 0):
        return None  # not a valid section
    return np.column_stack([x, y])


def family() -> None:
    bas = [-1.0, -0.8, -0.6, -0.5, -0.47, -0.45, -0.4244, -0.4, -0.3, -0.2, 0.0, 0.2, 0.4,
           0.45, 0.5, 0.6, 0.8, 1.0, 1.5]
    stats = collections.defaultdict(lambda: [0, 0, 0.0, 0.0])  # cases, resolved, pres, acc
    viol = []
    est = collections.defaultdict(list)
    for ba in bas:
        r_ex = A * A / 2
        for n in (40, 60, 80, 100, 140, 200, 300):
            for off, jit in ((0.0, 0.0), (0.25, 0.0), (0.5, 0.0), (0.0, 0.2)):
                p = loop(ba, n, off, jit, seed=n)
                if p is None:
                    continue
                p = normalise_coordinates(p)[0]
                for m in (161, 241, 401):
                    for sp in ("cosine", "curvature"):
                        rp = repanel(p, m, sp)
                        le = rp.preserved["le_radius"]
                        s = stats[ba]
                        s[0] += 1
                        est[ba].append(rp.le_kink_ratio[0])
                        if not le["resolved"]:
                            if le["ok"]:
                                viol.append((ba, n, off, jit, m, sp, "unresolved but ok"))
                            continue
                        s[1] += 1
                        pres = abs(le["delta"])
                        acc = max(abs(rp.before.le_radius / r_ex - 1),
                                  abs(rp.after.le_radius / r_ex - 1))
                        s[2], s[3] = max(s[2], pres), max(s[3], acc)
                        if pres > 0.02 or acc > 0.0186:
                            viol.append((ba, n, off, jit, m, sp, pres, acc,
                                         rp.le_kink_ratio, rp.le_h_over_r))
    print(f"guard LE_KINK_RATIO_MAX = {LE_KINK_RATIO_MAX}")
    print(f"{'b/a':>7s} {'cases':>6s} {'resolved':>8s} {'worst pres':>10s} {'worst acc':>9s} "
          f"{'est |b/a| min..max':>20s}")
    for ba in bas:
        if ba not in stats:
            print(f"{ba:7.4f}  (not a valid section)")
            continue
        c, rr, pm, am = stats[ba]
        e = np.array(est[ba])
        e = e[np.isfinite(e)]
        print(f"{ba:7.4f} {c:6d} {rr:8d} {pm:10.4%} {am:9.4%} {e.min():9.3f}..{e.max():.3f}")
    print(f"\nviolations ({len(viol)}):")
    for v in viol[:40]:
        print("  ", v)


def coverage() -> None:
    """Fraction of typical files (cosine, 40–160 points per surface) whose LE radius is
    resolved against a 161/241-node repanel (own NACA 4-digit sections)."""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from airfoil_import_r3_study import _sec, naca4_own

    rows = []
    for code, (m, p, t) in {"0006": (0, 0, .06), "0009": (0, 0, .09), "0012": (0, 0, .12),
                            "0015": (0, 0, .15), "0024": (0, 0, .24), "2412": (.02, .4, .12),
                            "4415": (.04, .4, .15), "6409": (.06, .4, .09)}.items():
        for n in (40, 60, 80, 100, 120, 160):
            pts = normalise_coordinates(_sec("x", naca4_own(m, p, t, n), "").loop)[0]
            for mm in (161, 241):
                le = repanel(pts, mm, "cosine").preserved["le_radius"]
                rows.append((code, n, mm, le["resolved"], le.get("unresolved_reason", "")))
    by = collections.defaultdict(lambda: [0, 0])
    for code, n, mm, res, _ in rows:
        by[(code, mm)][0] += 1
        by[(code, mm)][1] += res
    for (code, mm), (c, r) in sorted(by.items()):
        ns = [n for cc, n, m2, res, _ in rows if cc == code and m2 == mm and res]
        print(f"NACA {code} → {mm}: resolved {r}/{c}  (input points per surface: {ns})")
    print(f"total resolved {sum(r[3] for r in rows)}/{len(rows)}")
    why = collections.Counter(r[4].split(":")[0] + ":" + r[4].split(":")[1][:12]
                              for r in rows if not r[3])
    print("first unresolved reasons:", dict(why.most_common(6)))


def floors() -> None:
    """Re-count the two lowered coverage floors on their exact samples."""
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tests"))
    import verify_airfoil_import_r2 as V2

    from aeroforge.geometry.airfoil import naca

    n_res = n_all = 0
    reasons = collections.Counter()
    worst = 0.0
    for code in ["0006", "0012", "0018", "0024", "2412", "4415", "6409", "9412", "23012",
                 "23021"]:
        for kind in ("cos", "off25", "jit", "arcu"):
            for n in (40, 100, 220):
                p = normalise_coordinates(V2._naca_loop(code, n, kind, seed=n))[0]
                for m in (121, 161, 401):
                    for sp in ("cosine", "curvature"):
                        le = repanel(p, m, sp).preserved["le_radius"]
                        n_all += 1
                        if le["resolved"]:
                            n_res += 1
                            worst = max(worst, abs(le["delta"]))
                        else:
                            reasons[le["unresolved_reason"].split("=")[0][:20]] += 1
    print(f"verifier R2 sample: resolved {n_res}/{n_all}, worst resolved |Δ| {worst:.4%}")
    print("  unresolved, first reason:", dict(reasons))
    n_res = n_all = 0
    worst = 0.0
    for code in ["0006", "0012", "0024", "2412", "4406", "4415", "23012", "9412"]:
        for nin in (100, 200, 280):
            p = normalise_coordinates(naca(code, nin).selig())[0]
            for spacing in ("cosine", "curvature"):
                for n in (121, 122, 161, 241):
                    le = repanel(p, n, spacing).preserved["le_radius"]
                    n_all += 1
                    if le["resolved"]:
                        n_res += 1
                        worst = max(worst, abs(le["delta"]))
    print(f"round-1 implementer sample: resolved {n_res}/{n_all}, worst |Δ| {worst:.4%}")


if __name__ == "__main__":
    {"family": family, "coverage": coverage, "floors": floors}[sys.argv[1]]()
