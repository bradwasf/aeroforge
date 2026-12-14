"""Write ``validation/reference/units/nist_sp811_factors.json``: the SI factor of every display unit
of ``web/src/lib/units.ts``, computed from exact definitions, for
``web/src/lib/verify_units_nist.test.ts``.

Source: NIST Special Publication 811 (2008 edition), "Guide for the Use of the International
System of Units (SI)", Appendix B.8/B.9 (factors, those marked exact) and §B.6 definitions:
ft = 0.3048 m, in = 0.0254 m, mi = 1609.344 m, nmi = 1852 m, lb (avoirdupois) = 0.45359237 kg,
standard acceleration of gravity g_n = 9.80665 m/s² (so lbf = 0.45359237 × 9.80665 N), US gallon
= 231 in³, hp (550 ft·lbf/s), °R and °F intervals = 5/9 K, h = 3600 s, deg = π/180 rad.
Every factor is an exact rational (π to 60 decimal places, far beyond binary64) rounded once
to binary64. Run: ``uv run python validation/scripts/gen_nist_unit_factors.py``.
"""

from __future__ import annotations

import json
from fractions import Fraction as F
from pathlib import Path

# π to 60 decimal places (OEIS A000796)
PI = F("3.141592653589793238462643383279502884197169399375105820974944")

FT, INCH, NMI, MILE = F("0.3048"), F("0.0254"), F(1852), F("1609.344")
LBM, GN = F("0.45359237"), F("9.80665")
LBF = LBM * GN
SLUG = LBF / FT  # lbf·s²/ft
HP = 550 * FT * LBF  # ft·lbf/s
HOUR = F(3600)
GAL = 231 * INCH**3
DEG = PI / 180
RANKINE = F(5, 9)

# symbol -> (exact SI factor, dimension exponents of (m, kg, s, K, A, rad))
L, A2, V3, M, T, K, ANG = (1, 0, 0, 0, 0, 0), (2, 0, 0, 0, 0, 0), (3, 0, 0, 0, 0, 0), (0, 1, 0, 0, 0, 0), \
    (0, 0, 1, 0, 0, 0), (0, 0, 0, 1, 0, 0), (0, 0, 0, 0, 0, 1)
SPEED, ACC, FORCE, PRESS = (1, 0, -1, 0, 0, 0), (1, 0, -2, 0, 0, 0), (1, 1, -2, 0, 0, 0), (-1, 1, -2, 0, 0, 0)
ENERGY, POWER, DENS, INERT = (2, 1, -2, 0, 0, 0), (2, 1, -3, 0, 0, 0), (-3, 1, 0, 0, 0, 0), (2, 1, 0, 0, 0, 0)
RATE, SPEC_E, TSFC, BSFC = (0, 0, -1, 0, 0, 1), (2, 0, -2, 0, 0, 0), (-1, 0, 1, 0, 0, 0), (-2, 0, 2, 0, 0, 0)
VOLT, CHARGE, CURR, FREQ = (2, 1, -3, 0, -1, 0), (0, 0, 1, 0, 1, 0), (0, 0, 0, 0, 1, 0), (0, 0, -1, 0, 0, 0)
MFLOW, STIFF, DAMP, NONE = (0, 1, -1, 0, 0, 0), (0, 1, -2, 0, 0, 0), (0, 1, -1, 0, 0, 0), (0, 0, 0, 0, 0, 0)

