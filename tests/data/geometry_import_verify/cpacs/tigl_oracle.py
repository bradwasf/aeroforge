"""TiGL 3.5.0 (Apache-2.0) oracle for verify.xml — run in a separate env with TiGL, e.g.

    <tigl-python> -I tigl_oracle.py verify.xml tigl_oracle.json

Writes, per wing segment, TiGL's chord-line points (wingGetChordPoint) at eta 0/1 and
xsi 0/1, the upper/lower surface at eta 0/1 for xsi in [0, 1] (41 values), and for each
trailing-edge device border (component-segment eta, xsi) the segment index/eta/xsi from
wingComponentSegmentPointGetSegmentEtaXsi with the chord point there (xsi = 0, the LE).
Fuselage: points around each segment end (fuselageGetPoint, 64 zeta values).
"""

import json
import sys

from tigl3 import tigl3wrapper
from tixi3 import tixi3wrapper

src, out = sys.argv[1], sys.argv[2]
tixi = tixi3wrapper.Tixi3()
tixi.open(src)
t = tigl3wrapper.Tigl3()
t.open(tixi, "")
res = {"tigl_version": t.version, "wings": {}, "teds": {}, "fuselages": {}}
for wi in range(1, t.getWingCount() + 1):
    uid = t.wingGetUID(wi)
    segs = []
    for si in range(1, t.wingGetSegmentCount(wi) + 1):
        d = {"uid": t.wingGetSegmentUID(wi, si)}
        for eta in (0.0, 1.0):
            d[f"le{int(eta)}"] = list(t.wingGetChordPoint(wi, si, eta, 0.0))
            d[f"te{int(eta)}"] = list(t.wingGetChordPoint(wi, si, eta, 1.0))
            xs = [k / 40 for k in range(41)]
            d[f"up{int(eta)}"] = [list(t.wingGetUpperPoint(wi, si, eta, x)) for x in xs]
            d[f"lo{int(eta)}"] = [list(t.wingGetLowerPoint(wi, si, eta, x)) for x in xs]
        segs.append(d)
    res["wings"][uid] = segs
    for ci in range(1, t.wingGetComponentSegmentCount(wi) + 1):
        cs = t.wingGetComponentSegmentUID(wi, ci)
        xp = f"//componentSegment[@uID='{cs}']/controlSurfaces/trailingEdgeDevices/trailingEdgeDevice"
        n = tixi.getNamedChildrenCount(xp.rsplit("/", 1)[0], "trailingEdgeDevice")
        for k in range(1, n + 1):
            base = f"{xp}[{k}]"
            tuid = tixi.getTextAttribute(base, "uID")
            borders = {}
            for b in ("innerBorder", "outerBorder"):
                eta = tixi.getDoubleElement(f"{base}/outerShape/{b}/etaLE/eta")
                xsi = tixi.getDoubleElement(f"{base}/outerShape/{b}/xsiLE/xsi")
                wuid, suid, seta, sxsi = t.wingComponentSegmentPointGetSegmentEtaXsi(cs, eta, xsi)
                sidx = [s["uid"] for s in segs].index(suid) + 1
                borders[b] = {
                    "cs_eta": eta,
                    "cs_xsi": xsi,
                    "segment": sidx,
                    "seg_eta": seta,
                    "seg_xsi": sxsi,
                    "le": list(t.wingGetChordPoint(wi, sidx, seta, 0.0)),
                    "hinge": list(t.wingGetChordPoint(wi, sidx, seta, sxsi)),
                    "cs_point": list(t.wingComponentSegmentGetPoint(cs, eta, xsi)),
                }
            res["teds"][tuid] = {"wing": uid, **borders}
for fi in range(1, t.getFuselageCount() + 1):
    uid = t.fuselageGetUID(fi)
    rings = []
    ns = t.fuselageGetSegmentCount(fi)
    for si in range(1, ns + 1):
        for eta in (0.0,) if si < ns else (0.0, 1.0):
            rings.append([list(t.fuselageGetPoint(fi, si, eta, z / 64)) for z in range(64)])
    res["fuselages"][uid] = rings
json.dump(res, open(out, "w"), indent=0)
print("ok", res["tigl_version"])
