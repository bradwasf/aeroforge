"""Independent drivers for the analyses validation tests (tests only).

AVL 3.52 and XFOIL 6.99 are the project-local builds (``.tools/bin``; ``scripts/build_avl.sh``,
``scripts/build_xfoil.sh``). They are separate GPL programs driven through files. Every parser,
keystroke script and closed form here is written for these tests and does not call the AeroForge
AVL/XFOIL adapters.
"""

from __future__ import annotations

import math
import re
import shutil
import subprocess
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[1]
AVL = REPO / ".tools" / "bin" / "avl"
XFOIL = REPO / ".tools" / "bin" / "xfoil"

_NUM = r"[-+]?(?:\d+\.\d*|\.\d+|\d+)(?:[eE][-+]?\d+)?"
_PAIR = re.compile(r"([A-Za-z][A-Za-z0-9'/]*)\s*=\s*(" + _NUM + ")")
_CTRL = re.compile(r"^\s{2,}([a-z][a-z0-9_]*)\s+=\s+(" + _NUM + r")\s*$", re.M)
_SPIRAL = re.compile(r"Clb\s+Cnr\s*/\s*Clr\s+Cnb\s*=\s*(" + _NUM + ")")


def have(exe: Path) -> bool:
    return exe.is_file()


def run_avl(workdir: Path, keys: list[str], timeout: float = 120.0) -> str:
    """Run AVL in ``workdir`` with a keystroke list; return stdout."""
    r = subprocess.run([str(AVL)], input="\n".join(keys) + "\n", cwd=workdir, text=True,
                       capture_output=True, timeout=timeout, check=False)
    return r.stdout


def parse_st(text: str) -> dict[str, float]:
    """Every ``label = number`` of an AVL ST file (first occurrence of each label), the control
    deflections (deg) as ``defl:<name>`` and AVL's spiral parameter as ``spiral_param``."""
    out: dict[str, float] = {}
    for k, v in _PAIR.findall(text):
        out.setdefault(k, float(v))
    for k, v in _CTRL.findall(text):
        out[f"defl:{k}"] = float(v)
    m = _SPIRAL.search(text)
    if m:
        out["spiral_param"] = float(m.group(1))
    return out


def avl_st(workdir: Path, mach: float, settings: list[str], tag: str) -> dict[str, float]:
    """One AVL run case: ``settings`` are OPER commands (e.g. ``a a 1.0``, ``d2 pm 0``)."""
    st = workdir / f"{tag}.st"
    st.unlink(missing_ok=True)
    keys = ["plop", "g", "", "load model.avl", "oper", *settings, "m", f"mn {mach:.12g}", "",
            "x", f"st {tag}.st", "", "quit"]
    run_avl(workdir, keys)
    if not st.is_file():
        raise RuntimeError(f"AVL wrote no ST file for {tag}")
    return parse_st(st.read_text())


def deck_surfaces(text: str) -> dict[str, dict]:
    """Sections (xle, yle, zle, chord, ainc) and CONTROL lines of each SURFACE, read from the
    AVL file text (format of the AVL user guide)."""
    lines = [ln.split("|")[0].strip() for ln in text.splitlines()]
    lines = [ln for ln in lines if ln and not ln.startswith(("#", "!"))]
    surfs: dict[str, dict] = {}
    i = 0
    cur: dict | None = None
    while i < len(lines):
        kw = lines[i].upper()
        if kw.startswith("SURF"):
            name = lines[i + 1]
            cur = {"sections": [], "ydup": False}
            surfs[name] = cur
            i += 2
            continue
        if cur is not None and kw.startswith("YDUP"):
            cur["ydup"] = True
        if cur is not None and kw.startswith("SECT"):
            vals = [float(x) for x in lines[i + 1].split()[:5]]
            cur["sections"].append({"le": vals[:3], "chord": vals[3], "ainc": vals[4],
                                    "controls": [], "airfoil": None})
            i += 2
            continue
        if cur is not None and kw.startswith("NACA") and cur["sections"]:
            cur["sections"][-1]["airfoil"] = lines[i + 1].split()[0]
            i += 2
            continue
        if cur is not None and kw.startswith("CONT") and cur["sections"]:
            p = lines[i + 1].split()
            cur["sections"][-1]["controls"].append(
                {"name": p[0], "gain": float(p[1]), "xhinge": float(p[2]),
                 "sgndup": float(p[6])})
            i += 2
            continue
        i += 1
    return surfs