UNITS: dict[str, tuple[F, tuple[int, ...]]] = {
    "1": (F(1), NONE), "-": (F(1), NONE), "%": (F(1, 100), NONE),
    "m": (F(1), L), "mm": (F(1, 1000), L), "cm": (F(1, 100), L), "km": (F(1000), L),
    "ft": (FT, L), "in": (INCH, L), "nmi": (NMI, L), "mi": (MILE, L),
    "m^2": (F(1), A2), "cm^2": (F(1, 10**4), A2), "mm^2": (F(1, 10**6), A2), "ft^2": (FT**2, A2),
    "in^2": (INCH**2, A2),
    "m^3": (F(1), V3), "L": (F(1, 1000), V3), "gal": (GAL, V3),
    "kg": (F(1), M), "g": (F(1, 1000), M), "t": (F(1000), M), "lb": (LBM, M), "slug": (SLUG, M),
    "s": (F(1), T), "min": (F(60), T), "h": (HOUR, T),
    "K": (F(1), K), "delta_degC": (F(1), K), "delta_degR": (RANKINE, K), "delta_degF": (RANKINE, K),
    "rad": (F(1), ANG), "deg": (DEG, ANG),
    "m/s": (F(1), SPEED), "km/h": (F(1000) / HOUR, SPEED), "kt": (NMI / HOUR, SPEED), "ft/s": (FT, SPEED),
    "ft/min": (FT / 60, SPEED), "mph": (MILE / HOUR, SPEED),
    "m/s^2": (F(1), ACC), "ft/s^2": (FT, ACC),
    "N": (F(1), FORCE), "kN": (F(1000), FORCE), "lbf": (LBF, FORCE),
    "Pa": (F(1), PRESS), "hPa": (F(100), PRESS), "kPa": (F(1000), PRESS), "MPa": (F(10**6), PRESS),
    "GPa": (F(10**9), PRESS), "psf": (LBF / FT**2, PRESS), "psi": (LBF / INCH**2, PRESS),
    "J": (F(1), ENERGY), "kJ": (F(1000), ENERGY), "MJ": (F(10**6), ENERGY), "Wh": (HOUR, ENERGY),
    "kWh": (1000 * HOUR, ENERGY),
    "W": (F(1), POWER), "kW": (F(1000), POWER), "hp": (HP, POWER),
    "kg/m^3": (F(1), DENS), "kg/L": (F(1000), DENS), "lb/gal": (LBM / GAL, DENS),
    "kg*m^2": (F(1), INERT), "slug*ft^2": (SLUG * FT**2, INERT),
    "rad/s": (F(1), RATE), "deg/s": (DEG, RATE), "rpm": (2 * PI / 60, RATE),
    "J/kg": (F(1), SPEC_E), "Wh/kg": (HOUR, SPEC_E), "MJ/kg": (F(10**6), SPEC_E),
    "kg/(N*s)": (F(1), TSFC), "lb/(lbf*h)": (LBM / (LBF * HOUR), TSFC),
    "kg/J": (F(1), BSFC), "lb/(hp*h)": (LBM / (HP * HOUR), BSFC), "g/kWh": (F(1, 1000) / (1000 * HOUR), BSFC),
    "V": (F(1), VOLT), "A": (F(1), CURR), "C": (F(1), CHARGE), "Ah": (HOUR, CHARGE),
    "1/s": (F(1), FREQ), "Hz": (F(1), FREQ),
    "N/m": (F(1), STIFF), "kN/m": (F(1000), STIFF), "lbf/ft": (LBF / FT, STIFF), "lbf/in": (LBF / INCH, STIFF),
    "N*s/m": (F(1), DAMP), "lbf*s/ft": (LBF / FT, DAMP),
    "kg/s": (F(1), MFLOW), "kg/h": (1 / HOUR, MFLOW), "lb/h": (LBM / HOUR, MFLOW),
}

# Other spellings the display accepts -> the unit they mean (written from the symbols' meanings:
# NIST SP 811 symbols and common aviation/engineering spellings), never read from units.ts.
ALIASES: dict[str, str] = {
    "lbm": "lb", "degree": "deg", "degrees": "deg", "\u00b0": "deg",
    "kts": "kt", "knot": "kt", "knots": "kt", "fpm": "ft/min", "sec": "s", "hr": "h",
    "ft2": "ft^2", "sq ft": "ft^2", "m2": "m^2", "m3": "m^3",
    "kmh": "km/h", "kph": "km/h", "mps": "m/s",
    "kg m^2": "kg*m^2", "slug ft^2": "slug*ft^2", "US gal": "gal",
}
assert set(ALIASES.values()) <= set(UNITS)


def main() -> None:
    out = Path(__file__).resolve().parents[2] / "validation" / "reference" / "units"
    out.mkdir(parents=True, exist_ok=True)
    rows = {s: {"factor": float(f), "dim": list(d)} for s, (f, d) in UNITS.items()}
    doc = {
        "SOURCE": "NIST SP 811 (2008), Appendix B.8/B.9 exact definitions (see generator docstring); "
                  "exact rationals rounded once to binary64. Public domain (US Government work).",
        "generator": "validation/scripts/gen_nist_unit_factors.py",
        "dimension_order": ["m", "kg", "s", "K", "A", "rad"],
        "units": rows,
        "aliases": ALIASES,
    }
    (out / "nist_sp811_factors.json").write_text(json.dumps(doc, indent=1) + "\n")
    print(f"{len(rows)} units, {len(ALIASES)} aliases written")


if __name__ == "__main__":
    main()
