"""NACA 4- and 5-digit generators against two independent established implementations.

* **naca456** (PDAS, R. L. Carmichael; public domain; the Fortran program of NASA TM X-3284 /
  TM-4741), built by ``scripts/build_naca456.sh`` and driven by ``tests/naca456_oracle.py``.
  Combines thickness and camber normal to the mean line, like the code.
* **XFOIL 6.99** ``NACA`` command (M. Drela, ``naca.f``; built by ``scripts/build_xfoil.sh``,
  double precision). XFOIL adds y_c ± y_t *vertically* at its own stations, so the comparison is
  of the two defining functions: at each XFOIL station, y_t = (y_u − y_l)/2 and
  y_c = (y_u + y_l)/2.

The outputs of both programs are recorded in ``fixtures/airfoil/naca45_oracles.json`` (with the
inputs and the archive hash); the comparisons below run from that file, and the ``oracle``-marked
test re-runs both programs and requires the recorded numbers back exactly.

Tolerances (fixed before the comparisons were run; chord units):

* naca456 thickness (scaled block, chord 100, resolution 1e-8 c): 1e-8.
* naca456 mean lines, run at 100 × the camber (lines are linear in it; table block F10.6 / 100,
  resolution 1e-8): 1e-8 for y_c and for dy_c/dx.
* naca456 combined coordinates (F10.6): 6e-7 = half unit 5e-7 + 1e-7.
* XFOIL y_t, y_c: 1e-7. SAVE prints 7 significant digits: y half unit ≤ 5e-9 for |y| < 0.1;
  x half unit ≤ 5e-8·x moves y by ≤ |dy/dx|·5e-8·x ≤ 1e-8; ≤ 2e-8 after halving; ×5 margin.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import naca456_oracle as N
import numpy as np
import pytest

from aeroforge.geometry.airfoil import naca4, naca4_camber, naca5, naca5_camber, naca_thickness

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests" / "fixtures" / "airfoil" / "naca45_oracles.json"

TOL_N456_FINE = 1e-8
TOL_N456_COMBINED = 6e-7
TOL_XFOIL = 1e-7
GAIN = 100.0

THICKNESS = (0.06, 0.12, 0.24)
FOUR_LINES = ((0.02, 0.4), (0.04, 0.4), (0.06, 0.2), (0.06, 0.7), (0.09, 0.6))
FOUR_SECTIONS = ("2412", "4415", "6409", "2424")
FIVE_LINES = (("210", 0.3, 0.05), ("220", 0.3, 0.10), ("230", 0.3, 0.15), ("240", 0.3, 0.20),
              ("250", 0.3, 0.25), ("430", 0.6, 0.15))
FIVE_SECTIONS = ("21012", "22012", "23012", "24012", "25012", "23015", "43012")
XFOIL_CASES = ("0006", "0012", "0024", "2412", "4415", "6409",
               "21012", "22012", "23012", "24012", "25012")


# ------------------------------------------------------------------------------------------
# Running the programs (used to build and to re-check the fixture)
# ------------------------------------------------------------------------------------------
def _xfoil_binary() -> str | None:
    env = os.environ.get("AEROFORGE_XFOIL")
    if env and Path(env).is_file():
        return env
    local = ROOT / ".tools" / "bin" / ("xfoil.exe" if os.name == "nt" else "xfoil")
    if local.is_file():
        return str(local)
    return shutil.which("xfoil")


def run_xfoil_naca(code: str) -> list[list[float]]:
    """XFOIL ``NACA code``, ``PCOP`` (current airfoil = buffer, no repaneling), ``SAVE``."""
    exe = _xfoil_binary()
    if exe is None:
        raise FileNotFoundError("XFOIL not built: run scripts/build_xfoil.sh")
    with tempfile.TemporaryDirectory(prefix="xfoil-naca-") as tmp:
        script = f"plop\ng\n\nnaca {code}\npcop\nsave out.dat\n\nquit\n"
        subprocess.run([exe], input=script, capture_output=True, text=True, cwd=tmp,
                       timeout=60, check=False)
        out = Path(tmp) / "out.dat"
        if not out.is_file():
            raise RuntimeError(f"XFOIL wrote no output for NACA {code}")
        rows = [ln.split() for ln in out.read_text().splitlines()[1:] if ln.strip()]
    return [[float(a), float(b)] for a, b in rows]


def _five(code: str) -> tuple[float, float, float]:
    """(cl, x of max camber, t/c) for a 5-digit simple designation (Report 824 p. 5)."""
    return 0.15 * int(code[0]), int(code[1]) / 20.0, int(code[3:]) / 100.0


def generate() -> dict:
    x = N.stations()
    out: dict = {"thickness": [], "four_lines": [], "four_sections": [], "five_lines": [],
                 "five_sections": [], "xfoil": {}}
    for t in THICKNESS:
        r = N.run("4", t, x)
        out["thickness"].append({"t": t, "y": r.upper[:, 1].round(10).tolist()})
    for cm, p in FOUR_LINES:
        r = N.run("4", 0.12, x, camber="2", cmax=GAIN * cm, xmaxc=p)
        out["four_lines"].append({"cmax": cm, "xmaxc": p,
                                  "yc_slope": (r.table[:, 3:5] / GAIN).round(10).tolist()})
    for code in FOUR_SECTIONS:
        r = N.run("4", int(code[2:]) / 100, x, camber="2", cmax=int(code[0]) / 100,
                  xmaxc=int(code[1]) / 10)
        out["four_sections"].append({"code": code, "combined": r.combined.round(6).tolist()})
    for name, cl, p in FIVE_LINES:
        r = N.run("4", 0.12, x, camber="3", cl=GAIN * cl, xmaxc=p)
        mean = r.table[:, 3:5] / GAIN
        out["five_lines"].append({"line": name, "cl": cl, "xmaxc": p,
                                  "yc_slope": np.where(np.isnan(mean), None,
                                                       mean.round(10)).tolist()})
    for code in FIVE_SECTIONS:
        cl, p, t = _five(code)
        r = N.run("4", t, x, camber="3", cl=cl, xmaxc=p)
        out["five_sections"].append({"code": code, "combined": r.combined.round(6).tolist()})
    for code in XFOIL_CASES:
        out["xfoil"][code] = run_xfoil_naca(code)
    gf = subprocess.run([os.environ.get("FC", "gfortran"), "--version"], capture_output=True,
                        text=True, check=False).stdout.splitlines()
    return {
        "provenance": {
            "naca456": {"archive": "https://www.pdas.com/packages/naca456.zip",
                        "archive_sha256": N.ARCHIVE_SHA256,
                        "build": "scripts/build_naca456.sh (gfortran -fdefault-real-8)",
                        "run": "tests/naca456_oracle.run(); thickness: scaled block / 100; "
                               "mean lines: table block at 100 x camber / 100; sections: "
                               "COMBINED THICKNESS AND CAMBER block"},
            "xfoil": {"version": "XFOIL 6.99", "build": "scripts/build_xfoil.sh "
                      "(-fdefault-real-8)", "run": "NACA <code>, PCOP, SAVE (buffer points)"},
            "compiler": gf[0] if gf else "unknown",
            "licence": "program output (numbers) of public-domain naca456 and GPL XFOIL; no "
                       "program source included",
        },
        "x": x.tolist(),
        **out,
    }


DATA = json.loads(FIXTURE.read_text()) if FIXTURE.is_file() else None
needs_data = pytest.mark.skipif(DATA is None, reason="fixture not generated")


# ------------------------------------------------------------------------------------------
# AF-1 / AF-2: naca456
# ------------------------------------------------------------------------------------------
@needs_data
def test_four_digit_thickness_matches_naca456():
    x = np.array(DATA["x"])
    for c in DATA["thickness"]:
        err = np.max(np.abs(naca_thickness(x, c["t"]) - np.array(c["y"])))
        assert err <= TOL_N456_FINE, (c["t"], err)


def _lines(cases, ours):
    x = np.array(DATA["x"])
    worst = []
    for c in cases:
        ref = np.array([[np.nan if v is None else v for v in row] for row in c["yc_slope"]])
        yc, s = ours(x, c)
        ey = np.nanmax(np.abs(yc - ref[:, 0]))
        es = np.nanmax(np.abs(s - ref[:, 1]))
        worst.append((ey, es))
        assert ey <= TOL_N456_FINE and es <= TOL_N456_FINE, (c, ey, es)
    return worst


@needs_data
def test_four_digit_mean_lines_match_naca456():
    _lines(DATA["four_lines"], lambda x, c: naca4_camber(x, c["cmax"], c["xmaxc"]))


@needs_data
def test_five_digit_mean_lines_match_naca456():
    def ours(x, c):
        return naca5_camber(x, f"2{round(c['xmaxc'] * 20)}0", scale=c["cl"] / 0.3)
    _lines(DATA["five_lines"], ours)


def _combined(cases, build):
    x = np.array(DATA["x"])
    for c in cases:
        sec = build(c["code"], x)
        ref = np.array(c["combined"])
        ours = np.column_stack([sec.upper, sec.lower])
        err = np.max(np.abs(ours - ref))
        assert err <= TOL_N456_COMBINED, (c["code"], err)


@needs_data
def test_four_digit_sections_match_naca456():
    _combined(DATA["four_sections"], lambda code, x: naca4(code, x))


@needs_data
def test_five_digit_sections_match_naca456():
    _combined(DATA["five_sections"], lambda code, x: naca5(code, x))


# ------------------------------------------------------------------------------------------
# AF-3: XFOIL NACA
# ------------------------------------------------------------------------------------------
def xfoil_decomposed(code: str) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """XFOIL buffer points -> (x, y_t, y_c) at its stations (upper TE→LE, lower LE→TE)."""
    p = np.array(DATA["xfoil"][code])
    n = (len(p) + 1) // 2
    up = p[:n][::-1]  # LE → TE
    lo = p[n - 1:]    # LE → TE (shares the LE point)
    assert np.array_equal(up[:, 0], lo[:, 0]), "upper and lower stations differ"
    return up[:, 0], (up[:, 1] - lo[:, 1]) / 2, (up[:, 1] + lo[:, 1]) / 2


def _xfoil_stations(nside: int, an: float = 1.5) -> np.ndarray:
    """naca.f: xx = 1 − (AN+1)·f(1−f)^AN − (1−f)^(AN+1), f = (i−1)/(NSIDE−1); xx(NSIDE) = 1."""
    f = np.arange(nside) / (nside - 1)
    xx = 1 - (an + 1) * f * (1 - f) ** an - (1 - f) ** (an + 1)
    xx[-1] = 1.0
    return xx


@needs_data
@pytest.mark.parametrize("code", XFOIL_CASES)
def test_naca_definitions_match_xfoil(code):
    x, yt, yc = xfoil_decomposed(code)
    # parsing sanity: the printed stations are XFOIL's own distribution (7 significant digits)
    assert np.max(np.abs(x - _xfoil_stations(x.size))) <= 5e-8 + 1e-12
    if len(code) == 4:
        m, p, t = int(code[0]) / 100, int(code[1]) / 10, int(code[2:]) / 100
        ours_c = naca4_camber(x, m, p)[0] if m > 0 else np.zeros_like(x)
    else:
        _, p, t = _five(code)
        ours_c = naca5_camber(x, f"2{code[1]}0", scale=int(code[0]) / 2)[0]
    et = float(np.max(np.abs(naca_thickness(x, t) - yt)))
    ec = float(np.max(np.abs(ours_c - yc)))
    assert et <= TOL_XFOIL and ec <= TOL_XFOIL, (code, et, ec)


# ------------------------------------------------------------------------------------------
# The recorded outputs are what the programs produce
# ------------------------------------------------------------------------------------------
@pytest.mark.oracle
@pytest.mark.skipif(not N.HAVE_NACA456 or _xfoil_binary() is None,
                    reason="naca456 and XFOIL binaries required (scripts/build_*.sh)")
def test_recorded_oracle_outputs_are_reproduced():
    assert DATA is not None
    new = generate()
    for key in ("x", "thickness", "four_lines", "four_sections", "five_lines", "five_sections",
                "xfoil"):
        assert new[key] == DATA[key], key


if __name__ == "__main__":  # pragma: no cover - fixture writer / measurement printout
    import sys

    if "--write" in sys.argv:
        FIXTURE.write_text(json.dumps(generate(), indent=0) + "\n")
        print(f"wrote {FIXTURE}")
    else:
        DATA = json.loads(FIXTURE.read_text())
        x = np.array(DATA["x"])
        for c in DATA["thickness"]:
            print("thickness", c["t"], f"{np.max(np.abs(naca_thickness(x, c['t']) - c['y'])):.2e}")
        for nm, cases, ours in (
            ("4-line", DATA["four_lines"], lambda x, c: naca4_camber(x, c["cmax"], c["xmaxc"])),
            ("5-line", DATA["five_lines"],
             lambda x, c: naca5_camber(x, f"2{round(c['xmaxc'] * 20)}0", c["cl"] / 0.3))):
            for c in cases:
                ref = np.array([[np.nan if v is None else v for v in r] for r in c["yc_slope"]])
                yc, s = ours(x, c)
                print(nm, c.get("line", (c.get("cmax"), c.get("xmaxc"))),
                      f"y {np.nanmax(np.abs(yc - ref[:, 0])):.2e} "
                      f"slope {np.nanmax(np.abs(s - ref[:, 1])):.2e}")
        for nm, cases, b in (("4-sec", DATA["four_sections"], naca4),
                             ("5-sec", DATA["five_sections"], naca5)):
            for c in cases:
                sec = b(c["code"], x)
                d = np.abs(np.column_stack([sec.upper, sec.lower]) - np.array(c["combined"]))
                print(nm, c["code"], f"x {d[:, [0, 2]].max():.2e} y {d[:, [1, 3]].max():.2e}")
        for code in XFOIL_CASES:
            xs, yt, yc = xfoil_decomposed(code)
            if len(code) == 4:
                m, p, t = int(code[0]) / 100, int(code[1]) / 10, int(code[2:]) / 100
                oc = naca4_camber(xs, m, p)[0] if m > 0 else 0 * xs
            else:
                cl, p, t = _five(code)
                oc = naca5_camber(xs, f"2{code[1]}0", scale=int(code[0]) / 2)[0]
            print("xfoil", code, len(xs), f"yt {np.max(np.abs(naca_thickness(xs, t) - yt)):.2e} "
                  f"yc {np.max(np.abs(oc - yc)):.2e}")
