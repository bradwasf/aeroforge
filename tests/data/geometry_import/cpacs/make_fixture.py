"""Generate ``simple_aircraft.xml``, the hand-authored CPACS 3.5 test fixture for the
AeroForge CPACS importer (not a real aircraft). Run: ``uv run python make_fixture.py``.

Airfoils: NACA 0012 and 2412 from ``aeroforge.geometry.naca4`` (30 cosine intervals), written
TE → lower → LE → upper → TE as CPACS specifies. Fuselage profile: a unit circle (diameter 2)
starting at the bottom, 24 points, as in the CPACS documentation's profile example layout.
"""

from __future__ import annotations

import itertools
import math
from pathlib import Path

from aeroforge.geometry import naca4


def vec(values: list[float]) -> str:
    return ";".join(repr(round(v, 12)) for v in values)


def airfoil(uid: str, code: str) -> str:
    sel = naca4(code, 30).selig()[::-1]  # lower side first
    x, z = sel[:, 0].tolist(), sel[:, 1].tolist()
    return (
        f'      <wingAirfoil uID="{uid}"><name>NACA{code}</name><pointList>'
        f"<x>{vec(x)}</x><y>{vec([0.0] * len(x))}</y><z>{vec(z)}</z></pointList></wingAirfoil>\n"
    )


def circle() -> str:
    n = 24
    phi = [-math.pi / 2 + 2 * math.pi * k / n for k in range(n + 1)]
    y = [math.cos(p) for p in phi]
    z = [math.sin(p) for p in phi]
    return (
        '      <fuselageProfile uID="circleProfile"><name>circle</name><pointList>'
        f"<x>{vec([0.0] * len(y))}</x><y>{vec(y)}</y><z>{vec(z)}</z></pointList></fuselageProfile>\n"
    )


def T(sc=(1, 1, 1), rot=(0, 0, 0), tr=(0, 0, 0), ref: str | None = None) -> str:
    r = f' refType="{ref}"' if ref else ""
    return (
        f"<transformation><scaling><x>{sc[0]}</x><y>{sc[1]}</y><z>{sc[2]}</z></scaling>"
        f"<rotation><x>{rot[0]}</x><y>{rot[1]}</y><z>{rot[2]}</z></rotation>"
        f"<translation{r}><x>{tr[0]}</x><y>{tr[1]}</y><z>{tr[2]}</z></translation></transformation>"
    )


def section(uid: str, prof_tag: str, prof: str, sc: float, rot=(0, 0, 0), tr=(0, 0, 0)) -> str:
    return (
        f'<section uID="{uid}"><name>{uid}</name>{T(rot=rot, tr=tr)}<elements>'
        f'<element uID="{uid}_el"><name>{uid}_el</name><{prof_tag}>{prof}</{prof_tag}>{T(sc=(sc, sc, sc))}</element>'
        "</elements></section>"
    )


def positioning(
    uid: str, length: float, sweep: float, dihedral: float, frm: str | None, to: str
) -> str:
    f = f"<fromSectionUID>{frm}</fromSectionUID>" if frm else ""
    return (
        f'<positioning uID="{uid}"><name>{uid}</name><length>{length}</length><sweepAngle>{sweep}</sweepAngle>'
        f"<dihedralAngle>{dihedral}</dihedralAngle>{f}<toSectionUID>{to}</toSectionUID></positioning>"
    )


def segments(prefix: str, els: list[str]) -> str:
    return "".join(
        f'<segment uID="{prefix}_seg{i}"><name>{prefix}_seg{i}</name><fromElementUID>{a}</fromElementUID><toElementUID>{b}</toElementUID></segment>'
        for i, (a, b) in enumerate(itertools.pairwise(els))
    )


