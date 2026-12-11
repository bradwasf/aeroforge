"""Test geometries (AeroSandbox objects, structural axes x aft / y right / z up).

These are synthetic configurations defined here, not models of real aircraft.
"""

from __future__ import annotations

import numpy as np


def elliptic_wing_airplane(aspect_ratio: float, n_sections: int, span: float = 8.0,
                           airfoil: str = "naca0012"):
    """Planar, untwisted elliptic wing with a straight (unswept) quarter-chord line.

    Sections at y = (b/2) sin θ, θ uniform in [0, π/2] (cosine clustering at the tip).
    Chord c(y) = c0 sqrt(1 − (2y/b)²), c0 = 4S/(πb), S = b²/AR. The tip chord is clipped
    to 1e-3·c0 so the last panel is non-degenerate. Reference: S, b, c_ref = c0 (exact,
    not the polygonal area), moment reference at the root quarter chord.
    """
    import aerosandbox as asb

    S = span**2 / aspect_ratio
    c0 = 4 * S / (np.pi * span)
    xsecs = []
    for th in np.linspace(0.0, np.pi / 2, n_sections + 1):
        y = span / 2 * np.sin(th)
        c = max(c0 * np.sqrt(max(1 - (2 * y / span) ** 2, 0.0)), 1e-3 * c0)
        xsecs.append(asb.WingXSec(xyz_le=[0.25 * (c0 - c), y, 0.0], chord=c,
                                  airfoil=asb.Airfoil(airfoil)))
    return asb.Airplane(
        name=f"elliptic AR{aspect_ratio}",
        xyz_ref=[0.25 * c0, 0.0, 0.0],
        wings=[asb.Wing(name="wing", xsecs=xsecs, symmetric=True)],
        s_ref=S, b_ref=span, c_ref=c0,
    )


def rectangular_wing_airplane(span: float = 10.0, chord: float = 1.0, n_sections: int = 1,
                              airfoil: str = "naca0012", twist_deg: float = 0.0):
    import aerosandbox as asb

    xsecs = [asb.WingXSec(xyz_le=[0.0, y, 0.0], chord=chord, twist=twist_deg,
                          airfoil=asb.Airfoil(airfoil))
             for y in np.linspace(0, span / 2, n_sections + 1)]
    return asb.Airplane(name="rect", xyz_ref=[0.25 * chord, 0, 0],
                        wings=[asb.Wing(name="wing", xsecs=xsecs, symmetric=True)],
                        s_ref=span * chord, b_ref=span, c_ref=chord)


def conventional_airplane(x_cg: float = 0.25, with_controls: bool = True):
    """Light-aircraft-like synthetic configuration: tapered wing, horizontal tail, vertical fin.

    Wing: span 10 m, root chord 1.6 m, tip chord 1.0 m, LE at x=0, dihedral 3°, NACA 2412.
    Horizontal tail: span 3.6 m, chord 0.8 m, LE at x=4.5 m, NACA 0012, elevator (hinge 0.6c).
    Fin: height 1.4 m, root chord 1.0 m, tip 0.6 m, LE at x=4.4 m, NACA 0012, rudder (hinge 0.6c).
    Ailerons on the outer wing panel (hinge 0.75c). Reference S, b, c̄ from the wing.
    """
    import aerosandbox as asb

    def cs(name, symmetric, hinge):
        return [asb.ControlSurface(name=name, symmetric=symmetric, hinge_point=hinge)] if (
            with_controls) else []

    y_mid, y_tip = 2.5, 5.0
    dz = np.tan(np.radians(3.0))
    wing = asb.Wing(name="wing", symmetric=True, xsecs=[
        asb.WingXSec(xyz_le=[0, 0, 0], chord=1.6, airfoil=asb.Airfoil("naca2412")),
        asb.WingXSec(xyz_le=[0.15, y_mid, y_mid * dz], chord=1.3, airfoil=asb.Airfoil("naca2412"),
                     control_surfaces=cs("aileron", False, 0.75)),
        asb.WingXSec(xyz_le=[0.3, y_tip, y_tip * dz], chord=1.0, airfoil=asb.Airfoil("naca2412")),
    ])
    htail = asb.Wing(name="htail", symmetric=True, xsecs=[
        asb.WingXSec(xyz_le=[4.5, 0, 0.2], chord=0.8, airfoil=asb.Airfoil("naca0012"),
                     control_surfaces=cs("elevator", True, 0.6)),
        asb.WingXSec(xyz_le=[4.6, 1.8, 0.2], chord=0.6, airfoil=asb.Airfoil("naca0012")),
    ])
    fin = asb.Wing(name="fin", symmetric=False, xsecs=[
        asb.WingXSec(xyz_le=[4.4, 0, 0.2], chord=1.0, airfoil=asb.Airfoil("naca0012"),
                     control_surfaces=cs("rudder", True, 0.6)),
        asb.WingXSec(xyz_le=[4.9, 0, 1.6], chord=0.6, airfoil=asb.Airfoil("naca0012")),
    ])
    S = wing.area()
    return asb.Airplane(name="conventional", xyz_ref=[x_cg, 0, 0], wings=[wing, htail, fin],
                        s_ref=S, b_ref=wing.span(), c_ref=wing.mean_aerodynamic_chord())


CONTROL_SURFACES = {"elevator": ["elevator"], "aileron": ["aileron"], "rudder": ["rudder"]}
