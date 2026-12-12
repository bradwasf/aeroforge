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
2. Find the axes. The y axis is the column with the longest run of ink inside the panel box,
   and the x axis is the row with the longest run.
3. Find the tick marks. Tick candidates are columns (x) or rows (y) inked over at least 80 % of
   the band 6-17 px inside the axis; TP 1538 ticks point into the plot. Adjacent hits are
   merged, and each candidate is the centre of its run. Candidates are matched in order to the
   tick values. The largest matching, of at least 3 ticks, whose least-squares line leaves
   every matched tick within 6 px is used; ties go to the smallest residual. A curve or marker
   touching the band adds candidates that do not fit the even spacing. A tick hidden under a
   marker (Fig. 15c, alpha = 5-15 deg) is left out, and the line still gives its column.
4. Calibrate. x tick values are 5, 10, ..., 30 deg (left to right); y tick values are the
   panel's printed tick values (bottom to top). Each axis is the least-squares line of step 3;
   the ticks used and the maximum residual are recorded.
5. Locate the markers. Each alpha column (±30 px about the calibrated column) is searched within the panel's y
   search range for the best hollow square of side 28-46 px. The score is the ink fraction on a
   4 px outline minus the ink fraction inside it (1 for a perfect hollow square, lower for a
   circle). The marker value is the square's centre mapped through the calibration.

The x calibration only centres the marker search. Each value comes from the y calibration
and the marker's centre row; ``alpha_read_deg`` records where the marker sits on the x line.

Reading uncertainty (``reading_uncertainty`` per panel): the y-calibration residual plus one
pixel of marker-centre error, in value units. The figure's own plotting accuracy is not
stated. An overlay image of every detection is written, so each one can be checked by eye.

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
    for i, m in enumerate(list(mask) + [False]):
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


def digitise(pdf: Path, overlays: Path | None) -> dict:
    pages: dict[int, np.ndarray] = {}
    out: dict = {}
    for key, p in PANELS.items():
        ink_page = pages.setdefault(p["pdf_page"], render(pdf, p["pdf_page"]))
        x0, y0, x1, y1 = p["box"]
        ink = ink_page[y0:y1, x0:x1]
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
        pts = []
        for a in ALPHAS:
            score, side, i, j = best_by_alpha[a]
            pts.append({"alpha_deg": a,
                        "value": round(float(np.polyval([ay, by], i)), 4),
                        "alpha_read_deg": round(float(np.polyval([ax, bx], j)), 3),
                        "pixel": [x0 + j, y0 + i], "square_side_px": side,
                        "score": round(score, 3)})  # fmt: skip
        out[key] = {
            "pdf_page": p["pdf_page"], "printed_page": p["printed_page"], "panel": p["panel"],
            "unit": p["unit"],
            "calibration": {"x_ticks_px": [x0 + c for c in xt], "x_tick_values": xv,
                            "y_ticks_px": [y0 + c for c in yt_sorted], "y_tick_values": yv, "x_per_px": ax, "y_per_px": ay,
                            "max_residual_x_deg": round(res_x, 4), "max_residual_y": round(res_y, 5)},
            "one_pixel": {"alpha_deg": round(abs(ax), 5), "value": round(abs(ay), 6)},
            "reading_uncertainty": round(res_y + abs(ay), 5),
            "points": pts,
        }  # fmt: skip
        if overlays is not None:
            _overlay(ink, pts, (x0, y0), overlays / f"{key}.png")
    return out


def _overlay(ink: np.ndarray, pts: list[dict], off: tuple[int, int], path: Path) -> None:
    from PIL import Image, ImageDraw

    img = Image.fromarray(np.where(ink, 0, 255).astype(np.uint8)).convert("RGB")
    d = ImageDraw.Draw(img)
    for p in pts:
        x, y = p["pixel"][0] - off[0], p["pixel"][1] - off[1]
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
        "schema": "aeroforge.digitised-figure/0.1",
        "source": "NGUYEN-TP1538",
        "pdf_sha256": PDF_SHA256,
        "figure": "Figure 15 (SAS off: hollow squares)",
        "caption": ("Variation of airplane dynamic lateral-directional stability with angle of "
                    "attack for airplane with and without SAS. h = 9144 m (30 000 ft); velocity "
                    "for 1g; level flight."),  # fmt: skip
        "text": ("PDF p.19 (printed 13): calculated with three-degree-of-freedom linearized "
                 "lateral-directional equations and the Appendix B data; 1/t_1/2 > 0 means a "
                 "damped (stable) mode; without SAS all three modes are stable up to alpha = 30 deg."),  # fmt: skip
        "digitised": True,
        "procedure": "data/reference/f16-tp1538/fig15_digitise.py (module docstring)",
        "render_dpi": DPI,
        "panels": panels,
    }
    a.out.write_text(json.dumps(doc, indent=1) + "\n", encoding="utf-8")
    for k, p in panels.items():
        print(k, [(q["alpha_deg"], q["value"], q["score"]) for q in p["points"]],
              "cal", p["calibration"]["max_residual_y"])  # fmt: skip
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
