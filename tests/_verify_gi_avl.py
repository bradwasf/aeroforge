"""Verifier tools for the geometry-import AVL checks (verify/geometry-import).

Written by the verifier, independently of ``tests/_avl_oracle.py`` and of
``aeroforge.io.avl``:

* :func:`avl_binary` finds the AVL 3.52 build made with the project recipe
  (``scripts/build_avl.sh`` on feat/avl-xfoil) in ``<worktree>/.tools/bin/avl``, or
  ``$AEROFORGE_AVL``.
* :func:`run_st` runs AVL on a file and parses the ``ST`` output into
  ``{label: (value, ulp)}``. ``ulp`` is one unit of the last printed digit, so that
  comparisons can use "within k printed digits" tolerances. Control-derivative labels are
  renamed from ``CLd01`` to ``CLd[flap]`` using the column header, so files whose controls
  are numbered differently can be compared.
* :func:`write_canonical_avl` is a deliberately minimal canonical-model → AVL writer. It
  emits absolute section LEs, chords, Ainc = twist and inline airfoils; no SCALE,
  TRANSLATE or ANGLE. Each canonical control is emitted as its own AVL control variable,
  with the gain sign derived from AVL's right-hand hinge rule [AVL doc, CONTROL] and the
  canonical convention (docs/conventions.md). It uses none of the importer's helpers.

AVL is GPL-2.0-or-later and runs as a separate program through files (aggregation).
"""

from __future__ import annotations

import itertools
import math
import os
import re
import subprocess
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[1]


def avl_binary() -> Path | None:
    env = os.environ.get("AEROFORGE_AVL")
    if env and Path(env).is_file():
        return Path(env)
    p = REPO / ".tools" / "bin" / "avl"
    return p if p.is_file() else None


_NUM = r"[-+]?(?:\d+\.\d*|\.\d+|\d+)(?:[eE][-+]?\d+)?"
# Preserve nonfinite entries so comparisons fail instead of silently dropping them.
_PAIR = re.compile(
    r"([A-Za-z][A-Za-z0-9_']*)\s*=\s*(" + _NUM + r"|[-+]?(?:\*+|NaN|Infinity))", re.I
)


def _ulp(text: str) -> float:
    """One unit of the last printed digit of a number as printed."""
    t = text.lstrip("+-")
    mant, _, exp = t.lower().partition("e")
    dec = len(mant.split(".", 1)[1]) if "." in mant else 0
    return 10.0 ** (-dec) * (10.0 ** int(exp) if exp else 1.0)


def run_st(
    workdir: Path,
    avl_file: str,
    *,
    mass_file: str | None = None,
    alpha_deg: float = 3.0,
    beta_deg: float = 2.0,
    deflections: dict[str, float] | None = None,
    timeout: float = 120.0,
) -> dict[str, tuple[float, float]]:
    """Run AVL in ``workdir`` and return the ST values ``{label: (value, ulp)}``.

    ``deflections`` maps control *names* to degrees. Control columns are renamed by name.
    Total forces are prefixed with ``tot:`` (e.g. ``tot:CLtot``).
    """
    exe = avl_binary()
    if exe is None:
        raise FileNotFoundError("AVL binary not found (.tools/bin/avl or AEROFORGE_AVL)")
    text = (workdir / avl_file).read_text()
    names = _control_order(text)
    cmds = [f"LOAD {avl_file}"]
    if mass_file:
        cmds.append(f"MASS {mass_file}")
    cmds += ["OPER", f"A A {alpha_deg!r}", f"B B {beta_deg!r}"]
    for name, val in (deflections or {}).items():
        k = names.index(name) + 1
        cmds.append(f"D{k} D{k} {val!r}")
    out = workdir / "st_verify.txt"
    if out.exists():
        out.unlink()
    cmds += ["X", f"ST {out.name}", "", "QUIT", ""]
    r = subprocess.run(
        [str(exe)], input="\n".join(cmds), cwd=workdir, capture_output=True, text=True,
        timeout=timeout,
    )  # fmt: skip
    if not out.exists():
        raise RuntimeError(f"AVL produced no ST output:\n{r.stdout[-4000:]}")
    vals: dict[str, tuple[float, float]] = {}
    section = "tot"
    dmap: dict[str, str] = {}
    for line in out.read_text().splitlines():
        if "Configuration" in line or "Run case" in line:
            continue
        if "Stability-axis derivatives" in line:
            section = "der"
        hdr = re.findall(r"(\S+)\s+d(\d\d)", line)
        if hdr and "----" not in line and "=" not in line:
            for nm, num in hdr:
                dmap[f"d{num}"] = nm
            continue
        for lab, num in _PAIR.findall(line):
            m = re.match(r"^(.*?)(d\d\d)$", lab)
            if m and m.group(2) in dmap:
                lab = f"{m.group(1)}d[{dmap[m.group(2)]}]"
            key = lab if section == "der" else f"tot:{lab}"
            if key in vals:
                continue
            if "*" in num:
                vals[key] = (float("nan"), 0.0)
            else:
                vals[key] = (float(num), _ulp(num))
    return vals


def _control_order(avl_text: str) -> list[str]:
    """AVL control variable names in order of first appearance (AVL numbers them so)."""
    names: list[str] = []
    lines = [ln.split("!")[0].split("#")[0].strip() for ln in avl_text.splitlines()]
    lines = [ln for ln in lines if ln]
    for i, ln in enumerate(lines):
        if ln[:4].upper() == "CONT" and i + 1 < len(lines):
            nm = lines[i + 1].split()[0]
            if nm not in names:
                names.append(nm)
    return names


