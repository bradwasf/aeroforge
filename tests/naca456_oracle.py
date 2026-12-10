"""Driver for the project-local PDAS naca456 build (test oracle only, DECISIONS D-031).

The binary is built by ``scripts/build_naca456.sh`` into ``.tools/bin``. It is run as a separate
program in a fresh temporary directory with a namelist input written by this module; nothing
from the downloaded archive is imported or executed other than that binary.

Output precision: naca456 prints with F10.6. The run uses ``chord = 100`` and reads the
"scaled" output block, which gives ordinates to 1e-8 c (the scaling is a multiplication of
the internally computed chord-fraction values, naca456.f90 ``ScaleAirfoil``).
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
TOOLS = Path(os.environ.get("AEROFORGE_TOOLS_DIR", ROOT / ".tools"))
BINARY = TOOLS / "bin" / ("naca456.exe" if os.name == "nt" else "naca456")
CHORD = 100.0
HAVE_NACA456 = BINARY.is_file() and os.access(BINARY, os.X_OK)


@dataclass(frozen=True)
class OracleResult:
    """naca456 output in chord units.

    ``upper``/``lower`` are the scaled block (chord 100, read as 1e-8 c): for a symmetric
    section these are the thickness ordinates at the requested stations. For a cambered section
    naca456 re-interpolates the combined surfaces to the requested x, so the scaled block is
    not used there; ``combined`` holds the "COMBINED THICKNESS AND CAMBER" block (F10.6 in
    chord fractions: x_u, y_u, x_l, y_l at the generating stations) and ``table`` the first
    block (x, y_t, dy_t/dx, y_c, dy_c/dx; F10.6, overflow printed as NaN).
    """

    x: np.ndarray
    upper: np.ndarray
    lower: np.ndarray
    combined: np.ndarray
    table: np.ndarray
    text: str


def _fortran_list(values: np.ndarray) -> str:
    return ", ".join(f"{v:.10f}" for v in values)


def run(
    profile: str,
    toc: float,
    x: np.ndarray,
    *,
    camber: str = "0",
    cl: float = 0.0,
    a: float = 1.0,
    cmax: float = 0.0,
    xmaxc: float = 0.4,
    le_index: float = 6.0,
    xmaxt: float = 0.3,
) -> OracleResult:
    """Run naca456 for one section at user stations ``x`` (``dencode = 0``)."""
    if not HAVE_NACA456:
        raise FileNotFoundError(f"{BINARY} not built: run scripts/build_naca456.sh")
    x = np.asarray(x, dtype=float)
    if x.size > 1000:
        raise ValueError("naca456 accepts at most 1000 stations")
    nml = (
        f"&NACA name='aeroforge-oracle', profile='{profile}', camber='{camber}', "
        f"toc={toc:.12f}, cl={cl:.12f}, a={a:.12f}, cmax={cmax:.12f}, xmaxc={xmaxc:.12f}, "
        f"leindex={le_index:.12f}, xmaxt={xmaxt:.12f}, chord={CHORD:.1f}, dencode=0,\n"
        f" xtable={_fortran_list(x)} /\n"
    )
    with tempfile.TemporaryDirectory(prefix="naca456-") as tmp:
        (Path(tmp) / "case.nml").write_text(nml)
        proc = subprocess.run(
            [str(BINARY)],
            input="case.nml\n",
            cwd=tmp,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        out = Path(tmp) / "naca.out"
        if proc.returncode != 0 or not out.is_file():
            raise RuntimeError(
                f"naca456 failed: rc={proc.returncode}\n{proc.stdout}\n{proc.stderr}"
            )
        text = out.read_text()
    upper, lower = _parse_scaled(text, x.size)
    try:
        table = _parse_block(text, "x         y      dy/dx", x.size, 5)
        combined = _parse_block(text, "COMBINED THICKNESS AND CAMBER", x.size, 4, skip=1)
    except RuntimeError:  # symmetric sections print neither block
        table = np.full((x.size, 5), np.nan)
        combined = np.full((x.size, 4), np.nan)
    return OracleResult(x=x, upper=upper, lower=lower, combined=combined, table=table, text=text)


def _parse_block(text: str, header: str, n: int, ncols: int, skip: int = 0) -> np.ndarray:
    """Rows after the first line containing ``header``: an I-format index then F10.6 columns."""
    lines = text.splitlines()
    for i, line in enumerate(lines):
        if header in line:
            start = i + 1 + skip
            break
    else:
        raise RuntimeError(f"block {header!r} not in naca456 output")
    rows = []
    for line in lines[start : start + n]:
        body = line[6:]
        vals = []
        for j in range(ncols):
            field = body[10 * j : 10 * j + 10]
            vals.append(float("nan") if "*" in field else float(field))
        rows.append(vals)
    return np.array(rows, dtype=float)


def _parse_scaled(text: str, n: int) -> tuple[np.ndarray, np.ndarray]:
    """Read the last block of n rows of four F10.6 columns (the scaled airfoil)."""
    rows: list[list[float]] = []
    for line in text.splitlines():
        body = line[1:] if line.startswith(" ") else line
        if len(body.rstrip()) != 40:
            continue
        try:
            rows.append([float(body[i : i + 10]) for i in range(0, 40, 10)])
        except ValueError:
            continue
    block = np.array(rows[-n:], dtype=float) / CHORD
    if block.shape != (n, 4):
        raise RuntimeError("could not parse the scaled block of naca.out")
    return block[:, 0:2], block[:, 2:4]


def achieved_thickness(
    profile: str, toc: float, x_center: float, half_width: float = 0.01
) -> float:
    """Maximum thickness ratio of naca456's symmetric section ``profile``/``toc``.

    naca456 scales the stored ψ/ε with a polynomial fit of the scale factor (AIAA 2001-5235)
    rather than iterating, so its t/c differs slightly from the requested value. The maximum is
    found from 81 stations in ``x_center ± half_width`` and a parabola through the largest
    ordinate and its two neighbours.
    """
    x = np.linspace(x_center - half_width, x_center + half_width, 81)
    res = run(profile, toc, x)
    y = res.upper[:, 1]
    i = int(np.argmax(y))
    if i in (0, x.size - 1):
        raise RuntimeError("maximum thickness outside the probe window")
    xs, ys = res.upper[i - 1 : i + 2, 0], y[i - 1 : i + 2]
    c2, c1, c0 = np.polyfit(xs, ys, 2)
    return float(2.0 * (c0 - c1 * c1 / (4.0 * c2)))


def which() -> str | None:
    """Path of the binary, or None (for skip messages)."""
    return str(BINARY) if HAVE_NACA456 else shutil.which("naca456")


# ------------------------------------------------------------------------------------------
# Recorded oracle output (tests/fixtures/airfoil/naca456_oracle.json)
# ------------------------------------------------------------------------------------------
FIXTURE = ROOT / "tests" / "fixtures" / "airfoil" / "naca456_oracle.json"
ARCHIVE_SHA256 = "327f9dae5552803990d0b683dd0e1d6c777562e4e3695b50d8cee80eb412f2c9"

SIX_FAMILIES = ("63", "64", "65", "66", "67", "63A", "64A", "65A")
SIX_THICKNESS = (0.06, 0.12, 0.21)
# (family, toc, camber code, cl, a)
SIX_CAMBERED = (
    ("63", 0.18, "6", 0.3, 0.0),
    ("64", 0.12, "6", 0.2, 1.0),
    ("65", 0.15, "6", 0.4, 0.5),
    ("66", 0.10, "6", 0.6, 0.8),
    ("67", 0.15, "6", 0.1, 0.4),
    ("64A", 0.10, "6M", 0.2, 0.8),
    ("65A", 0.12, "6M", 0.5, 0.8),
    ("63A", 0.06, "6M", 0.3, 0.8),
)


MEAN_LINE_GAIN = 100.0
# (leading-edge index, position of max thickness, t/c)
FOUR_MODIFIED = (
    (6.0, 0.4, 0.12),
    (4.0, 0.5, 0.12),
    (3.0, 0.3, 0.09),
    (9.0, 0.4, 0.06),
    (0.0, 0.5, 0.10),
    (6.0, 0.2, 0.15),
    (6.0, 0.6, 0.21),
)


def stations() -> np.ndarray:
    """Generating stations of every recorded case: 100 cosine intervals plus four LE points."""
    beta = np.linspace(0.0, np.pi, 101)
    x = 0.5 * (1.0 - np.cos(beta))
    x[0], x[-1] = 0.0, 1.0
    return np.unique(np.concatenate([x, [0.00025, 0.0005, 0.001, 0.002]]))


def _case(kind: str, profile: str, toc: float, res: OracleResult, **extra: object) -> dict:
    return {
        "kind": kind,
        "profile": profile,
        "toc": toc,
        **extra,
        "upper": res.upper.round(10).tolist(),
        "lower": res.lower.round(10).tolist(),
    }


def generate() -> dict:
    """Run every recorded case through the local naca456 build."""
    from aeroforge.airfoil.naca6 import thickness_form

    x = stations()
    cases: list[dict] = []
    achieved: dict[tuple[str, float], float] = {}

    def tc(fam: str, toc: float) -> float:
        if (fam, toc) not in achieved:
            xm = thickness_form(fam, toc).x_max_thickness
            achieved[(fam, toc)] = achieved_thickness(fam, toc, xm)
        return achieved[(fam, toc)]

    for fam in SIX_FAMILIES:
        for toc in SIX_THICKNESS:
            res = run(fam, toc, x)
            cases.append(_case("six-thickness", fam, toc, res, achieved_toc=tc(fam, toc)))
    for fam, toc, code, cl, a in SIX_CAMBERED:
        res = run(fam, toc, x, camber=code, cl=cl, a=a)
        # Mean line at 100 x c_li: its printed ordinates and slopes then resolve 1e-8 per unit
        # c_li (the lines are linear in c_li; naca456 MeanLine6/MeanLine6M multiply by cl).
        res100 = run(fam, toc, x, camber=code, cl=MEAN_LINE_GAIN * cl, a=a)
        mean = res100.table[:, 3:5] / MEAN_LINE_GAIN
        cases.append(
            {
                "kind": "six-cambered",
                "profile": fam,
                "toc": toc,
                "camber": code,
                "cl": cl,
                "a": a,
                "achieved_toc": tc(fam, toc),
                "combined": res.combined.round(6).tolist(),
                "mean_line": np.where(np.isnan(mean), None, mean.round(10)).tolist(),
            }
        )
    # NACA 4-digit-modified thickness (16-series: I = 4, m = 0.5). naca456 uses its own a0 rule
    # (LeadingEdgeRadius4M) and a polynomial fit for d1 (CalculateD1); both are recovered from
    # its output by least squares on the two polynomial pieces and stored with the case.
    x4 = np.linspace(0.0, 1.0, 401)
    for index, xm, toc in FOUR_MODIFIED:
        res = run("4M", toc, x4, le_index=index, xmaxt=xm)
        y20 = res.upper[:, 1] * 0.2 / toc
        fr, af = x4 < xm, x4 > xm
        a = np.linalg.lstsq(
            np.column_stack([np.sqrt(x4[fr]), x4[fr], x4[fr] ** 2, x4[fr] ** 3]),
            y20[fr],
            rcond=None,
        )[0]
        u = 1.0 - x4[af]
        d = np.linalg.lstsq(np.column_stack([np.ones_like(u), u, u**2, u**3]), y20[af], rcond=None)[
            0
        ]
        cases.append(
            _case(
                "four-modified",
                "4M",
                toc,
                res,
                le_index=index,
                x_max=xm,
                x=x4.tolist(),
                oracle_a=a.tolist(),
                oracle_d=d.tolist(),
            )
        )
    for toc in (0.06, 0.12, 0.21):
        res = run("4", toc, x4)
        cases.append(_case("four-digit", "4", toc, res, x=x4.tolist()))
    for line in ("221", "231", "241", "251", "331"):
        cl, xp = 0.15 * int(line[0]), {"2": 0.10, "3": 0.15, "4": 0.20, "5": 0.25}[line[1]]
        res = run("4", 0.12, x4, camber="3R", cl=MEAN_LINE_GAIN * cl, xmaxc=xp)
        mean = res.table[:, 3:5] / MEAN_LINE_GAIN
        cases.append(
            {
                "kind": "reflexed-mean-line",
                "line": line,
                "cl": cl,
                "p": xp,
                "x": x4.tolist(),
                "mean_line": np.where(np.isnan(mean), None, mean.round(10)).tolist(),
            }
        )
    # The published-table stations of R824 / R903 (fixtures), for the "shared deviation" test.
    for fixture, key in (("r824_naca6_thickness.json", "tables"), ("r903_naca6a.json", "tables")):
        tables = json.loads((FIXTURE.parent / fixture).read_text())[key]
        for t in tables:
            if "x_percent" not in t:
                continue
            xt = np.array(t["x_percent"]) / 100.0
            res = run(t["family"], t["thickness"], xt)
            cases.append(
                _case(
                    "table-stations",
                    t["family"],
                    t["thickness"],
                    res,
                    table=t["name"],
                    x=xt.tolist(),
                    achieved_toc=tc(t["family"], t["thickness"]),
                )
            )
    version = subprocess.run(
        [os.environ.get("FC", "gfortran"), "--version"], capture_output=True, text=True, check=False
    ).stdout.splitlines()
    return {
        "provenance": {
            "program": "PDAS naca456 (R. L. Carmichael), public domain; test oracle only (D-031)",
            "archive": "https://www.pdas.com/packages/naca456.zip",
            "archive_sha256": ARCHIVE_SHA256,
            "build": "scripts/build_naca456.sh (gfortran -O2 -fdefault-real-8)",
            "compiler": version[0] if version else "unknown",
            "run": "tests/naca456_oracle.py generate(): chord = 100, dencode = 0, scaled block / 100",
            "achieved_toc": "maximum thickness of the symmetric section, achieved_thickness()",
            "six-thickness": "upper/lower: scaled block (chord 100) / 100, resolution 1e-8 c",
            "six-cambered": (
                "combined: COMBINED THICKNESS AND CAMBER block (F10.6, resolution 1e-6 c); "
                "mean_line: [y_c, dy_c/dx] from a run at 100 x cl, divided by 100"
            ),
            "x_inversion": (
                "naca456 Thickness6 finds the station by SplineZero with TOL = 1e-6 in x, so its "
                "thickness ordinates carry up to |dy/dx| * 1e-6 of inversion error"
            ),
        },
        "x": x.tolist(),
        "cases": cases,
    }


if __name__ == "__main__":  # pragma: no cover - regeneration helper
    import sys

    data = generate()
    if "--write" in sys.argv:
        FIXTURE.write_text(json.dumps(data, indent=0) + "\n")
        print(f"wrote {FIXTURE} ({len(data['cases'])} cases)")
    else:
        print(json.dumps(data["provenance"], indent=1))
