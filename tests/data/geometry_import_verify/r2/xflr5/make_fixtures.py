"""Writes the round-2 XFLR5 verifier fixtures (stdlib only; run with ``python -I`` in this
directory). Hand-written test planes, not real aircraft. Values are arbitrary test values
chosen to exercise: zero-length panels with twist jumps (GI-V8), wing point masses with
Position.y (GI-V9), symmetric-fin Tilt (GI-V10), fin roots with dihedral and twist (GI-V11)
and the bounds of every section (GI-V12). Expected geometry comes from the verifier's port of
XFLR5's construction in tests/verify_geometry_import_xflr5.py, not from these files.

Section tuples: (y_position, chord, xOffset, dihedral °, twist °, foil).
"""

from pathlib import Path

HERE = Path(__file__).resolve().parent


def _sec(y, c, x, d, t, foil):
    return (
        f"<Section><y_position>{y}</y_position><Chord>{c}</Chord><xOffset>{x}</xOffset>"
        f"<Dihedral>{d}</Dihedral><Twist>{t}</Twist><Left_Side_FoilName>{foil}</Left_Side_FoilName>"
        f"<Right_Side_FoilName>{foil}</Right_Side_FoilName></Section>"
    )


def _masses(ms):
    if not ms:
        return ""
    body = "".join(
        f"<Point_Mass><Tag>{tag}</Tag><Mass>{m}</Mass><coordinates>{x}, {y}, {z}</coordinates></Point_Mass>"
        for tag, m, (x, y, z) in ms
    )
    return f"<Inertia>{body}</Inertia>"


def _wing(name, typ, pos, tilt, secs, *, fin=False, dbl=False, symfin=False, masses=()):
    b = {True: "true", False: "false"}
    return (
        f"<wing><Name>{name}</Name><Type>{typ}</Type><Position>{pos[0]}, {pos[1]}, {pos[2]}</Position>"
        f"<Tilt_angle>{tilt}</Tilt_angle><Symetric>true</Symetric><isFin>{b[fin]}</isFin>"
        f"<isDoubleFin>{b[dbl]}</isDoubleFin><isSymFin>{b[symfin]}</isSymFin>{_masses(masses)}"
        f"<Sections>{''.join(_sec(*s) for s in secs)}</Sections></wing>"
    )


def _plane(name, k, km, wings, masses=()):
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE explane>\n<explane version="1.0">'
        f"<Units><length_unit_to_meter>{k}</length_unit_to_meter><mass_unit_to_kg>{km}</mass_unit_to_kg></Units>"
        f"<Plane><Name>{name}</Name>{_masses(masses)}<has_body>false</has_body>{''.join(wings)}</Plane></explane>\n"
    )


ELEV = _wing("Elevator", "ELEVATOR", (1.1, 0, 0.05), -1.0,
             [(0, 0.16, 0, 0, 0, "NACA 0009"), (0.3, 0.1, 0.04, 0, 0, "NACA 0009")])  # fmt: skip