# ------------------------------------------------------------------------------------------
# minimal independent writer
# ------------------------------------------------------------------------------------------
def _sigma(les: list[np.ndarray]) -> float:
    """σ of docs/modules/geometry.md: sign(ŝ_y) of the first non-vertical panel, else
    sign(ŝ_z) of the first panel."""
    for a, b in itertools.pairwise(les):
        d = np.array([0.0, b[1] - a[1], b[2] - a[2]])
        d /= np.linalg.norm(d)
        if abs(d[1]) > 1e-12:
            return math.copysign(1.0, d[1])
    d = les[1] - les[0]
    return math.copysign(1.0, d[2])


def _up0(les: list[np.ndarray]) -> np.ndarray:
    """Canonical section up vector of the first panel (docs/modules/geometry.md: û₀ = σ
    (x̂ × ŝ), σ = sign(ŝ_y) of the first non-vertical panel, else sign(ŝ_z))."""
    dirs = []
    for a, b in itertools.pairwise(les):
        d = np.array([0.0, b[1] - a[1], b[2] - a[2]])
        dirs.append(d / np.linalg.norm(d))
    sigma = None
    for d in dirs:
        if abs(d[1]) > 1e-12:
            sigma = math.copysign(1.0, d[1])
            break
    if sigma is None:
        sigma = math.copysign(1.0, dirs[0][2])
    return sigma * np.cross([1.0, 0.0, 0.0], dirs[0])


def _arc(les: list[np.ndarray]) -> np.ndarray:
    s = [0.0]
    for a, b in itertools.pairwise(les):
        s.append(s[-1] + math.hypot(b[1] - a[1], b[2] - a[2]))
    return np.array(s) / s[-1]


def write_canonical_avl(
    model,
    *,
    unit_m: float,
    lattice: dict[str, tuple[int, float, int, float]],
    mach: float,
    cdp: float,
    title: str = "canonical model (verifier writer)",
) -> str:
    """AVL text for a canonical ``Aircraft``, lengths divided by ``unit_m``."""
    g = model.geometry
    ref = g.reference
    L = unit_m
    out = [title, f"{mach!r}", "0 0 0.0"]
    out.append(f"{ref.area / L**2!r} {ref.chord / L!r} {ref.span / L!r}")
    out.append(" ".join(repr(v / L) for v in ref.moment_reference))
    out.append(f"{cdp!r}")
    # AVL doc (COMPONENT): surfaces that are joined (e.g. wing + winglet) should share an
    # Lcomp, otherwise the finite-core model weakens their mutual influence. Wings that share
    # a section LE point (to 1e-9 m) get a common COMPONENT index; YDUPLICATE halves share
    # Lcomp by definition.
    wids = list(g.wings)
    comp = {wid: i + 1 for i, wid in enumerate(wids)}
    pts = {wid: [np.array(s.leading_edge) for s in g.wings[wid].sections] for wid in wids}
    changed = True
    while changed:
        changed = False
        for a in wids:
            for b in wids:
                if comp[a] != comp[b] and any(
                    np.linalg.norm(p - q) <= 1e-9 for p in pts[a] for q in pts[b]
                ):
                    lo = min(comp[a], comp[b])
                    comp[a] = comp[b] = lo
                    changed = True
    for wid, w in g.wings.items():
        sections = list(w.sections)
        les = [np.array(s.leading_edge, dtype=float) for s in sections]
        up = _up0(les)
        eta = _arc(les)
        if _sigma(les) < 0:
            # AVL takes a section's top side from the strip normal, which points down for a
            # surface defined toward -y (and to starboard for a fin defined downward):
            # checked with AVL 3.52 (NACA 4412 wing toward -y gives CL = -0.440 vs +0.440).
            # Writing the sections in reverse order makes AVL's top the canonical top
            # with the NACA keyword unchanged. The lattice is unchanged if the spanwise
            # spacing is symmetric (cosine or equal), as in the verifier's fixtures.
            sections, les, eta = sections[::-1], les[::-1], eta[::-1]
        nc, cs, ns, ss = lattice[wid]
        out += ["SURFACE", wid, f"{nc} {cs!r} {ns} {ss!r}", "COMPONENT", str(comp[wid])]
        if w.symmetric:
            out += ["YDUPLICATE", "0.0"]
        for k, s in enumerate(sections):
            le = les[k] / L
            out += ["SECTION", f"{float(le[0])!r} {float(le[1])!r} {float(le[2])!r} {s.chord / L!r} "
                    f"{math.degrees(s.twist)!r}"]  # fmt: skip
            af = model.airfoils[s.airfoil]
            if getattr(af, "naca", None):
                out += ["NACA", str(af.naca)]
            else:
                out.append("AIRFOIL")
                out += [f"{x!r} {y!r}" for x, y in af.coordinates]
            for cid, c in w.control_surfaces.items():
                if not (c.eta_start - 1e-12 <= eta[k] <= c.eta_end + 1e-12):
                    continue
                # hinge axis direction: along the section order of the control's extent
                ks = [
                    j for j in range(len(eta)) if c.eta_start - 1e-12 <= eta[j] <= c.eta_end + 1e-12
                ]
                a = les[ks[-1]] - les[ks[0]]  # AVL hinge axis: in the written section order
                a = a / np.linalg.norm(a)
                te_motion = np.cross(a, [1.0, 0.0, 0.0])  # right-hand rotation of +x̂
                if c.kind == "rudder":
                    gain = 1.0 if te_motion[1] < 0 else -1.0
                else:
                    gain = 1.0 if float(te_motion @ up) < 0 else -1.0
                sgndup = 1.0 if (c.mirror or "symmetric") == "symmetric" else -1.0
                out += ["CONTROL", f"{cid} {gain!r} {1.0 - c.chord_fraction!r} 0. 0. 0. {sgndup!r}"]
    return "\n".join(out) + "\n"
