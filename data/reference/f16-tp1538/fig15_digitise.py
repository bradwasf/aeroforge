"""Digitise the SAS-off points of NASA TP 1538 Fig. 15 (lateral-directional modes vs alpha).

Fig. 15 (PDF pp.114-115, printed pp.108-109) is captioned "Variation of airplane dynamic
lateral-directional stability with angle of attack for airplane with and without SAS.
h = 9144 m (30 000 ft); velocity for 1g; level flight." Its panels are:

* (a) Dutch roll: 1/t_1/2 (s^-1) and period P (s);
* (b) roll mode: 1/t_1/2;
* (c) spiral mode: 1/t_1/2.

The SAS-off points are hollow squares at alpha = 5, 10, ..., 30 deg.

Procedure. Everything below is automatic except the inputs listed in PANELS:

1. Verify the PDF's SHA-256 and render the page at 300 dpi with pypdfium2. The scan is native
   1-bit at 300 dpi, so this adds no information and loses none. Pixels darker than 50 % are
   treated as ink.
2. Deskew (added 2026-12-12). The scanned page is slightly rotated and sheared: in the raw
   render the x axes rise 5-12 px per 1000 px and the y axes lean right by 9-15 px per 1000 px
   going down (rotation plus a small shear). Each axis line is traced from the middle of its
   longest ink run outward, one column (x axis) or row (y axis) at a time; at each step the ink
   run nearest the prediction is kept if it has the axis's own thickness (tick marks, curves and
   markers touching the axis make it longer and are skipped). Every column (row) is then sampled
   again within 8 px of the traced line, so the fit spans the whole axis. A straight line is
   fitted to the run centres by least squares, rejecting samples more than 3 px off and
   refitting until none is (done twice). The lines are not perfectly straight: they bow by up
   to about 2 px either side of the fit, and the largest residual is recorded. The two lines
   define an affine frame (u along the x axis, w along the y axis, origin at their
   intersection, one unit per column along the x axis and per row along the y axis), and the
   panel is resampled into it (nearest pixel). Lines
   of constant value, which are parallel to the x axis on the drawing, are then image rows, and
   lines of constant alpha are image columns. Steps 3-6 run on the deskewed panel.
3. Find the axes. The y axis is the column with the longest run of ink inside the panel box,
   and the x axis is the row with the longest run.
4. Find the tick marks. Tick candidates are columns (x) or rows (y) inked over at least 80 % of
   the band 6-17 px inside the axis; TP 1538 ticks point into the plot. Adjacent hits are
   merged, and each candidate is the centre of its run. Candidates are matched in order to the
   tick values. The largest matching, of at least 3 ticks, whose least-squares line leaves
   every matched tick within 6 px is used; ties go to the smallest residual. A curve or marker
   touching the band adds candidates that do not fit the even spacing. A tick hidden under a
   marker (Fig. 15c, alpha = 5-15 deg) is left out, and the line still gives its column.
5. Calibrate. x tick values are 5, 10, ..., 30 deg (left to right); y tick values are the
   panel's printed tick values (bottom to top). Each axis is the least-squares line of step 4;
   the ticks used and the maximum residual are recorded.
6. Locate the markers. Each alpha column (±30 px about the calibrated column) is searched within the panel's y
   search range for the best hollow square of side 28-46 px. The score is the ink fraction on a
   4 px outline minus the ink fraction inside it (1 for a perfect hollow square, lower for a
   circle). The marker value is the square's centre mapped through the calibration.

7. SAS-on check (added 2026-12-14, issue #95; used by no comparison). In the roll and spiral
   panels only, the SAS-on points (hollow circles) at alpha = 25 and 30 deg are located in the
   same deskewed frame and calibration: each alpha column (±30 px) is searched within the
   panel's y search range for the best hollow circle of radius 17-23 px. The score is the mean
   ink on a 3 px ring minus the mean ink inside radius R - 5 px (FFT correlation). They are
   recorded as ``sas_on_check`` to show where roll and spiral meet in the published figure,
   not to compare a model with: no SAS is modelled.

The x calibration only centres the marker search. Each value comes from the y calibration
and the marker's centre row; ``alpha_read_deg`` records where the marker sits on the x line.

The first version of this script (before 2026-12-12) skipped step 2 and read rows of the raw
render as lines of constant value. Because the y calibration is made at the y axis, values far
to its right read high (by up to 0.076 1/s for the roll mode at alpha = 30 deg). Steps 3-6
are also run on the raw panel, unchanged, and their result is kept as ``value_uncorrected``
(superseded; it reproduces the first version's values exactly) so the change can be audited.
Each panel also records ``marker_check``: the marker centres found on the raw render, mapped
into the affine frame, against the deskewed reading (a check of the nearest-pixel resampling).

Reading uncertainty (``reading_uncertainty`` per panel): the y-calibration residual plus one
pixel of marker-centre error, in value units (unchanged from the first version, so the
pre-registered rule is applied as registered). The deskew's own uncertainty is recorded
separately per panel (``axis_tilt.value_uncertainty_at_far_marker``: the standard error of the
fitted x-axis slope times the distance of the farthest marker from the y axis, in value units)
and is not added. The figure's own plotting accuracy is not stated. An overlay image of every
detection is written, so each one can be checked by eye.

Run (needs pypdfium2, pillow and numpy; not project dependencies):

    uv run --no-project --with pypdfium2 --with pillow --with numpy python -I \\
        data/reference/f16-tp1538/fig15_digitise.py --pdf <TP 1538 PDF> \\
        --out data/reference/f16-tp1538/fig15-sas-off.digitised.json [--overlays <dir>]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

import numpy as np

PDF_SHA256 = "aae0ece64474291368c0b4c816d3ab327c6100329e6eb030c2f4545d0913feb3"
DPI = 300
ALPHAS = [5.0, 10.0, 15.0, 20.0, 25.0, 30.0]
TICK_FIT_PX = 6.0  # hand-drawn ticks are irregular by up to ~5 px
AXIS_FIT_PX = 3.0  # axis-line samples further than this from the fitted line are outliers
# Panel box (x0, y0, x1, y1) at 300 dpi: wide enough to include the axes and ticks.
# y_ticks: printed tick values from bottom to top (labelled and unlabelled ticks alike).
# y_search: marker search range in data units. It excludes the legend, which sits inside the
#           box of panels (a) and (b).
PANELS = {
    "dutch_roll.inv_t_half": {"pdf_page": 114, "printed_page": 108, "panel": "(a) upper",
                              "box": (840, 220, 1830, 1440), "y_ticks": [0.5, 1.0, 1.5],
                              "y_search": [0.0, 1.0], "unit": "1/s"},
    "dutch_roll.period": {"pdf_page": 114, "printed_page": 108, "panel": "(a) lower",
                          "box": (840, 1620, 1830, 2480), "y_ticks": [1.0, 2.0, 3.0, 4.0, 5.0],
                          "y_search": [0.0, 5.5], "unit": "s"},
    "roll.inv_t_half": {"pdf_page": 115, "printed_page": 109, "panel": "(b)",
                        "box": (720, 420, 1830, 1400), "y_ticks": [1.0, 2.0, 3.0, 4.0, 5.0, 6.0],
                        "y_search": [0.0, 3.5], "unit": "1/s"},
    "spiral.inv_t_half": {"pdf_page": 115, "printed_page": 109, "panel": "(c)",
                          "box": (720, 1800, 1830, 2470), "y_ticks": [0.1, 0.2, 0.3, 0.4],
                          "y_search": [-0.05, 0.45], "unit": "1/s"},
}  # fmt: skip


def render(pdf: Path, page: int) -> np.ndarray:
    import pypdfium2 as pdfium

    doc = pdfium.PdfDocument(str(pdf))
    img = doc[page - 1].render(scale=DPI / 72).to_pil().convert("L")
    return np.asarray(img) < 128


def longest_run(v: np.ndarray) -> int:
    best = cur = 0
    for x in v:
        cur = cur + 1 if x else 0
        best = max(best, cur)
    return best


def centres(mask: np.ndarray, min_len: int = 2) -> list[float]:
    """Centres of runs of True in a 1-D mask (runs shorter than ``min_len`` dropped)."""
    out, start = [], None
    for i, m in enumerate([*list(mask), False]):
        if m and start is None:
            start = i
        elif not m and start is not None:
            if i - start >= min_len:
                out.append((start + i - 1) / 2.0)
            start = None
    return out


def fit_ticks(cands: list[float], values: list[float], key: str,
              axis: str) -> tuple[list[float], list[float], tuple[float, float], float]:  # fmt: skip
    """Match tick candidates to tick values (both in order) and fit a line.

    The largest matching, of at least 3 pairs, whose fit leaves every used tick within
    ``TICK_FIT_PX`` pixels is taken; ties go to the smallest residual. A tick hidden under a
    data marker is thereby left out instead of forcing a wrong match. Returns the used
    candidates, their values, the line (value = a·px + b) and the maximum residual (value units).
    """
    from itertools import combinations

    for k in range(min(len(cands), len(values)), 2, -1):
        best: tuple[float, list[float], list[float], tuple[float, float]] | None = None
        for sub in combinations(cands, k):
            for vals in combinations(values, k):
                a, b = np.polyfit(sub, vals, 1)
                r = float(np.max(np.abs(np.polyval([a, b], sub) - np.asarray(vals))))
                if r / abs(a) <= TICK_FIT_PX and (best is None or r < best[0]):
                    best = (r, list(sub), list(vals), (float(a), float(b)))
        if best is not None:
            return best[1], best[2], best[3], best[0]
    raise RuntimeError(f"{key}: no {axis} tick matching of >= 3 ticks within {TICK_FIT_PX} px "
                       f"(candidates {cands})")  # fmt: skip


def square_scores(ink: np.ndarray, side: int, t: int = 4) -> np.ndarray:
    """Score of a hollow square of ``side`` px centred at every pixel (integral images)."""
    ii = np.pad(ink.astype(np.int64).cumsum(0).cumsum(1), ((1, 0), (1, 0)))
    h, w = ink.shape

    def box(half: int) -> tuple[np.ndarray, int]:
        ys, xs = np.mgrid[0:h, 0:w]
        y0 = np.clip(ys - half, 0, h)
        y1 = np.clip(ys + half + 1, 0, h)
        x0 = np.clip(xs - half, 0, w)
        x1 = np.clip(xs + half + 1, 0, w)
        return ii[y1, x1] - ii[y0, x1] - ii[y1, x0] + ii[y0, x0], (2 * half + 1) ** 2

    r = side // 2
    outer, na = box(r)
    inner, nb = box(r - t)
    core, nc = box(r - t - 2)
    return (outer - inner) / (na - nb) - core / nc


def circle_scores(ink: np.ndarray, radius: int) -> np.ndarray:
    """Score of a hollow circle of ``radius`` px centred at every pixel: mean ink on the ring
    |r - radius| <= 1.5 px minus mean ink inside r <= radius - 5 px (FFT correlation)."""
    n = radius + 6
    yy, xx = np.mgrid[-n : n + 1, -n : n + 1]
    rr = np.hypot(yy, xx)
    kern = ((np.abs(rr - radius) <= 1.5) / np.count_nonzero(np.abs(rr - radius) <= 1.5)
            - (rr <= radius - 5) / np.count_nonzero(rr <= radius - 5))  # fmt: skip
    h, w = ink.shape
    shape = (h + 2 * n, w + 2 * n)
    full = np.fft.irfft2(np.fft.rfft2(ink.astype(float), shape) * np.fft.rfft2(kern, shape), shape)
    return full[n : n + h, n : n + w]  # the kernel is symmetric, so convolution = correlation


SAS_ON_ALPHAS = (25.0, 30.0)


def read_sas_on(ink: np.ndarray, rd: dict, p: dict) -> list[dict]:
    """Step 7: the SAS-on circles at ``SAS_ON_ALPHAS`` in a deskewed panel already read by
    :func:`read_panel` (``rd``). Coordinates are panel-relative."""
    ay, by, ax, bx = rd["ay"], rd["by"], rd["ax"], rd["bx"]
    lo, hi = p["y_search"]
    r_lo, r_hi = sorted(((hi - by) / ay, (lo - by) / ay))
    best = {a: (-9.0, 0, 0, 0) for a in SAS_ON_ALPHAS}
    for radius in range(17, 24):
        sc = circle_scores(ink, radius)
        for a in SAS_ON_ALPHAS:
            tx = (a - bx) / ax
            c0, c1 = int(tx) - 30, int(tx) + 31
            rr0, rr1 = max(int(r_lo), 0), min(int(r_hi) + 1, ink.shape[0])
            win = sc[rr0:rr1, c0:c1]
            k = int(np.argmax(win))
            i, j = divmod(k, win.shape[1])
            if win[i, j] > best[a][0]:
                best[a] = (float(win[i, j]), radius, rr0 + i, c0 + j)
    return [{"alpha_deg": a, "value": round(float(np.polyval([ay, by], i)), 4),
             "alpha_read_deg": round(float(np.polyval([ax, bx], j)), 3),
             "pixel_deskewed": [j, i], "circle_radius_px": radius, "score": round(score, 3)}
            for a, (score, radius, i, j) in best.items()]  # fmt: skip


def runs_in(col: np.ndarray, offset: int) -> list[tuple[int, int]]:
    """Inclusive (first, last) indices, plus ``offset``, of the runs of True in ``col``."""
    runs, start = [], None
    for i, m in enumerate([*list(col), False]):
        if m and start is None:
            start = i
        elif not m and start is not None:
            runs.append((offset + start, offset + i - 1))
            start = None
    return runs


def trace_axis(ink: np.ndarray) -> dict:
    """Trace the axis that runs along the columns of ``ink`` (the x axis; pass ``ink.T`` for the
    y axis) and fit a straight line to it: centre row = c0 + slope * column.

    Starts at the middle of the longest run of ink in any row and walks outward one column at a
    time. At each column the ink run nearest the predicted centre (within 10 px) is a sample if
    its length is axis-like (at most 10 px); longer runs (ticks, curves, markers touching the
    axis) are skipped and leave the prediction unchanged. The walk stops after 25 columns with
    no run near the prediction. Samples whose length differs from the median by more than 1 px
    are dropped, then the line is fitted by least squares, dropping samples more than 3 px off
    (``AXIS_FIT_PX``) and refitting until none is. Then every column is sampled again within
    8 px of that line and the fit repeated (twice), so the line spans the whole axis even where
    the walk stopped early (markers sitting on the axis).
    """
    h, w = ink.shape
    runs_per_row = [longest_run(ink[i, :]) for i in range(h)]
    r_seed = int(np.argmax(runs_per_row))
    # middle of the longest run in the seed row
    best = cur = 0
    end_best = 0
    for j, x in enumerate(ink[r_seed, :]):
        cur = cur + 1 if x else 0
        if cur > best:
            best, end_best = cur, j
    c_seed = end_best - best // 2
    samples: dict[int, tuple[float, int]] = {}
    for step in (1, -1):
        pred, miss, c = float(r_seed), 0, c_seed
        while 0 <= c < w and miss <= 25:
            k = int(np.rint(pred))
            lo, hi = max(k - 10, 0), min(k + 11, h)
            col = ink[lo:hi, c]
            runs = runs_in(col, lo)
            near = [(a, b) for a, b in runs if a - 3 <= pred <= b + 3]
            if not near:
                miss += 1
            else:
                miss = 0
                a, b = min(near, key=lambda ab: abs((ab[0] + ab[1]) / 2 - pred))
                if b - a + 1 <= 10 and a > lo and b < hi - 1:
                    samples[c] = ((a + b) / 2.0, b - a + 1)
                    pred = (a + b) / 2.0
            c += step
    # Second pass over every column: the run nearest the traced line (within 8 px), so the fit
    # spans the whole axis even where the walk stopped early (markers sitting on the axis).
    cols0 = np.array(sorted(samples), dtype=float)
    k1, k0 = np.polyfit(cols0, [samples[int(c)][0] for c in cols0], 1)
    for _ in range(2):
        samples = {}
        for c in range(w):
            pred = k0 + k1 * c
            k = int(np.rint(pred))
            lo, hi = max(k - 8, 0), min(k + 9, h)
            col = ink[lo:hi, c]
            runs = runs_in(col, lo)
            if runs:
                a, b = min(runs, key=lambda ab: abs((ab[0] + ab[1]) / 2 - pred))
                if b - a + 1 <= 10 and a > lo and b < hi - 1:
                    samples[c] = ((a + b) / 2.0, b - a + 1)
        cols = np.array(sorted(samples), dtype=float)
        cen = np.array([samples[int(c)][0] for c in cols])
        thick = np.array([samples[int(c)][1] for c in cols])
        t_med = float(np.median(thick))
        keep = np.abs(thick - t_med) <= 1.0
        while True:
            k1, k0 = np.polyfit(cols[keep], cen[keep], 1)
            res = cen - (k0 + k1 * cols)
            new_keep = keep & (np.abs(res) <= AXIS_FIT_PX)
            if new_keep.sum() == keep.sum():
                break
            keep = new_keep
    n = int(keep.sum())
    x = cols[keep]
    sigma = float(np.sqrt(np.sum(res[keep] ** 2) / (n - 2)))
    se_slope = sigma / float(np.sqrt(np.sum((x - x.mean()) ** 2)))
    return {"c0": float(k0), "slope": float(k1), "thickness_px": t_med,
            "samples": n, "span_px": [float(x.min()), float(x.max())],
            "rms_residual_px": sigma, "max_residual_px": float(np.max(np.abs(res[keep]))),
            "slope_se": se_slope}  # fmt: skip


def deskew(ink: np.ndarray) -> tuple[np.ndarray, dict]:
    """Resample ``ink`` into the affine frame of its fitted axes (see the module docstring).

    The x axis is row = rx0 + sx * col and the y axis is col = cy0 + sy * row. With the origin
    O = (iO, jO) at their intersection, output pixel (i, j) is input pixel
    (iO + (i - iO) + sx * (j - jO), jO + (j - jO) + sy * (i - iO)) (nearest pixel), so the x
    axis becomes row iO and the y axis column jO.
    """
    xl = trace_axis(ink)
    yl = trace_axis(ink.T)
    sx, rx0 = xl["slope"], xl["c0"]
    sy, cy0 = yl["slope"], yl["c0"]
    i_o = (rx0 + sx * cy0) / (1.0 - sx * sy)
    j_o = cy0 + sy * i_o
    h, w = ink.shape
    ii, jj = np.mgrid[0:h, 0:w].astype(float)
    src_i = np.rint(i_o + (ii - i_o) + sx * (jj - j_o)).astype(int)
    src_j = np.rint(j_o + (jj - j_o) + sy * (ii - i_o)).astype(int)
    ok = (src_i >= 0) & (src_i < h) & (src_j >= 0) & (src_j < w)
    out = np.zeros_like(ink)
    out[ok] = ink[src_i[ok], src_j[ok]]
    frame = {"origin_px": [j_o, i_o], "x_axis": xl, "y_axis": yl,
             "x_axis_tilt_px_per_1000": 1000.0 * sx, "y_axis_tilt_px_per_1000": 1000.0 * sy}  # fmt: skip
    return out, frame


def to_raw(frame: dict, i: float, j: float) -> tuple[float, float]:
    """Deskewed panel coordinates (row i, column j) -> raw panel coordinates (row, column)."""
    j_o, i_o = frame["origin_px"]
    sx, sy = frame["x_axis"]["slope"], frame["y_axis"]["slope"]
    return i_o + (i - i_o) + sx * (j - j_o), j_o + (j - j_o) + sy * (i - i_o)


def to_frame(frame: dict, r: float, c: float) -> tuple[float, float]:
    """Raw panel coordinates (row, column) -> deskewed panel coordinates (row i, column j)."""
    j_o, i_o = frame["origin_px"]
    sx, sy = frame["x_axis"]["slope"], frame["y_axis"]["slope"]
    a = np.array([[1.0, sx], [sy, 1.0]])  # [r - i_o, c - j_o] = a @ [i - i_o, j - j_o]
    di, dj = np.linalg.solve(a, [r - i_o, c - j_o])
    return i_o + float(di), j_o + float(dj)


def read_panel(ink: np.ndarray, p: dict, key: str) -> dict:
    """Steps 3-6 of the procedure on one panel (raw or deskewed). Coordinates are panel-relative."""
    col_runs = [longest_run(ink[:, j]) for j in range(ink.shape[1])]
    row_runs = [longest_run(ink[i, :]) for i in range(ink.shape[0])]
    yax = int(np.argmax(col_runs))  # y-axis column (left-most maximum)
    xax = int(np.argmax(row_runs))  # x-axis row
    # the axes are a few px thick: use the inner edge (plot side)
    while yax + 1 < ink.shape[1] and col_runs[yax + 1] > 0.8 * col_runs[yax]:
        yax += 1
    while xax - 1 >= 0 and row_runs[xax - 1] > 0.8 * row_runs[xax]:
        xax -= 1
    xc = centres(ink[xax - 18 : xax - 6, :].mean(axis=0) >= 0.8)
    xc = [c for c in xc if c > yax + 10]
    yc = centres(ink[:, yax + 6 : yax + 18].mean(axis=1) >= 0.8)
    yc = sorted((c for c in yc if c < xax - 10), reverse=True)  # bottom (largest row) first
    xt, xv, (ax, bx), res_x = fit_ticks(xc, ALPHAS, key, "x")
    yt_sorted, yv, (ay, by), res_y = fit_ticks(yc, p["y_ticks"], key, "y")
    lo, hi = p["y_search"]
    r_lo, r_hi = sorted(((hi - by) / ay, (lo - by) / ay))
    best_by_alpha = {a: (-9.0, 0, 0, 0) for a in ALPHAS}
    for side in range(28, 47, 2):
        sc = square_scores(ink, side)
        for a in ALPHAS:
            tx = (a - bx) / ax  # column of this alpha (also where its tick is hidden)
            c0, c1 = int(tx) - 30, int(tx) + 31
            rr0, rr1 = max(int(r_lo), 0), min(int(r_hi) + 1, ink.shape[0])
            win = sc[rr0:rr1, c0:c1]
            k = int(np.argmax(win))
            i, j = divmod(k, win.shape[1])
            if win[i, j] > best_by_alpha[a][0]:
                best_by_alpha[a] = (float(win[i, j]), side, rr0 + i, c0 + j)
    return {"axes_px": (yax, xax), "xt": xt, "xv": xv, "ax": ax, "bx": bx, "res_x": res_x,
            "yt": yt_sorted, "yv": yv, "ay": ay, "by": by, "res_y": res_y,
            "markers": best_by_alpha}  # fmt: skip


def _calibration(rd: dict, x0: int, y0: int) -> dict:
    return {"x_ticks_px": [x0 + c for c in rd["xt"]], "x_tick_values": rd["xv"],
            "y_ticks_px": [y0 + c for c in rd["yt"]], "y_tick_values": rd["yv"],
            "x_per_px": rd["ax"], "y_per_px": rd["ay"],
            "max_residual_x_deg": round(rd["res_x"], 4), "max_residual_y": round(rd["res_y"], 5)}  # fmt: skip


def digitise(pdf: Path, overlays: Path | None) -> dict:
    pages: dict[int, np.ndarray] = {}
    out: dict = {}
    for key, p in PANELS.items():
        ink_page = pages.setdefault(p["pdf_page"], render(pdf, p["pdf_page"]))
        x0, y0, x1, y1 = p["box"]
        raw = ink_page[y0:y1, x0:x1]
        ink, frame = deskew(raw)
        rd = read_panel(ink, p, key)  # corrected reading (deskewed panel)
        ru = read_panel(raw, p, key)  # superseded reading (raw panel, as the first version)
        ay, by, ax, bx = rd["ay"], rd["by"], rd["ax"], rd["bx"]
        yax_d = rd["axes_px"][0]
        pts, far, check = [], 0.0, 0.0
        for a in ALPHAS:
            score, side, i, j = rd["markers"][a]
            r_raw, c_raw = to_raw(frame, i, j)
            _, _, iu, ju = ru["markers"][a]
            i_chk, _ = to_frame(frame, iu, ju)  # raw-render marker centre mapped into the frame
            check = max(
                check, abs(float(np.polyval([ay, by], i_chk)) - float(np.polyval([ay, by], i)))
            )
            far = max(far, abs(j - yax_d))
            pts.append({"alpha_deg": a,
                        "value": round(float(np.polyval([ay, by], i)), 4),
                        "value_uncorrected": round(float(np.polyval([ru["ay"], ru["by"]], iu)), 4),
                        "alpha_read_deg": round(float(np.polyval([ax, bx], j)), 3),
                        "pixel": [round(x0 + c_raw, 1), round(y0 + r_raw, 1)],
                        "pixel_deskewed": [x0 + j, y0 + i], "square_side_px": side,
                        "score": round(score, 3)})  # fmt: skip
        xl, yl = frame["x_axis"], frame["y_axis"]
        out[key] = {
            "pdf_page": p["pdf_page"], "printed_page": p["printed_page"], "panel": p["panel"],
            "unit": p["unit"],
            "axis_tilt": {
                "x_axis_px_per_1000": round(frame["x_axis_tilt_px_per_1000"], 3),
                "y_axis_px_per_1000": round(frame["y_axis_tilt_px_per_1000"], 3),
                "note": "x axis: d(row)/d(column); y axis: d(column)/d(row); raw render, page px",
                "origin_px": [round(x0 + frame["origin_px"][0], 2), round(y0 + frame["origin_px"][1], 2)],
                "x_axis_fit": {"samples": xl["samples"], "span_px": [x0 + v for v in xl["span_px"]],
                               "thickness_px": xl["thickness_px"],
                               "rms_residual_px": round(xl["rms_residual_px"], 3),
                               "max_residual_px": round(xl["max_residual_px"], 3),
                               "slope_se_px_per_1000": round(1000.0 * xl["slope_se"], 4)},
                "y_axis_fit": {"samples": yl["samples"], "span_px": [y0 + v for v in yl["span_px"]],
                               "thickness_px": yl["thickness_px"],
                               "rms_residual_px": round(yl["rms_residual_px"], 3),
                               "max_residual_px": round(yl["max_residual_px"], 3),
                               "slope_se_px_per_1000": round(1000.0 * yl["slope_se"], 4)},
                "value_uncertainty_at_far_marker": round(xl["slope_se"] * far * abs(ay), 6),
            },
            "calibration": {**_calibration(rd, x0, y0),
                            "x_axis_line_value": round(float(np.polyval([ay, by], frame["origin_px"][1])), 5)},
            "one_pixel": {"alpha_deg": round(abs(ax), 5), "value": round(abs(ay), 6)},
            "reading_uncertainty": round(rd["res_y"] + abs(ay), 5),
            "marker_check": {"max_value_difference": round(check, 6),
                             "note": "marker centres found on the raw render, mapped into the "
                                     "affine frame, vs the deskewed reading (value units)"},
            "uncorrected": {"note": "superseded: raw render, no deskew (the first version)",
                            "calibration": _calibration(ru, x0, y0),
                            "reading_uncertainty": round(ru["res_y"] + abs(ru["ay"]), 5)},
            "points": pts,
        }  # fmt: skip
        if key in ("roll.inv_t_half", "spiral.inv_t_half"):
            sas_on = read_sas_on(ink, rd, p)
            for q in sas_on:
                q["pixel_deskewed"] = [x0 + q["pixel_deskewed"][0], y0 + q["pixel_deskewed"][1]]
            out[key]["sas_on_check"] = {
                "note": "SAS-on points (hollow circles), procedure step 7; used by no comparison",
                "reading_uncertainty": out[key]["reading_uncertainty"], "points": sas_on}  # fmt: skip
        if overlays is not None:
            _overlay(ink, pts, (x0, y0), overlays / f"{key}.png")
    return out


def _overlay(ink: np.ndarray, pts: list[dict], off: tuple[int, int], path: Path) -> None:
    from PIL import Image, ImageDraw

    img = Image.fromarray(np.where(ink, 0, 255).astype(np.uint8)).convert("RGB")
    d = ImageDraw.Draw(img)
    for p in pts:
        x, y = p["pixel_deskewed"][0] - off[0], p["pixel_deskewed"][1] - off[1]
        r = p["square_side_px"] // 2
        d.rectangle((x - r, y - r, x + r, y + r), outline=(255, 0, 0), width=2)
        d.line((x - 6, y, x + 6, y), fill=(0, 0, 255), width=2)
        d.line((x, y - 6, x, y + 6), fill=(0, 0, 255), width=2)
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("--pdf", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--overlays", type=Path)
    a = ap.parse_args(argv)
    sha = hashlib.sha256(a.pdf.read_bytes()).hexdigest()
    if sha != PDF_SHA256:
        print(f"PDF sha256 {sha} != {PDF_SHA256}", file=sys.stderr)
        return 1
    panels = digitise(a.pdf, a.overlays)
    doc = {
        "schema": "aeroforge.digitised-figure/0.2",
        "source": "NGUYEN-TP1538",
        "pdf_sha256": PDF_SHA256,
        "figure": "Figure 15 (SAS off: hollow squares)",
        "caption": ("Variation of airplane dynamic lateral-directional stability with angle of "
                    "attack for airplane with and without SAS. h = 9144 m (30 000 ft); velocity "
                    "for 1g; level flight."),
        "text": ("PDF p.19 (printed 13): calculated with three-degree-of-freedom linearized "
                 "lateral-directional equations and the Appendix B data; 1/t_1/2 > 0 means a "
                 "damped (stable) mode; without SAS all three modes are stable up to alpha = 30 deg."),
        "digitised": True,
        "procedure": "data/reference/f16-tp1538/fig15_digitise.py (module docstring)",
        "render_dpi": DPI,
        "deskewed": True,
        "history": (
            "2026-12-12: the page rotation is corrected (procedure step 2). 'value' is the "
            "corrected reading; 'value_uncorrected' is the superseded first-version reading "
            "of the raw render, kept for audit. 2026-12-14: 'sas_on_check' added to the roll "
            "and spiral panels (procedure step 7); no other value changed."
        ),
        "panels": panels,
    }
    a.out.write_text(json.dumps(doc, indent=1) + "\n", encoding="utf-8")
    for k, p in panels.items():
        t = p["axis_tilt"]
        print(k, "tilt x/y px per 1000:", t["x_axis_px_per_1000"], t["y_axis_px_per_1000"],
              "cal", p["calibration"]["max_residual_y"], "u_read", p["reading_uncertainty"],
              "marker check", p["marker_check"]["max_value_difference"])  # fmt: skip
        for q in p["points"]:
            print(f"  alpha {q['alpha_deg']:4.0f}  corrected {q['value']:8.4f}  uncorrected "
                  f"{q['value_uncorrected']:8.4f}  diff {q['value'] - q['value_uncorrected']:+8.4f}"
                  f"  score {q['score']}")  # fmt: skip
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