FILES = {
    # GI-V8: twist jump +3° at a zero-length panel, same dihedral, same chord (m / kg)
    "zlp_plus3.xml": _plane(
        "ZLP plus 3",
        1,
        1,
        [
            _wing(
                "Main Wing",
                "MAINWING",
                (0, 0, 0),
                1.5,
                [
                    (0, 0.3, 0, 2, 1, "NACA 2412"),
                    (0.4, 0.28, 0.01, 2, 1, "NACA 2412"),
                    (0.4, 0.28, 0.01, 2, 4, "NACA 2412"),
                    (0.9, 0.2, 0.05, 0, 2, "NACA 2412"),
                ],
            ),
            ELEV,
        ],
    ),
    # GI-V8: twist jump −5° with a dihedral change and a chord/offset change and a foil
    # switch at the zero-length panel; wing Position.y ≠ 0 with a wing point mass (mm / g)
    "zlp_minus5_dih.xml": _plane(
        "ZLP minus 5",
        0.001,
        0.001,
        [
            _wing(
                "Main Wing",
                "MAINWING",
                (20, 35, 10),
                -0.5,
                [
                    (0, 250, 0, 3, 0, "NACA 2412"),
                    (350, 220, 10, 3, 1, "NACA 2412"),
                    (350, 200, 20, 8, -4, "NACA 4412"),
                    (800, 150, 40, 8, -5, "NACA 4412"),
                    (1000, 100, 60, 0, -6, "NACA 4412"),
                ],
                masses=[("ws", 15, (80, 300, -4))],
            ),
            _wing(
                "Elevator",
                "ELEVATOR",
                (900, 0, 50),
                1.0,
                [(0, 150, 0, -6, 1, "NACA 0009"), (260, 100, 25, 0, -1, "NACA 0009")],
            ),
        ],
    ),
    # multi-panel wing (dihedral 0/8/25/−5), elevator at 35° dihedral, single fin with root
    # dihedral, twist, negative tilt and Position.y ≠ 0 carrying point masses (in / oz)
    "multi.xml": _plane(
        "Multi",
        0.0254,
        0.028349523125,
        [
            _wing(
                "Main Wing",
                "MAINWING",
                (2, 0, 1),
                -1.0,
                [
                    (0, 12, 0, 0, 2, "NACA 2412"),
                    (10, 11, 0.5, 8, 1, "NACA 2412"),
                    (22, 9, 1.5, 25, -1, "NACA 2412"),
                    (30, 7, 2.5, -5, -2, "NACA 2412"),
                    (36, 5, 3.5, 0, -3, "NACA 2412"),
                ],
            ),
            _wing(
                "Elevator",
                "ELEVATOR",
                (40, 0, 2),
                0.5,
                [(0, 7, 0, 35, 1, "NACA 0009"), (9, 4, 2, 0, -1, "NACA 0009")],
            ),
            _wing(
                "Fin",
                "FIN",
                (42, 2, 1.5),
                -4.0,
                [
                    (0, 8, 0, 12, 3, "NACA 2410"),
                    (5, 6, 1.5, -6, 1, "NACA 2410"),
                    (10, 4, 3, 0, -2, "NACA 2410"),
                ],
                fin=True,
                masses=[("finservo", 0.5, (2, 1, 3))],
            ),
        ],
        masses=[("nose", 3, (-4, 0, 0))],
    ),
    # double fin: three sections, toe-in dihedral, twist, negative tilt, masses (m / kg)
    "double_fin3.xml": _plane(
        "Double fin 3",
        1,
        1,
        [
            _wing(
                "Main Wing",
                "MAINWING",
                (0, 0, 0),
                0,
                [(0, 0.3, 0, 4, 0, "NACA 2412"), (1.0, 0.18, 0.06, 0, -1, "NACA 2412")],
            ),
            _wing(
                "Twin Fin",
                "FIN",
                (1.2, 0.3, 0.05),
                -7.0,
                [
                    (0, 0.22, 0, -6, -3, "NACA 2410"),
                    (0.12, 0.18, 0.03, 5, 1, "NACA 2410"),
                    (0.25, 0.12, 0.08, 0, 2, "NACA 2410"),
                ],
                fin=True,
                dbl=True,
                masses=[("tfm", 0.04, (0.05, 0.02, 0.1))],
            ),
        ],
    ),
    # single fin with a large root dihedral and twist, three sections, positive tilt (mm / g)
    "fin_rootdih.xml": _plane(
        "Fin root dihedral",
        0.001,
        0.001,
        [
            _wing(
                "Main Wing",
                "MAINWING",
                (0, 0, 0),
                2.0,
                [(0, 250, 0, 0, 0, "NACA 2412"), (900, 160, 50, 0, -2, "NACA 2412")],
            ),
            _wing(
                "Fin",
                "FIN",
                (1000, 0, 30),
                6.0,
                [
                    (0, 200, 0, 15, 4, "NACA 2408"),
                    (120, 160, 30, 0, 2, "NACA 2408"),
                    (260, 100, 80, 0, 0, "NACA 2408"),
                ],
                fin=True,
            ),
        ],
    ),
    # elevator and main wing with anhedral and a foil switch at a zero-length panel (m / kg)
    "anhedral_switch.xml": _plane(
        "Anhedral switch",
        1,
        1,
        [
            _wing(
                "Main Wing",
                "MAINWING",
                (0.1, 0, -0.02),
                3.0,
                [
                    (0, 0.32, 0, -4, 2, "NACA 4412"),
                    (0.5, 0.26, 0.02, -4, 0, "NACA 4412"),
                    (0.5, 0.26, 0.02, 6, 0, "NACA 0012"),
                    (1.1, 0.16, 0.09, 0, -2, "NACA 0012"),
                ],
            ),
            _wing(
                "Elevator",
                "ELEVATOR",
                (1.0, 0, 0.1),
                -2.5,
                [
                    (0, 0.15, 0, -10, 0, "NACA 0009"),
                    (0.12, 0.13, 0.01, 4, -1, "NACA 0009"),
                    (0.3, 0.09, 0.05, 0, 1, "NACA 0009"),
                ],
            ),
        ],
    ),
}


def symfin(tilt: float, twist: bool) -> str:
    """GI-V10: the round-1 sym_fin.xml fin with Tilt_angle ``tilt`` (°), optionally twisted."""
    tw = (2.0, -1.0) if twist else (0, 0)
    return _plane(f"SymFin {tilt} {twist}", 1, 1, [
        _wing("Main Wing", "MAINWING", (0, 0, 0), 0, [
            (0, 0.3, 0, 0, 0, "NACA 2412"), (1, 0.2, 0.05, 0, 0, "NACA 2412")]),
        _wing("Cruciform Fin", "FIN", (1.2, 0, 0.05), tilt, [
            (0, 0.25, 0, 0, tw[0], "NACA 0010"), (0.3, 0.15, 0.08, 0, tw[1], "NACA 0010")],
            fin=True, symfin=True)])  # fmt: skip


for t in (-6, 2, 4, 10):
    for tw in (False, True):
        FILES[f"symfin_T{t}{'_tw' if tw else ''}.xml"] = symfin(t, tw)

if __name__ == "__main__":
    for name, text in FILES.items():
        (HERE / name).write_text(text)
    print(len(FILES), "files")
