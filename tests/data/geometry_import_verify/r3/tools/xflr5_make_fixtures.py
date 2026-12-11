"""Writes the round-3 XFLR5 verifier fixtures into ../xflr5 (stdlib only; run with
``python -I xflr5_make_fixtures.py`` in this directory): R3-D1, foil switches between .dat
foils that need the geometry module's normalisation. Values are arbitrary test values.

Foils (Selig order, NACA 2412-type ordinates, 61 points):
* ``r3rot``: chord line rotated by 3° about the LE (TE at y = −sin 3°);
* ``r3off``: LE at (0.05, 0.02) instead of the origin;
* ``r3big``: chord 1.3 (x and y scaled);
* ``r3open``: open trailing edge (upper TE +0.006, lower −0.006);
* ``r3norm``: already normalised (NACA 4412-type ordinates).

switch.xml: one symmetric main wing whose zero-length panels switch r3rot → r3off → r3big →
r3open → r3norm, with dihedral and twist changes at the switches (the inboard foil of each
switch is the one that needs normalising). switch_mm.xml: the same in mm with a wing offset.
"""

import math
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE.parent / "xflr5"
N = 30


def naca4(m, p, t):
    xs = [0.5 * (1 - math.cos(math.pi * i / N)) for i in range(N + 1)]

    def yt(x):
        return (
            5
            * t
            * (0.2969 * math.sqrt(x) - 0.1260 * x - 0.3516 * x**2 + 0.2843 * x**3 - 0.1036 * x**4)
        )

    def yc(x):
        if x < p:
            return m / p**2 * (2 * p * x - x * x)
        return m / (1 - p) ** 2 * ((1 - 2 * p) + 2 * p * x - x * x)

    up = [(x, yc(x) + yt(x)) for x in reversed(xs)]  # TE upper -> LE
    lo = [(x, yc(x) - yt(x)) for x in xs[1:]]  # LE -> TE lower
    return up + lo


def rot(pts, deg):
    c, s = math.cos(math.radians(deg)), math.sin(math.radians(deg))
    return [(x * c + y * s, -x * s + y * c) for x, y in pts]


def foils():
    base = naca4(0.02, 0.4, 0.12)
    opened = [(x, y + (0.006 * x if i < N + 1 else -0.006 * x)) for i, (x, y) in enumerate(base)]
    return {
        "r3rot": rot(base, 3.0),
        "r3off": [(x + 0.05, y + 0.02) for x, y in base],
        "r3big": [(1.3 * x, 1.3 * y) for x, y in base],
        "r3open": opened,
        "r3norm": naca4(0.04, 0.4, 0.12),
    }


def dat(name, pts):
    return name + "\n" + "".join(f" {x:.8f} {y:.8f}\n" for x, y in pts)


def sec(y, c, x, d, t, foil):
    return (
        f"<Section><y_position>{y}</y_position><Chord>{c}</Chord><xOffset>{x}</xOffset>"
        f"<Dihedral>{d}</Dihedral><Twist>{t}</Twist><Left_Side_FoilName>{foil}</Left_Side_FoilName>"
        f"<Right_Side_FoilName>{foil}</Right_Side_FoilName></Section>"
    )


def plane(name, k, pos, secs):
    s = "".join(sec(*x) for x in secs)
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE explane>\n<explane version="1.0">'
        f"<Units><length_unit_to_meter>{k}</length_unit_to_meter><mass_unit_to_kg>1</mass_unit_to_kg></Units>"
        f"<Plane><Name>{name}</Name><has_body>false</has_body>"
        f"<wing><Name>Main Wing</Name><Type>MAINWING</Type><Position>{pos[0]}, {pos[1]}, {pos[2]}</Position>"
        "<Tilt_angle>1.0</Tilt_angle><Symetric>true</Symetric><isFin>false</isFin><isDoubleFin>false</isDoubleFin>"
        f"<isSymFin>false</isSymFin><Sections>{s}</Sections></wing></Plane></explane>\n"
    )


# (y, chord, xOffset, dihedral, twist, foil); zero-length panels at y = 0.5, 1.0, 1.4, 1.8
SECS = [
    (0.0, 0.40, 0.00, 2, 1.0, "r3rot"),
    (0.5, 0.36, 0.02, 2, 0.0, "r3rot"),
    (0.5, 0.36, 0.02, 6, 2.0, "r3off"),
    (1.0, 0.32, 0.05, 6, -1.0, "r3off"),
    (1.0, 0.32, 0.05, 0, -1.0, "r3big"),
    (1.4, 0.28, 0.08, 0, 1.0, "r3big"),
    (1.4, 0.28, 0.08, 10, -2.0, "r3open"),
    (1.8, 0.22, 0.12, 10, -2.5, "r3open"),
    (1.8, 0.22, 0.12, -4, 0.0, "r3norm"),
    (2.2, 0.15, 0.17, -4, -3.0, "r3norm"),
]

if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    for n, p in foils().items():
        (OUT / f"{n}.dat").write_text(dat(n, p))
    (OUT / "switch.xml").write_text(plane("R3 switch", 1, (0, 0, 0), SECS))
    mm = [(y * 1000, c * 1000, x * 1000, d, t, f) for y, c, x, d, t, f in SECS]
    (OUT / "switch_mm.xml").write_text(plane("R3 switch mm", 0.001, (30, 40, -15), mm))
