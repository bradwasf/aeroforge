"""Verifier's independent digitisation of TP 1538 Figs. 9, 10 and 15 (report Part 1, V5 and V7).

Usage: python -I digitise_figs.py <tp1538.pdf> <out.json> [<annotated-png-dir>]

Renders PDF pp.108, 109, 114, 115 at 300 dpi (pypdfium2), finds each panel's axis lines and tick
marks, calibrates linearly from the ticks, and locates plotted symbols:
- squares (Fig. 15 SAS off): the best match of a square-outline template (corner-weighted, so
  an overlapping SAS-on circle is rejected) within +-14 px of the tick;
- circles (Figs. 9 and 10, delta_h = 0): the centroid of the ring's dark pixels inside a window
  at the tick's alpha, found by matching a ring template.
Reading uncertainty: 4 px (Part 1) converted to the panel's units with the panel's scale.
The PDF is untrusted input; only pixels are read.
"""

from __future__ import annotations

import json
import sys

import numpy as np
import pypdfium2 as pdfium
from PIL import Image, ImageDraw

DPI = 300
U_PX = 4.0


def render(pdf: pdfium.PdfDocument, page: int) -> np.ndarray:
    """300-dpi render, deskewed so that the longest straight line (an axis) is horizontal: the
    angle (step 0.02 deg, within +-1.5 deg) maximises the largest row sum of dark pixels."""
    img = pdf[page - 1].render(scale=DPI / 72, grayscale=True).to_pil()
    small = img.resize((img.width // 2, img.height // 2))
    best = max(
        np.arange(-1.5, 1.5001, 0.02),
        key=lambda a: (np.array(small.rotate(a, fillcolor=255)) < 128).sum(1).max(),
    )
    return np.array(img.rotate(float(best), fillcolor=255, resample=Image.BICUBIC)) < 128


def runs_1d(mask: np.ndarray) -> list[tuple[int, int]]:
    out, start = [], None
    for i, v in enumerate(mask):
        if v and start is None:
            start = i
        elif not v and start is not None:
            out.append((start, i - 1))
            start = None
    if start is not None:
        out.append((start, len(mask) - 1))
    return out


def max_run(row: np.ndarray) -> int:
    r = runs_1d(row)
    return max((b - a + 1 for a, b in r), default=0)


def clusters(idx: list[int], gap: int = 2) -> list[tuple[int, int]]:
    out: list[list[int]] = []
    for i in idx:
        if out and i - out[-1][1] <= gap:
            out[-1][1] = i
        else:
            out.append([i, i])
    return [(a, b) for a, b in out]


def axes(b: np.ndarray, box: tuple[int, int, int, int]) -> tuple[int, int]:
    """(x of the y-axis line, y of the x-axis line) inside box (x0, y0, x1, y1)."""
    x0, y0, x1, y1 = box
    sub = b[y0:y1, x0:x1]
    vr = [max_run(sub[:, j]) for j in range(sub.shape[1])]
    hr = [max_run(sub[i, :]) for i in range(sub.shape[0])]
    xa = x0 + int(np.argmax(vr))
    # the x axis is the lowest long horizontal line (Fig. 10 also has a Cm = 0 line)
    long_rows = [i for i, v in enumerate(hr) if v >= 0.9 * max(hr)]
    ya = y0 + max(long_rows)
    return xa, ya


def x_ticks(b: np.ndarray, xa: int, ya: int, x1: int, n: int | None = None) -> list[float]:
    """Centres of the vertical tick marks standing on the x-axis line, right of the y-axis.

    A tick is a narrow (<= 9 px) cluster of columns whose dark run starts at the axis line and
    is 9-70 px long. If ``n`` is given and more candidates exist (symbols touching the axis),
    the ``n`` candidates closest to an evenly spaced set are kept.
    """
    top = ya - 6
    while top > 0 and b[top, xa + 40 : x1].sum() > 0.5 * (x1 - xa - 40):
        top -= 1  # skip the thickness of the axis line
    cols = []
    for j in range(xa + 12, x1):
        k = top
        while k > 0 and b[k, j]:
            k -= 1
        if 9 <= top - k <= 70:
            cols.append(j)
    cand = [(a + c) / 2 for a, c in clusters(cols, 3) if c - a <= 9]
    if n is None or len(cand) <= n:
        return cand
    from itertools import combinations

    best = min(
        combinations(cand, n),
        key=lambda cs: float(np.sum((np.diff(cs) - np.mean(np.diff(cs))) ** 2)),
    )
    return list(best)


def y_ticks(b: np.ndarray, xa: int, ya: int, ytop: int, right: bool = True) -> list[float]:
    """Centres of the horizontal tick marks on the y-axis line, above the x-axis."""
    band = b[ytop : ya - 8, xa + 5 : xa + 30] if right else b[ytop : ya - 8, xa - 30 : xa - 5]
    rows = [ytop + i for i in range(band.shape[0]) if band[i].sum() >= 14]
    return [(a + c) / 2 for a, c in clusters(rows, 3)]


def squares(b: np.ndarray, xs: list[float], ya: int, ytop: int, half: int = 14,
            side: int = 38) -> list[dict]:  # fmt: skip
    """Best square-outline template match within +-half px of each tick x (symbols are drawn
    centred on their ticks).

    The template is a square outline (side ``side`` px, 4 px thick) with extra weight on its
    corners and a negative interior, so a SAS-on circle overlapping the square (empty corners)
    scores lower than the square itself. The window spans ytop .. ya + side/2 (a square may
    straddle the axis line).
    """
    h = side // 2 + 4
    yy, xx = np.mgrid[-h : h + 1, -h : h + 1]
    cheb = np.maximum(abs(yy), abs(xx))
    outline = ((cheb >= side / 2 - 3) & (cheb <= side / 2 + 1)).astype(float)
    corner = outline * ((abs(yy) >= side / 2 - 8) & (abs(xx) >= side / 2 - 8))
    inner = (cheb <= side / 2 - 7).astype(float)
    tmpl = outline / outline.sum() + corner / corner.sum() - 0.6 * inner / inner.sum()
    out = []
    for xc in xs:
        xc = round(xc)
        best = (-1e9, 0, 0)
        for y in range(ytop + h, ya + side // 2 + 1):
            win = b[y - h : y + h + 1]
            for x in range(xc - half, xc + half + 1):
                sc = float((win[:, x - h : x + h + 1] * tmpl).sum())
                if sc > best[0]:
                    best = (sc, x, y)
        out.append({"x": float(best[1]), "y": float(best[2]), "how": "square template",
                    "score": best[0], "size_px": side})  # fmt: skip
    return out


def circles(b: np.ndarray, xs: list[float], ylo: int, yhi: int, r: float = 21.0,
            half: int = 40) -> list[dict]:  # fmt: skip
    """Best ring-template match in a column window at each x (circle of radius r px)."""
    yy, xx = np.mgrid[-24:25, -24:25]
    d = np.hypot(yy, xx)
    ring = ((d >= r - 3) & (d <= r + 1)).astype(float)
    inner = (d <= r - 6).astype(float)
    tmpl = ring / ring.sum() - 0.6 * inner / inner.sum()
    out = []
    for xc in xs:
        xc = round(xc)
        best = (-1e9, 0, 0)
        for y in range(ylo + 24, yhi - 24):
            for x in range(xc - half + 24, xc + half - 24 + 1, 1):
                s = float((b[y - 24 : y + 25, x - 24 : x + 25] * tmpl).sum())
                if s > best[0]:
                    best = (s, x, y)
        out.append({"x": float(best[1]), "y": float(best[2]), "score": best[0]})
    return out


def circle_on_axes(b: np.ndarray, xa: int, ya: int) -> dict:
    """Centre of a circle drawn on the axis intersection, from its outer extents away from the
    axis lines: diameter = widest dark span in rows ya+6..ya+25 (the centre row lies there),
    bottom = lowest dark pixel in columns 12..25 px either side of the y axis; centre y =
    bottom - diameter/2, centre x = middle of the widest span."""
    best = (0, 0, 0)
    for y in range(ya + 6, ya + 26):
        left = [j for j in range(xa - 40, xa - 5) if b[y, j]]
        right = [j for j in range(xa + 6, xa + 41) if b[y, j]]
        if left and right and right[-1] - left[0] > best[0]:
            best = (right[-1] - left[0], left[0], right[-1])
    cols = [*range(xa - 25, xa - 11), *range(xa + 12, xa + 26)]  # y axis is ~9 px wide
    bottom = max(y for y in range(ya, ya + 46) for j in cols if b[y, j])
    d = best[0] + 1
    return {"x": (best[1] + best[2]) / 2, "y": bottom - (d - 1) / 2, "diameter_px": d}


def line_fit(b: np.ndarray, x0: int, x1: int, y_guess: float) -> tuple[float, float]:
    """Least-squares row y = a + k x of a long horizontal line near ``y_guess``: in each 60-px
    column chunk, the mean of the rows that are dark across the whole chunk."""
    pts = []
    for x in range(x0, x1 - 60, 60):
        rows = [y for y in range(int(y_guess) - 25, int(y_guess) + 25) if b[y, x : x + 60].all()]
        if rows:
            pts.append((x + 30, float(np.mean(rows))))
    xs, ys = np.array(pts).T
    k, a = np.polyfit(xs, ys, 1)
    return float(a), float(k)


def local(points: list[dict], fit: tuple[float, float], v_line: float, upp: float) -> None:
    """Post hoc (Part 2): value measured from the fitted reference line at the symbol's own x,
    which removes the residual tilt left by the whole-page deskew."""
    for q in points:
        x, y = q["px"]
        q["value_local_axis"] = v_line + upp * (fit[0] + fit[1] * x - y)


def calib(ticks: list[float], values: list[float]) -> tuple[float, float]:
    """Least-squares value = a + k * pixel."""
    k, a = np.polyfit(ticks, values, 1)
    return float(a), float(k)


def y_calib(ya: int, yt: list[float], v0: float, step: float) -> tuple[float, float]:
    """Calibrate value = a + k * y from the axis line (value v0) and the ticks, numbering each
    tick by its distance from the axis in units of the median tick spacing (robust to a tick
    hidden under a symbol)."""
    ys = sorted(yt, reverse=True)
    sp = float(np.median(np.diff([ya, *ys]) * -1))
    ks = [round((ya - y) / sp) for y in ys]
    return calib([ya, *ys], [v0] + [v0 + step * k for k in ks])


def main() -> None:
    pdf = pdfium.PdfDocument(sys.argv[1])
    ann_dir = sys.argv[3] if len(sys.argv) > 3 else None
    res: dict = {"source": "NASA TP 1538, NTRS 19800005879", "dpi": DPI, "u_px": U_PX, "panels": {}}
    alphas15 = [5.0, 10.0, 15.0, 20.0, 25.0, 30.0]

    # (page, name, box, y tick values bottom->top excluding 0 at the axis line)
    spec15 = [
        (114, "dutch_roll.inv_t_half", (700, 150, 2000, 1450), [0.5, 1.0, 1.5]),
        (114, "dutch_roll.period", (700, 1550, 2000, 2480), [1.0, 2.0, 3.0, 4.0, 5.0]),
        (115, "roll.inv_t_half", (600, 350, 1900, 1400), [1.0, 2.0, 3.0, 4.0, 5.0, 6.0]),
        (115, "spiral.inv_t_half", (600, 1750, 1900, 2480), [0.1, 0.2, 0.3, 0.4]),
    ]
    pages = {p: render(pdf, p) for p in (108, 109, 114, 115)}
    # post hoc (Part 2, FV-3): the scan's own rotation, measured on the raw (not deskewed) render
    raw = {p: np.array(pdf[p - 1].render(scale=DPI / 72, grayscale=True).to_pil()) < 128
           for p in (114, 115)}  # fmt: skip
    for page, name, box, yvals in spec15:
        b = pages[page]
        xa, ya = axes(b, box)
        xt = x_ticks(b, xa, ya, box[2], 6)
        yt = y_ticks(b, xa, ya, box[1])
        if len(xt) != 6:
            raise SystemExit(f"{name}: {len(xt)} x ticks {xt}")
        ax, kx = calib(xt, alphas15)
        ay, ky = y_calib(ya, yt, 0.0, yvals[0])
        sq = squares(b, xt, ya, box[1])
        pts = []
        for s, a_nom in zip(sq, alphas15, strict=True):
            pts.append({"alpha_nominal": a_nom, "alpha_read": ax + kx * s["x"], "value": ay + ky * s["y"],
                        "px": [s["x"], s["y"]], "how": s["how"]})  # fmt: skip
        res["panels"][name] = {"pdf_page": page, "x_axis_px": ya, "y_axis_px": xa,
                               "x_ticks_px": xt, "y_ticks_px": yt, "units_per_px": abs(ky),
                               "u_read": U_PX * abs(ky), "points": pts}  # fmt: skip
        fit = line_fit(b, xa + 30, box[2], ya)
        local(pts, fit, 0.0, abs(ky))
        res["panels"][name]["axis_line_fit_px"] = fit
        rxa, rya = axes(raw[page], box)
        res["panels"][name]["raw_render_axis_tilt_px_per_1000"] = (
            1000.0 * line_fit(raw[page], rxa + 30, box[2], rya)[1]
        )

    # Fig. 10 (PDF p.109): delta_h = 0 circles, alpha 0..45; x ticks every 10 deg, y ticks 0.2
    b = pages[109]
    box = (450, 750, 2200, 2450)
    xa, ya = axes(b, box)  # ya = the alpha axis at Cm = -0.6
    xt = x_ticks(b, xa, ya, box[2], 9)
    yt = sorted(y_ticks(b, xa, ya, box[1]), reverse=True)
    ax, kx = calib([xa, *xt[:9]], [0.0] + [10.0 * (i + 1) for i in range(len(xt[:9]))])
    # y scale from the two long horizontal lines: the alpha axis (Cm = -0.6) and the Cm = 0
    # line (thin and broken in the scan, so >= 30 % of the axis run; the y ticks are partly
    # hidden by plotted symbols)
    hr = [max_run(b[i, box[0] : box[2]]) for i in range(box[1], ya - 20)]
    zero_rows = [box[1] + i for i, v in enumerate(hr) if v >= 0.3 * max_run(b[ya, box[0] : box[2]])]
    y_zero = float(np.mean(clusters(zero_rows, 2)[-1]))
    ay, ky = calib([ya, y_zero], [-0.6, 0.0])
    yt = [ya, y_zero]
    a10 = [0.0, 5.0, 10.0, 15.0, 20.0, 25.0, 30.0, 35.0, 40.0, 45.0]
    xs = [(a - ax) / kx for a in a10]
    yc0 = (0.0 - ay) / ky
    circ = circles(b, xs, int(yc0 - 0.12 / abs(ky)), int(yc0 + 0.12 / abs(ky)))
    res["panels"]["fig10.cm_dh0"] = {
        "pdf_page": 109, "x_axis_px": ya, "y_axis_px": xa, "x_ticks_px": xt, "y_ticks_px": yt,
        "units_per_px": abs(ky), "u_read": U_PX * abs(ky),
        "points": [{"alpha_nominal": a, "alpha_read": ax + kx * c["x"], "value": ay + ky * c["y"],
                    "px": [c["x"], c["y"]]} for a, c in zip(a10, circ, strict=True)]}  # fmt: skip
    fit = line_fit(b, xa + 30, box[2], y_zero)  # the Cm = 0 line
    local(res["panels"]["fig10.cm_dh0"]["points"], fit, 0.0, abs(ky))
    res["panels"]["fig10.cm_dh0"]["zero_line_fit_px"] = fit

    # Fig. 9 (PDF p.108): CL circles, alpha 0..40; x ticks every 5 deg, y ticks 0.4
    b = pages[108]
    box = (600, 600, 2200, 2350)
    xa, ya = axes(b, box)
    xt = x_ticks(b, xa, ya, box[2], 8)
    yt = sorted(y_ticks(b, xa, ya, box[1]), reverse=True)
    ax, kx = calib([xa, *xt[:8]], [0.0] + [5.0 * (i + 1) for i in range(len(xt[:8]))])
    ay, ky = y_calib(ya, yt, 0.0, 0.4)
    # alpha = 0 is not read: that circle is drawn on the axis intersection and the axis lines
    # dominate the ring template (recorded in the output and in the report)
    a9 = [5.0, 10.0, 15.0, 20.0, 25.0, 30.0, 35.0, 40.0]
    xs = [(a - ax) / kx for a in a9]
    pts = []
    for a, x in zip(a9, xs, strict=True):
        # search a band around the whole curve height
        c = circles(b, [x], box[1], ya + 30)[0]
        pts.append({"alpha_nominal": a, "alpha_read": ax + kx * c["x"], "value": ay + ky * c["y"],
                    "px": [c["x"], c["y"]]})  # fmt: skip
    res["panels"]["fig9.cl"] = {"pdf_page": 108, "x_axis_px": ya, "y_axis_px": xa, "x_ticks_px": xt,
                                "y_ticks_px": yt, "units_per_px": abs(ky), "u_read": U_PX * abs(ky),
                                "points": pts,
                                "not_read": {"alpha": 0.0, "reason": "circle on the axis intersection"}}  # fmt: skip
    # the alpha = 0 circle, read from its outer extents (circle_on_axes); kept apart from the
    # template-read points and used only for the figure-implied static margin (Part 2, V7)
    c0 = circle_on_axes(b, xa, ya)
    res["panels"]["fig9.cl"]["alpha0_by_extents"] = {
        "alpha_nominal": 0.0, "alpha_read": ax + kx * c0["x"], "value": ay + ky * c0["y"],
        "px": [c0["x"], c0["y"]], "diameter_px": c0["diameter_px"]}  # fmt: skip
    fit = line_fit(b, xa + 30, box[2], ya)
    local([*pts, res["panels"]["fig9.cl"]["alpha0_by_extents"]], fit, 0.0, abs(ky))
    res["panels"]["fig9.cl"]["axis_line_fit_px"] = fit

    with open(sys.argv[2], "w") as f:
        json.dump(res, f, indent=1)
        f.write("\n")
    if ann_dir:
        for page in (108, 109, 114, 115):
            img = Image.fromarray((~pages[page] * 255).astype(np.uint8)).convert("RGB")
            d = ImageDraw.Draw(img)
            for p in res["panels"].values():
                if p["pdf_page"] != page:
                    continue
                for q in p["points"]:
                    x, y = q["px"]
                    d.line((x - 30, y, x + 30, y), fill=(255, 0, 0), width=2)
                    d.line((x, y - 30, x, y + 30), fill=(255, 0, 0), width=2)
                for t in p["x_ticks_px"]:
                    d.line(
                        (t, p["x_axis_px"] - 60, t, p["x_axis_px"] + 10), fill=(0, 160, 0), width=2
                    )
                for t in p["y_ticks_px"]:
                    d.line(
                        (p["y_axis_px"] - 10, t, p["y_axis_px"] + 60, t), fill=(0, 160, 0), width=2
                    )
            img.save(f"{ann_dir}/ann{page}.png")


if __name__ == "__main__":
    main()
