"""Writes the round-3 verifier's CPACS 3 fixtures r3_gull.xml, r3_invgull.xml, r3_multi.xml and
r3_rev.xml and r3_rev_flap.xml into ../cpacs (stdlib only; run ``python -I cpacs_make_fixtures.py`` in this
directory). Helpers are copied from the round-2 maker (r2/cpacs/make_fixtures.py). Values are
arbitrary test values (R3-C1, R3-C3 in geometry-import-verification.md §R3.1):

* r3_gull: gull wing, dihedral +12° then −6°, a twist jump (+3° → −2°) and a section roll (6°)
  at the kink; component segment root → tip.
* r3_invgull: inverted gull (−8° → +14°), sweep 5° → 35° with taper; component segment
  tip → root over the whole wing.
* r3_multi: 5 elements, 3 kinks (sweep, dihedral, twist and chord changes, rolls); component
  segments 4 → 2 (tip → root, partial), 2 → 4, 3 → 5 (starting mid-wing) and 5 → 1.
* r3_rev: the r3_multi planform with its segments listed tip → root (fromElementUID = the
  outer element); component segments root → tip and tip → root (both with aileron-type
  steps). r3_rev_flap: the same with a flap (deflections 0 → 30°) on the first one.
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
        "<header><name>verifier fixture r3</name><version>1.0</version><cpacsVersion>3.5</cpacsVersion>"
        '<versionInfos><versionInfo version="1.0"><creator>verifier</creator><timestamp>2026-12-10T00:00:00</timestamp>'
        "<description>verify/geometry-import-r3</description><cpacsVersion>3.5</cpacsVersion></versionInfo></versionInfos></header>"
        '<vehicles><aircraft><model uID="M1"><name>VerifierR3</name>'
        "<reference><area>20.0</area><length>1.8</length><point><x>3.0</x><y>0</y><z>0</z></point></reference>"
        f"<wings>{wings}</wings></model></aircraft>{profiles}</vehicles></cpacs>\n"
    )


# --------------------------------------------------------------------------- r3_gull
g = wing(
    "WG", "WingG", tr(t=(0.5, 0.0, 0.1)),
    [
        section("WGS1", "A2412", tr(r=(0, 3.0, 0)), tr(s=(2.0, 1, 2.0))),
        section("WGS2", "A4415", tr(r=(6.0, -2.0, 0)), tr(s=(1.5, 1, 1.5))),
        section("WGS3", "A2412", tr(r=(0, -1.0, 0)), tr(s=(0.7, 1, 0.7))),
    ],
    [pos("WGP1", 0.0, 0.0, 0.0, None, "WGS1"), pos("WGP2", 2.5, 10.0, 12.0, "WGS1", "WGS2"),
     pos("WGP3", 3.0, 25.0, -6.0, "WGS2", "WGS3")],
    chain("WG", 3),
    [comp_seg("WGCS", "WGS1_E", "WGS3_E", [
        ted("flapG", "WGCS", 0.05, 0.7, "WGCS", 0.4, 0.72, FLP),
        ted("aileronG", "WGCS", 0.48, 0.75, "WGCS", 0.95, 0.78, AIL),
    ])],
)  # fmt: skip

# --------------------------------------------------------------------------- r3_invgull
ig = wing(
    "WI", "WingI", tr(t=(0.0, 0.0, 0.5)),
    [
        section("WIS1", "A2412", tr(), tr(s=(2.4, 1, 2.4))),
        section("WIS2", "A2412", tr(r=(-4.0, 1.0, 0)), tr(s=(1.8, 1, 1.8), t=(0.2, 0, 0))),
        section("WIS3", "A0010", tr(r=(0, -2.5, 0)), tr(s=(0.6, 1, 0.6))),
    ],
    [pos("WIP1", 0.0, 0.0, 0.0, None, "WIS1"), pos("WIP2", 2.0, 5.0, -8.0, "WIS1", "WIS2"),
     pos("WIP3", 3.5, 35.0, 14.0, "WIS2", "WIS3")],
    chain("WI", 3),
    [comp_seg("WICS", "WIS3_E", "WIS1_E", [
        ted("flapI", "WICS", 0.1, 0.7, "WICS", 0.45, 0.7, FLP),
        ted("aileronI", "WICS", 0.55, 0.78, "WICS", 0.9, 0.74, AIL),
    ])],
)  # fmt: skip


# --------------------------------------------------------------------------- r3_multi / r3_rev
def multi(uid, rev, flap=False):
    S = [f"{uid}S{i}" for i in range(1, 6)]
    secs = [
        section(S[0], "A2412", tr(r=(0, 2.0, 0)), tr(s=(2.6, 1, 2.6))),
        section(S[1], "A4415", tr(r=(4.0, 0.5, 0)), tr(s=(2.0, 1, 2.0), t=(0.1, 0, 0))),
        section(S[2], "A2412", tr(r=(-6.0, -1.5, 0)), tr(s=(1.4, 1, 1.4))),
        section(S[3], "A4415", tr(r=(5.0, 1.0, 0)), tr(s=(1.0, 1, 1.0), t=(-0.1, 0, 0))),
        section(S[4], "A0010", tr(r=(0, -3.0, 0)), tr(s=(0.45, 1, 0.45))),
    ]
    poss = [pos(f"{uid}P1", 0.0, 0.0, 0.0, None, S[0]),
            pos(f"{uid}P2", 1.8, 8.0, 3.0, S[0], S[1]),
            pos(f"{uid}P3", 2.2, 28.0, 15.0, S[1], S[2]),
            pos(f"{uid}P4", 1.9, 15.0, -4.0, S[2], S[3]),
            pos(f"{uid}P5", 1.3, 40.0, 22.0, S[3], S[4])]  # fmt: skip
    E = [s + "_E" for s in S]
    if rev:  # segments listed tip -> root: each segment runs from the outer to the inner element
        segs = [seg(f"{uid}G{i + 1}", E[4 - i], E[3 - i]) for i in range(4)]
        first = (
            ted(f"flap{uid}a", f"{uid}CSa", 0.1, 0.7, f"{uid}CSa", 0.42, 0.72, FLP)
            if flap
            else ted(f"ail{uid}a", f"{uid}CSa", 0.1, 0.7, f"{uid}CSa", 0.42, 0.72, AIL)
        )
        css = [
            comp_seg(f"{uid}CSa", E[0], E[4], [first]),
            comp_seg(
                f"{uid}CSb",
                E[4],
                E[0],
                [ted(f"ail{uid}b", f"{uid}CSb", 0.2, 0.78, f"{uid}CSb", 0.6, 0.75, AIL)],
            ),
        ]
    else:
        segs = chain(uid, 5)
        css = [
            comp_seg(
                f"{uid}CS42",
                E[3],
                E[1],
                [ted(f"t{uid}42", f"{uid}CS42", 0.15, 0.7, f"{uid}CS42", 0.8, 0.74, FLP)],
            ),
            comp_seg(
                f"{uid}CS24",
                E[1],
                E[3],
                [ted(f"t{uid}24", f"{uid}CS24", 0.25, 0.72, f"{uid}CS24", 0.9, 0.7, FLP)],
            ),
            comp_seg(
                f"{uid}CS35",
                E[2],
                E[4],
                [ted(f"t{uid}35", f"{uid}CS35", 0.05, 0.75, f"{uid}CS35", 0.7, 0.8, AIL)],
            ),
            comp_seg(
                f"{uid}CS51",
                E[4],
                E[0],
                [ted(f"t{uid}51", f"{uid}CS51", 0.3, 0.7, f"{uid}CS51", 0.65, 0.73, AIL)],
            ),
        ]
    return wing(uid, f"Wing{uid}", tr(t=(1.0, 0.0, 0.0)), secs, poss, segs, css)


for name, w in (
    ("r3_gull.xml", g),
    ("r3_invgull.xml", ig),
    ("r3_multi.xml", multi("WM", False)),
    ("r3_rev.xml", multi("WR", True)),
    ("r3_rev_flap.xml", multi("WF", True, flap=True)),
):
    open("../cpacs/" + name, "w").write(doc(w))