def naca4(code: str, n: int = 101) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(x, camber, half-thickness) of a NACA 4-digit section on cosine spacing (NACA Report
    460 equations; open trailing edge coefficient 0.1015)."""
    m, p, t = int(code[0]) / 100, int(code[1]) / 10, int(code[2:]) / 100
    x = 0.5 * (1 - np.cos(np.linspace(0.0, math.pi, n)))
    yt = 5 * t * (0.2969 * np.sqrt(x) - 0.1260 * x - 0.3516 * x**2 + 0.2843 * x**3
                  - 0.1015 * x**4)
    yc = np.where(x < p, m / p**2 * (2 * p * x - x**2) if p > 0 else 0.0,
                  m / (1 - p) ** 2 * ((1 - 2 * p) + 2 * p * x - x**2) if p > 0 else 0.0)
    return x, yc, yt


def blended_afile(path: Path, a: str, b: str, t: float, n: int = 101) -> None:
    """Coordinates (TE → upper → LE → lower → TE) of (1−t)·a + t·b, with the thickness added
    vertically so that the mean of upper and lower is exactly the blended camber line."""
    x, ca, ta = naca4(a, n)
    _, cb, tb = naca4(b, n)
    yc, yt = (1 - t) * ca + t * cb, (1 - t) * ta + t * tb
    xs = np.concatenate([x[::-1], x[1:]])
    ys = np.concatenate([(yc + yt)[::-1], (yc - yt)[1:]])
    path.write_text(f"blend {a} {b} {t:.6f}\n" + "".join(f"{u:.8f} {v:.8f}\n"
                                                        for u, v in zip(xs, ys, strict=True)))


def xfoil_flap_cl(workdir: Path, naca: str, xhinge: float, delta_deg: float, re: float,
                  mach: float, viscous: bool, timeout: float = 120.0) -> float:
    """c_l at α = 0 of a NACA 4-digit section with a plain flap (GDES FLAP, hinge at mid
    thickness, deflection + down), XFOIL 6.99."""
    pol = workdir / f"p_{naca}_{xhinge:.4f}_{delta_deg:+.2f}_{int(viscous)}.txt"
    pol.unlink(missing_ok=True)
    keys = ["plop", "g", "", f"naca {naca}", "pane", "gdes", "flap", f"{xhinge:.6f}", "999",
            "0.5", f"{delta_deg:.6f}", "x", "", "pane", "oper"]
    if viscous:
        keys += [f"visc {re:.6g}", "iter 300"]
    keys += [f"mach {mach:.6g}", "pacc", str(pol.name), "", "alfa 0", "pacc", "", "quit"]
    subprocess.run([str(XFOIL)], input="\n".join(keys) + "\n", cwd=workdir, text=True,
                   capture_output=True, timeout=timeout, check=False)
    rows = [ln.split() for ln in pol.read_text().splitlines() if ln.strip()]
    data = [r for r in rows if len(r) >= 3 and _is_float(r[0]) and _is_float(r[1])]
    if not data:
        raise RuntimeError(f"XFOIL did not converge: {naca} flap {xhinge} δ {delta_deg}")
    return float(data[-1][1])


def _is_float(s: str) -> bool:
    try:
        float(s)
    except ValueError:
        return False
    return True


def lamb_k1_k2(fineness: float) -> tuple[float, float]:
    """Lamb's apparent-mass factors of a prolate spheroid of length/diameter ``fineness``
    (axial k₁, transverse k₂), from the closed-form α₀, β₀ (Lamb, Hydrodynamics §373)."""
    e = math.sqrt(1 - 1 / fineness**2)
    lg = math.log((1 + e) / (1 - e))
    a0 = 2 * (1 - e * e) / e**3 * (0.5 * lg - e)
    b0 = 1 / e**2 - (1 - e * e) / (2 * e**3) * lg
    return a0 / (2 - a0), b0 / (2 - b0)


def copy_tree(src: Path, dst: Path) -> Path:
    dst.mkdir(parents=True, exist_ok=True)
    for p in src.iterdir():
        shutil.copy2(p, dst / p.name)
    return dst
