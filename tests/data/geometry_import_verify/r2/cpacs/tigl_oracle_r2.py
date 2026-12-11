"""TiGL 3.5.0 (Apache-2.0) oracle for the round-2 CPACS fixtures — run in a separate env:

    <tigl-python> -I tigl_oracle_r2.py r2_a.xml r2_a.tigl.json

Per wing segment: chord points (wingGetChordPoint) at eta 0/1, xsi 0/1, and upper/lower
surface points at eta 0/1 for 41 xsi values. Per trailing-edge-device border: the border's
(eta, xsi) and referenceUID; for a component-segment reference, TiGL's segment/eta/xsi from
wingComponentSegmentPointGetSegmentEtaXsi at the border's xsiLE and, to see whether an
iso-CS-eta line is an iso-segment-eta line, at xsi 0, 0.25, 0.5, 0.75 and 1; for a segment
reference, the segment eta itself. The LE point of TiGL's segment at the segment eta.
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
res = {"tigl_version": t.version, "wings": {}, "teds": {}}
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
    suids = [s["uid"] for s in segs]
    for ci in range(1, t.wingGetComponentSegmentCount(wi) + 1):
        cs = t.wingGetComponentSegmentUID(wi, ci)
        base_cs = f"//componentSegment[@uID='{cs}']/controlSurfaces/trailingEdgeDevices"
        n = tixi.getNamedChildrenCount(base_cs, "trailingEdgeDevice")
        for k in range(1, n + 1):
            base = f"{base_cs}/trailingEdgeDevice[{k}]"
            tuid = tixi.getTextAttribute(base, "uID")
            borders = {}
            for b in ("innerBorder", "outerBorder"):
                eta = tixi.getDoubleElement(f"{base}/outerShape/{b}/etaLE/eta")
                xsi = tixi.getDoubleElement(f"{base}/outerShape/{b}/xsiLE/xsi")
                ref = tixi.getTextElement(f"{base}/outerShape/{b}/etaLE/referenceUID")
                d = {"eta": eta, "xsi": xsi, "ref": ref}
                if ref in suids:
                    sidx, seta, sxsi = suids.index(ref) + 1, eta, xsi
                    d["kind"] = "segment"
                else:
                    d["kind"] = "componentSegment"
                    _, suid, seta, sxsi = t.wingComponentSegmentPointGetSegmentEtaXsi(cs, eta, xsi)
                    sidx = suids.index(suid) + 1
                    d["xsi_scan"] = []
                    for xq in (0.0, 0.25, 0.5, 0.75, 1.0):
                        _, su, se, sx = t.wingComponentSegmentPointGetSegmentEtaXsi(cs, eta, xq)
                        d["xsi_scan"].append([xq, suids.index(su) + 1, se, sx])
                d.update(
                    segment=sidx,
                    seg_eta=seta,
                    seg_xsi=sxsi,
                    le=list(t.wingGetChordPoint(wi, sidx, seta, 0.0)),
                    hinge=list(t.wingGetChordPoint(wi, sidx, seta, sxsi)),
                )
                borders[b] = d
            res["teds"][tuid] = {"wing": uid, "cs": cs, **borders}
json.dump(res, open(out, "w"), indent=0)
print("ok", res["tigl_version"])
