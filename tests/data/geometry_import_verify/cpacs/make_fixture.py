"""Writes verify.xml: the verifier's CPACS 3 fixture (stdlib only; run with python -I).

Stresses: wing parentUID → fuselage with absLocal translation, a rotated wing transformation,
chained positionings (sweep/dihedral), per-section rotations about x, y and z, element
scaling + translation, a profile whose points are not normalised (chord 2, offset LE), a
trailing-edge device on a component segment spanning two segments, and a fin rolled 90°
with a rudder. Values are arbitrary test values.
"""

import math

N = 40
xs = [0.5 * (1 - math.cos(math.pi * i / N)) for i in range(N + 1)]


def naca4(m, p, t):
    def yt(x):
        return (
            5
            * t
            * (0.2969 * math.sqrt(x) - 0.1260 * x - 0.3516 * x**2 + 0.2843 * x**3 - 0.1036 * x**4)
        )

    def yc(x):
        if m == 0:
            return 0.0
        return (
            m / p**2 * (2 * p * x - x * x)
            if x < p
            else m / (1 - p) ** 2 * ((1 - 2 * p) + 2 * p * x - x * x)
        )

    # CPACS order (TiGL: 'mathematically positive'): TE → lower side → LE → upper side → TE
    lo = [(x, yc(x) - yt(x)) for x in reversed(xs)]
    up = [(x, yc(x) + yt(x)) for x in xs[1:]]
    return lo + up


def plist(pts, plane="xz"):
    a = ";".join(f"{x:.12g}" for x, _ in pts)
    b = ";".join(f"{y:.12g}" for _, y in pts)
    zeros = ";".join("0" for _ in pts)
    if plane == "xz":
        return (
            f'<x mapType="vector">{a}</x><y mapType="vector">{zeros}</y><z mapType="vector">{b}</z>'
        )
    return f'<x mapType="vector">{zeros}</x><y mapType="vector">{a}</y><z mapType="vector">{b}</z>'


def tr(s=(1, 1, 1), r=(0, 0, 0), t=(0, 0, 0), ref=None):
    rt = f' refType="{ref}"' if ref else ""
    return (
        f"<transformation><scaling><x>{s[0]}</x><y>{s[1]}</y><z>{s[2]}</z></scaling>"
        f"<rotation><x>{r[0]}</x><y>{r[1]}</y><z>{r[2]}</z></rotation>"
        f"<translation{rt}><x>{t[0]}</x><y>{t[1]}</y><z>{t[2]}</z></translation></transformation>"
    )


def section(uid, af, s_tr, e_tr):
    return (
        f'<section uID="{uid}"><name>{uid}</name>{s_tr}<elements><element uID="{uid}_E">'
        f"<name>{uid}_E</name><airfoilUID>{af}</airfoilUID>{e_tr}</element></elements></section>"
    )


def pos(uid, length, sweep, dih, frm, to):
    f = f"<fromSectionUID>{frm}</fromSectionUID>" if frm else ""
    return (
        f'<positioning uID="{uid}"><name>{uid}</name><length>{length}</length>'
        f"<sweepAngle>{sweep}</sweepAngle><dihedralAngle>{dih}</dihedralAngle>{f}"
        f"<toSectionUID>{to}</toSectionUID></positioning>"
    )


def seg(uid, a, b):
    return f'<segment uID="{uid}"><name>{uid}</name><fromElementUID>{a}</fromElementUID><toElementUID>{b}</toElementUID></segment>'


def ted(uid, cs, eta0, eta1, xsi, steps):
    st = "".join(
        f"<step><controlParameter>{c}</controlParameter><hingeLineRotation>{h}</hingeLineRotation></step>"
        for c, h in steps
    )
    return (
        f'<trailingEdgeDevice uID="{uid}"><name>{uid}</name><parentUID>{cs}</parentUID>'
        f"<outerShape><innerBorder><etaLE><eta>{eta0}</eta><referenceUID>{cs}</referenceUID></etaLE>"
        f"<xsiLE><xsi>{xsi}</xsi><referenceUID>{cs}</referenceUID></xsiLE></innerBorder>"
        f"<outerBorder><etaLE><eta>{eta1}</eta><referenceUID>{cs}</referenceUID></etaLE>"
        f"<xsiLE><xsi>{xsi}</xsi><referenceUID>{cs}</referenceUID></xsiLE></outerBorder></outerShape>"
        f"<path><innerHingePoint><hingeXsi>{xsi}</hingeXsi><hingeRelHeight>0.5</hingeRelHeight></innerHingePoint>"
        f"<outerHingePoint><hingeXsi>{xsi}</hingeXsi><hingeRelHeight>0.5</hingeRelHeight></outerHingePoint>"
        f"<steps>{st}</steps></path></trailingEdgeDevice>"
    )


a2412 = naca4(0.02, 0.4, 0.12)
# not normalised: chord 2, LE at (0.1, 0.05)
b4415 = [(0.1 + 2 * x, 0.05 + 2 * y) for x, y in naca4(0.04, 0.4, 0.15)]
a0010 = naca4(0.0, 0.4, 0.10)
circ = [(math.cos(2 * math.pi * k / 32), math.sin(2 * math.pi * k / 32)) for k in range(33)]

