"""Minimal AVL driver for the geometry-import cross-checks (tests only).

Runs the project-local AVL build (``<repo>/.tools/bin/avl``, built with
``scripts/build_avl.sh`` from feat/avl-xfoil; override with ``AEROFORGE_AVL``) on a file
with a fixed command script and returns every number printed in the stability-derivative
(``ST``) output, keyed by label. AVL is a separate GPL-2.0-or-later program driven through
files (separate-program aggregation, compatible with GPL-3.0-or-later).
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def avl_binary() -> Path | None:
    env = os.environ.get("AEROFORGE_AVL")
    if env and Path(env).is_file():
        return Path(env)
    p = REPO / ".tools" / "bin" / "avl"
    return p if p.is_file() else None


_PAIR = re.compile(r"([A-Za-z][A-Za-z0-9_'/ ]*?)\s*=\s*([-+]?\d+\.\d*(?:[eE][-+]?\d+)?|[-+]?\*+)")


def run_st(workdir: Path, avl_file: str, *, mass_file: str | None = None,
           alpha_deg: float = 3.0, beta_deg: float = 0.0, controls: dict[int, float] | None = None,
           timeout: float = 60.0) -> dict[str, float]:  # fmt: skip
    """Run AVL in ``workdir`` and parse the ST file into ``{label: value}``.

    Labels repeated in the file (e.g. per control column) get a ``#n`` suffix.
    """
    exe = avl_binary()
    if exe is None:
        raise FileNotFoundError("AVL binary not found")
    cmds = [f"LOAD {avl_file}"]
    if mass_file:
        cmds.append(f"MASS {mass_file}")
    cmds += ["OPER", f"A A {alpha_deg!r}", f"B B {beta_deg!r}"]
    for k, v in (controls or {}).items():
        cmds.append(f"D{k} D{k} {v!r}")
    out = workdir / "st_out.txt"
    if out.exists():
        out.unlink()
    cmds += ["X", f"ST {out.name}", "", "QUIT", ""]
    r = subprocess.run(
        [str(exe)], input="\n".join(cmds), cwd=workdir, capture_output=True, text=True,
        timeout=timeout,
    )  # fmt: skip
    if not out.exists():
        raise RuntimeError(f"AVL produced no ST output:\n{r.stdout[-3000:]}")
    vals: dict[str, float] = {}
    for line in out.read_text().splitlines():
        if "Configuration" in line or "Run case" in line:
            continue
        for lab, num in _PAIR.findall(line):
            lab = lab.strip().split()[-1]
            key, n = lab, 1
            while key in vals:
                n += 1
                key = f"{lab}#{n}"
            vals[key] = float("nan") if "*" in num else float(num)
    return vals


def copy_inputs(files: list[Path], dest: Path) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    for f in files:
        shutil.copy(f, dest / f.name)
