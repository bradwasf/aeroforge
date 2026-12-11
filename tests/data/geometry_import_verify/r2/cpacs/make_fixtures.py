"""Writes r2_a.xml, r2_b.xml, r2_c.xml: the round-2 verifier's CPACS 3 fixtures (stdlib only;
run with ``python -I make_fixtures.py`` in this directory). Values are arbitrary test values.

* r2_a: one wing, 4 sections / 3 segments with strong changes of sweep, dihedral and taper;
  section rolls (rotation about x) of 3°, 10° and −8°; a component segment over all three
  segments with devices whose inner and outer xsiLE differ, borders at component-segment
  η = 0 and η = 1, and a device whose borders reference a segment (segment η).
* r2_b: a wing with a wing-level rotation (yaw 15°, roll 2°); 5 sections; one component
  segment starting at a middle element (S2 → S4) and one defined tip → root (S5 → S3).
* r2_c: alternating forward/backward sweep, dihedral/anhedral, large chord and twist jumps and
  element x offsets, so that the LE, mid-chord and TE polylines have very different relative
  arc lengths; borders close to the kinks.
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

    lo = [(x, yc(x) - yt(x)) for x in reversed(xs)]  # CPACS: TE → lower → LE → upper → TE
    up = [(x, yc(x) + yt(x)) for x in xs[1:]]
    return lo + up


def plist(pts):
    a = ";".join(f"{x:.12g}" for x, _ in pts)
    b = ";".join(f"{y:.12g}" for _, y in pts)
    zeros = ";".join("0" for _ in pts)
    return f'<x mapType="vector">{a}</x><y mapType="vector">{zeros}</y><z mapType="vector">{b}</z>'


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


def ted(uid, ref0, eta0, xsi0, ref1, eta1, xsi1, steps):
    st = "".join(
        f"<step><controlParameter>{c}</controlParameter><hingeLineRotation>{h}</hingeLineRotation></step>"
        for c, h in steps
    )

    def border(tag, ref, eta, xsi):
        return (
            f"<{tag}><etaLE><eta>{eta}</eta><referenceUID>{ref}</referenceUID></etaLE>"
            f"<xsiLE><xsi>{xsi}</xsi><referenceUID>{ref}</referenceUID></xsiLE></{tag}>"
        )

    return (
        f'<trailingEdgeDevice uID="{uid}"><name>{uid}</name><parentUID>{ref0}</parentUID>'
        f"<outerShape>{border('innerBorder', ref0, eta0, xsi0)}{border('outerBorder', ref1, eta1, xsi1)}</outerShape>"
        f"<path><innerHingePoint><hingeXsi>{xsi0}</hingeXsi><hingeRelHeight>0.5</hingeRelHeight></innerHingePoint>"
        f"<outerHingePoint><hingeXsi>{xsi1}</hingeXsi><hingeRelHeight>0.5</hingeRelHeight></outerHingePoint>"
        f"<steps>{st}</steps></path></trailingEdgeDevice>"
    )


def comp_seg(uid, frm, to, teds):
    return (
        f'<componentSegment uID="{uid}"><name>{uid}</name><fromElementUID>{frm}</fromElementUID>'
        f"<toElementUID>{to}</toElementUID><controlSurfaces><trailingEdgeDevices>{''.join(teds)}"
        "</trailingEdgeDevices></controlSurfaces></componentSegment>"
    )


def wing(uid, name, wtr, secs, poss, segs, css, sym=True):
    s = ' symmetry="x-z-plane"' if sym else ""
    return (
        f'<wing uID="{uid}"{s}><name>{name}</name>{wtr}<sections>{"".join(secs)}</sections>'
        f"<positionings>{''.join(poss)}</positionings><segments>{''.join(segs)}</segments>"
        f"<componentSegments>{''.join(css)}</componentSegments></wing>"
    )


def chain(prefix, n):
    return [
        seg(f"{prefix}G{i + 1}", f"{prefix}S{i + 1}_E", f"{prefix}S{i + 2}_E") for i in range(n - 1)
    ]


AIL = [(-1, -20.0), (0, 0.0), (1, 15.0)]
FLP = [(0, 0.0), (1, 30.0)]

profiles = (
    "<profiles><wingAirfoils>"
    + f'<wingAirfoil uID="A2412"><name>A2412</name><pointList>{plist(naca4(0.02, 0.4, 0.12))}</pointList></wingAirfoil>'
    + f'<wingAirfoil uID="A4415"><name>A4415</name><pointList>{plist(naca4(0.04, 0.4, 0.15))}</pointList></wingAirfoil>'
    + f'<wingAirfoil uID="A0010"><name>A0010</name><pointList>{plist(naca4(0.0, 0.4, 0.10))}</pointList></wingAirfoil>'
    + "</wingAirfoils></profiles>"
)


def doc(wings):
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n<cpacs xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
        "<header><name>verifier fixture r2</name><version>1.0</version><cpacsVersion>3.5</cpacsVersion>"
        '<versionInfos><versionInfo version="1.0"><creator>verifier</creator><timestamp>2026-12-10T00:00:00</timestamp>'
        "<description>verify/geometry-import-r2</description><cpacsVersion>3.5</cpacsVersion></versionInfo></versionInfos></header>"
        '<vehicles><aircraft><model uID="M1"><name>VerifierR2</name>'
        "<reference><area>20.0</area><length>1.8</length><point><x>3.0</x><y>0</y><z>0</z></point></reference>"
        f"<wings>{wings}</wings></model></aircraft>{profiles}</vehicles></cpacs>\n"
    )


# --------------------------------------------------------------------------- r2_a
wa = wing(
    "WA", "WingA", tr(t=(1.0, 0.0, 0.2)),
    [
        section("WAS1", "A2412", tr(r=(3.0, 0.0, 0)), tr(s=(2.2, 1, 2.2))),
        section("WAS2", "A4415", tr(r=(10.0, 1.0, 0)), tr(s=(1.6, 1, 1.6))),
        section("WAS3", "A2412", tr(r=(-8.0, -1.5, 0)), tr(s=(1.0, 1, 1.0), t=(0.1, 0, 0))),
        section("WAS4", "A0010", tr(r=(0, -3.0, 0)), tr(s=(0.5, 1, 0.5))),
    ],
    [pos("WAP1", 0.0, 0.0, 0.0, None, "WAS1"), pos("WAP2", 3.0, 5.0, 2.0, "WAS1", "WAS2"),
     pos("WAP3", 2.5, 30.0, 8.0, "WAS2", "WAS3"), pos("WAP4", 1.5, 45.0, 20.0, "WAS3", "WAS4")],
    chain("WA", 4),
    [comp_seg("WACS", "WAS1_E", "WAS4_E", [
        ted("flapA", "WACS", 0.0, 0.68, "WACS", 0.38, 0.74, FLP),
        ted("aileronA", "WACS", 0.55, 0.75, "WACS", 1.0, 0.80, AIL),
        ted("tabA", "WAG2", 0.3, 0.8, "WAG2", 0.9, 0.8, FLP),
    ])],
)  # fmt: skip

# --------------------------------------------------------------------------- r2_b
wb = wing(
    "WB", "WingB", tr(r=(2.0, 0.0, 15.0), t=(0.5, 0.3, 0.0), ref="absGlobal"),
    [
        section("WBS1", "A2412", tr(), tr(s=(2.0, 1, 2.0))),
        section("WBS2", "A2412", tr(r=(0, 1.0, 0)), tr(s=(1.7, 1, 1.7))),
        section("WBS3", "A4415", tr(r=(0, -0.5, 0)), tr(s=(1.2, 1, 1.2))),
        section("WBS4", "A2412", tr(r=(0, -2.0, 0)), tr(s=(0.9, 1, 0.9))),
        section("WBS5", "A0010", tr(r=(0, -4.0, 0)), tr(s=(0.4, 1, 0.4))),
    ],
    [pos("WBP1", 0.0, 0.0, 0.0, None, "WBS1"), pos("WBP2", 1.0, 0.0, 0.0, "WBS1", "WBS2"),
     pos("WBP3", 2.0, 15.0, 4.0, "WBS2", "WBS3"), pos("WBP4", 2.5, 35.0, 1.0, "WBS3", "WBS4"),
     pos("WBP5", 1.2, 50.0, 12.0, "WBS4", "WBS5")],
    chain("WB", 5),
    [comp_seg("WBCS1", "WBS2_E", "WBS4_E", [
        ted("flapB", "WBCS1", 0.1, 0.7, "WBCS1", 0.6, 0.7, FLP),
     ]),
     comp_seg("WBCS2", "WBS5_E", "WBS3_E", [
        ted("aileronB", "WBCS2", 0.15, 0.75, "WBCS2", 0.7, 0.72, AIL),
     ])],
)  # fmt: skip

# --------------------------------------------------------------------------- r2_c
wc = wing(
    "WC", "WingC", tr(t=(0.0, 0.0, 0.0)),
    [
        section("WCS1", "A2412", tr(r=(0, 4.0, 0)), tr(s=(3.0, 1, 3.0))),
        section("WCS2", "A4415", tr(r=(0, -3.0, 0)), tr(s=(0.6, 1, 0.6), t=(0.8, 0, 0))),
        section("WCS3", "A2412", tr(r=(0, 6.0, 0)), tr(s=(2.0, 1, 2.0), t=(-0.5, 0, 0))),
        section("WCS4", "A0010", tr(r=(0, -5.0, 0)), tr(s=(0.4, 1, 0.4), t=(0.3, 0, 0))),
    ],
    [pos("WCP1", 0.0, 0.0, 0.0, None, "WCS1"), pos("WCP2", 2.0, -20.0, 10.0, "WCS1", "WCS2"),
     pos("WCP3", 2.0, 40.0, -15.0, "WCS2", "WCS3"), pos("WCP4", 2.0, -10.0, 25.0, "WCS3", "WCS4")],
    chain("WC", 4),
    [comp_seg("WCCS", "WCS1_E", "WCS4_E", [
        ted("flapC", "WCCS", 0.0, 0.7, "WCCS", 0.33, 0.7, FLP),
        ted("midC", "WCCS", 0.34, 0.75, "WCCS", 0.66, 0.65, FLP),
        ted("aileronC", "WCCS", 0.67, 0.8, "WCCS", 1.0, 0.8, AIL),
    ])],
)  # fmt: skip

for name, w in (("r2_a.xml", wa), ("r2_b.xml", wb), ("r2_c.xml", wc)):
    open(name, "w").write(doc(w))