wing = (
    '<wing uID="W1" symmetry="x-z-plane"><name>MainWing</name><parentUID>F1</parentUID>'
    + tr(r=(1.0, -0.5, 0.0), t=(2.0, 0.0, 0.3), ref="absLocal")
    + "<sections>"
    + section("W1S1", "A2412", tr(r=(0, 2.0, 0)), tr(s=(2.0, 1, 2.0)))
    + section("W1S2", "B4415", tr(r=(3.0, 0.5, 0)), tr(s=(0.8, 1, 0.8), t=(0.05, 0, 0)))
    + section("W1S3", "A2412", tr(r=(6.0, -1.0, 1.0)), tr(s=(0.9, 1, 0.9)))
    + "</sections><positionings>"
    + pos("W1P1", 0.0, 0.0, 0.0, None, "W1S1")
    + pos("W1P2", 4.0, 10.0, 3.0, "W1S1", "W1S2")
    + pos("W1P3", 3.0, 20.0, 6.0, "W1S2", "W1S3")
    + "</positionings><segments>"
    + seg("W1G1", "W1S1_E", "W1S2_E")
    + seg("W1G2", "W1S2_E", "W1S3_E")
    + '</segments><componentSegments><componentSegment uID="W1CS"><name>W1CS</name>'
    + "<fromElementUID>W1S1_E</fromElementUID><toElementUID>W1S3_E</toElementUID>"
    + "<controlSurfaces><trailingEdgeDevices>"
    + ted("aileron", "W1CS", 0.62, 0.93, 0.75, [(-1, -20.0), (0, 0.0), (1, 15.0)])
    + ted("flap", "W1CS", 0.08, 0.45, 0.70, [(0, 0.0), (1, 30.0)])
    + "</trailingEdgeDevices></controlSurfaces></componentSegment></componentSegments></wing>"
)
fin = (
    '<wing uID="V1"><name>Fin</name><parentUID>F1</parentUID>'
    + tr(r=(90.0, 0.0, 0.0), t=(8.0, 0.0, 0.4), ref="absLocal")
    + "<sections>"
    + section("V1S1", "A0010", tr(), tr(s=(1.5, 1, 1.5)))
    + section("V1S2", "A0010", tr(), tr(s=(0.8, 1, 0.8)))
    + "</sections><positionings>"
    + pos("V1P1", 0.0, 0.0, 0.0, None, "V1S1")
    + pos("V1P2", 1.6, 35.0, 0.0, "V1S1", "V1S2")
    + "</positionings><segments>"
    + seg("V1G1", "V1S1_E", "V1S2_E")
    + '</segments><componentSegments><componentSegment uID="V1CS"><name>V1CS</name>'
    + "<fromElementUID>V1S1_E</fromElementUID><toElementUID>V1S2_E</toElementUID>"
    + "<controlSurfaces><trailingEdgeDevices>"
    + ted("rudder", "V1CS", 0.1, 0.9, 0.7, [(-1, -25.0), (1, 25.0)])
    + "</trailingEdgeDevices></controlSurfaces></componentSegment></componentSegments></wing>"
)
fus_secs = "".join(
    section(f"F1S{i + 1}", "CIRC", tr(), tr(s=(1, w, h), t=(x, 0, z)))
    for i, (x, w, h, z) in enumerate(
        [(0.0, 0.2, 0.2, 0.0), (2.0, 0.9, 1.1, 0.05), (9.0, 0.3, 0.4, 0.3)]
    )
).replace("airfoilUID", "profileUID")
fus_pos = "".join(pos(f"F1P{i + 1}", 0.0, 0.0, 0.0, None, f"F1S{i + 1}") for i in range(3))
fus_seg = "".join(seg(f"F1G{i + 1}", f"F1S{i + 1}_E", f"F1S{i + 2}_E") for i in range(2))
fus = (
    '<fuselage uID="F1"><name>Fuselage</name>'
    + tr(t=(0.5, 0.0, -0.2), ref="absGlobal")
    + f"<sections>{fus_secs}</sections><positionings>{fus_pos}</positionings><segments>{fus_seg}</segments></fuselage>"
)
profiles = (
    "<profiles><wingAirfoils>"
    + f'<wingAirfoil uID="A2412"><name>A2412</name><pointList>{plist(a2412)}</pointList></wingAirfoil>'
    + f'<wingAirfoil uID="B4415"><name>B4415</name><pointList>{plist(b4415)}</pointList></wingAirfoil>'
    + f'<wingAirfoil uID="A0010"><name>A0010</name><pointList>{plist(a0010)}</pointList></wingAirfoil>'
    + "</wingAirfoils><fuselageProfiles>"
    + f'<fuselageProfile uID="CIRC"><name>CIRC</name><pointList>{plist(circ, "yz")}</pointList></fuselageProfile>'
    + "</fuselageProfiles></profiles>"
)
doc = (
    '<?xml version="1.0" encoding="utf-8"?>\n<cpacs xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
    "<header><name>verifier fixture</name><version>1.0</version><cpacsVersion>3.5</cpacsVersion>"
    '<versionInfos><versionInfo version="1.0"><creator>verifier</creator><timestamp>2026-12-10T00:00:00</timestamp>'
    "<description>verify/geometry-import</description><cpacsVersion>3.5</cpacsVersion></versionInfo></versionInfos></header>"
    '<vehicles><aircraft><model uID="M1"><name>Verifier</name>'
    "<reference><area>20.0</area><length>1.8</length><point><x>3.0</x><y>0</y><z>0</z></point></reference>"
    f"<fuselages>{fus}</fuselages><wings>{wing}{fin}</wings></model></aircraft>{profiles}</vehicles></cpacs>\n"
)
open("verify.xml", "w").write(doc)