def main() -> None:
    d = 4.0  # main-wing dihedral (both panels); sections rotated about x by the same angle
    fus = (
        '<fuselage uID="fuselage"><name>Fuselage</name>'
        + T()
        + "<sections>"
        + section("f0", "profileUID", "circleProfile", 0.05)
        + section("f1", "profileUID", "circleProfile", 0.6)
        + section("f2", "profileUID", "circleProfile", 0.6, tr=(0, 0, 0.05))
        + section("f3", "profileUID", "circleProfile", 0.2, tr=(0, 0, 0.3))
        + "</sections><positionings>"
        + positioning("fp1", 1.5, 90, 0, "f0", "f1")
        + positioning("fp2", 4.0, 90, 0, "f1", "f2")
        + positioning("fp3", 3.5, 90, 0, "f2", "f3")
        + "</positionings><segments>"
        + segments("fus", ["f0_el", "f1_el", "f2_el", "f3_el"])
        + "</segments></fuselage>"
    )
    wing = (
        '<wing uID="wing" symmetry="x-z-plane"><name>Wing</name><parentUID>fuselage</parentUID>'
        + T(tr=(2.5, 0, 0.2), ref="absLocal")
        + "<sections>"
        + section("w0", "airfoilUID", "naca2412", 1.6, rot=(d, 0, 0))
        + section("w1", "airfoilUID", "naca2412", 1.2, rot=(d, -1.0, 0))
        + section("w2", "airfoilUID", "naca0012", 0.7, rot=(d, -3.0, 0))
        + "</sections><positionings>"
        + positioning("wp1", 3.0, 6.0, d, None, "w1")
        + positioning("wp2", 2.5, 14.0, d, "w1", "w2")
        + "</positionings><segments>"
        + segments("wing", ["w0_el", "w1_el", "w2_el"])
        + '</segments><componentSegments><componentSegment uID="wing_cs"><name>cs</name>'
        "<fromElementUID>w0_el</fromElementUID><toElementUID>w2_el</toElementUID>"
        "<controlSurfaces><trailingEdgeDevices>"
        '<trailingEdgeDevice uID="aileron"><name>Aileron</name><parentUID>wing_cs</parentUID><outerShape>'
        "<innerBorder><etaLE><eta>0.6</eta><referenceUID>wing_cs</referenceUID></etaLE><xsiLE><xsi>0.75</xsi><referenceUID>wing_cs</referenceUID></xsiLE></innerBorder>"
        "<outerBorder><etaLE><eta>0.95</eta><referenceUID>wing_cs</referenceUID></etaLE><xsiLE><xsi>0.75</xsi><referenceUID>wing_cs</referenceUID></xsiLE></outerBorder>"
        "</outerShape><path><steps>"
        "<step><controlParameter>-1</controlParameter><hingeLineRotation>-20</hingeLineRotation></step>"
        "<step><controlParameter>0</controlParameter><hingeLineRotation>0</hingeLineRotation></step>"
        "<step><controlParameter>1</controlParameter><hingeLineRotation>15</hingeLineRotation></step>"
        "</steps></path></trailingEdgeDevice>"
        '<trailingEdgeDevice uID="flap"><name>Flap</name><parentUID>wing_cs</parentUID><outerShape>'
        "<innerBorder><etaLE><eta>0.1</eta><referenceUID>wing_seg0</referenceUID></etaLE><xsiLE><xsi>0.7</xsi><referenceUID>wing_seg0</referenceUID></xsiLE></innerBorder>"
        "<outerBorder><etaLE><eta>0.9</eta><referenceUID>wing_seg0</referenceUID></etaLE><xsiLE><xsi>0.7</xsi><referenceUID>wing_seg0</referenceUID></xsiLE></outerBorder>"
        "</outerShape><path><steps>"
        "<step><controlParameter>0</controlParameter><hingeLineRotation>0</hingeLineRotation></step>"
        "<step><controlParameter>1</controlParameter><hingeLineRotation>35</hingeLineRotation></step>"
        "</steps></path></trailingEdgeDevice>"
        "</trailingEdgeDevices></controlSurfaces></componentSegment></componentSegments></wing>"
    )
    htp = (
        '<wing uID="htp" symmetry="x-z-plane"><name>Horizontal Tailplane</name>'
        + T(tr=(8.2, 0, 0.4))
        + "<sections>"
        + section("h0", "airfoilUID", "naca0012", 0.9, rot=(0, 1.5, 0))
        + section("h1", "airfoilUID", "naca0012", 0.5, rot=(0, 1.5, 0))
        + "</sections><positionings>"
        + positioning("hp1", 1.6, 20, 0, None, "h1")
        + "</positionings><segments>"
        + segments("htp", ["h0_el", "h1_el"])
        + '</segments><componentSegments><componentSegment uID="htp_cs"><name>cs</name>'
        "<fromElementUID>h0_el</fromElementUID><toElementUID>h1_el</toElementUID>"
        "<controlSurfaces><trailingEdgeDevices>"
        '<trailingEdgeDevice uID="elevator"><name>Elevator</name><parentUID>htp_cs</parentUID><outerShape>'
        "<innerBorder><etaLE><eta>0.05</eta><referenceUID>htp_cs</referenceUID></etaLE><xsiLE><xsi>0.65</xsi><referenceUID>htp_cs</referenceUID></xsiLE></innerBorder>"
        "<outerBorder><etaLE><eta>0.95</eta><referenceUID>htp_cs</referenceUID></etaLE><xsiLE><xsi>0.65</xsi><referenceUID>htp_cs</referenceUID></xsiLE></outerBorder>"
        "</outerShape><path><steps>"
        "<step><controlParameter>-1</controlParameter><hingeLineRotation>-25</hingeLineRotation></step>"
        "<step><controlParameter>1</controlParameter><hingeLineRotation>20</hingeLineRotation></step>"
        "</steps></path></trailingEdgeDevice></trailingEdgeDevices></controlSurfaces></componentSegment></componentSegments></wing>"
    )
    vtp = (
        '<wing uID="vtp"><name>Vertical Tailplane</name>'
        + T(rot=(90, 0, 0), tr=(8.0, 0, 0.5))
        + "<sections>"
        + section("v0", "airfoilUID", "naca0012", 1.2)
        + section("v1", "airfoilUID", "naca0012", 0.6)
        + "</sections><positionings>"
        + positioning("vp1", 1.4, 30, 0, None, "v1")
        + "</positionings><segments>"
        + segments("vtp", ["v0_el", "v1_el"])
        + '</segments><componentSegments><componentSegment uID="vtp_cs"><name>cs</name>'
        "<fromElementUID>v0_el</fromElementUID><toElementUID>v1_el</toElementUID>"
        "<controlSurfaces><trailingEdgeDevices>"
        '<trailingEdgeDevice uID="rudder"><name>Rudder</name><parentUID>vtp_cs</parentUID><outerShape>'
        "<innerBorder><etaLE><eta>0.1</eta><referenceUID>vtp_cs</referenceUID></etaLE><xsiLE><xsi>0.7</xsi><referenceUID>vtp_cs</referenceUID></xsiLE></innerBorder>"
        "<outerBorder><etaLE><eta>0.9</eta><referenceUID>vtp_cs</referenceUID></etaLE><xsiLE><xsi>0.7</xsi><referenceUID>vtp_cs</referenceUID></xsiLE></outerBorder>"
        "</outerShape><path><steps>"
        "<step><controlParameter>-1</controlParameter><hingeLineRotation>-30</hingeLineRotation></step>"
        "<step><controlParameter>1</controlParameter><hingeLineRotation>30</hingeLineRotation></step>"
        "</steps></path></trailingEdgeDevice></trailingEdgeDevices></controlSurfaces></componentSegment></componentSegments></wing>"
    )
    text = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        "<!-- Hand-authored CPACS 3.5 test fixture for the AeroForge importer (not a real aircraft);\n"
        "     generated by make_fixture.py. See ../PROVENANCE.md. -->\n"
        "<cpacs>\n"
        "  <header><name>simple test aircraft</name><version>0.1.0</version>"
        '<versionInfos><versionInfo version="0.1.0"><creator>AeroForge tests</creator><timestamp>2026-12-10T00:00:00</timestamp>'
        "<description>fixture</description><cpacsVersion>3.5</cpacsVersion></versionInfo></versionInfos></header>\n"
        "  <vehicles>\n"
        '    <aircraft><model uID="testAircraft"><name>Test Aircraft</name>'
        "<reference><area>12.0</area><length>1.3</length><point><x>3.2</x><y>0</y><z>0.2</z></point></reference>\n"
        f"<fuselages>{fus}</fuselages>\n<wings>{wing}\n{htp}\n{vtp}</wings>\n"
        "</model></aircraft>\n"
        "    <profiles>\n      <fuselageProfiles>\n"
        + circle()
        + "      </fuselageProfiles>\n      <wingAirfoils>\n"
        + airfoil("naca2412", "2412")
        + airfoil("naca0012", "0012")
        + "      </wingAirfoils>\n    </profiles>\n  </vehicles>\n</cpacs>\n"
    )
    (Path(__file__).parent / "simple_aircraft.xml").write_text(text)


if __name__ == "__main__":
    main()
