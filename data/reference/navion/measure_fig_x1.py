"""Re-measure the Navion three-view (Teper, NASA CR-96008, Fig. X-1) used by build_model.py.

Teper's Fig. X-1 (printed p.100, PDF p.106) is a three-view drawing without dimension lines.
``build_model.py`` takes from it only what Suit's Table I does not give: the longitudinal and
vertical positions of the wing, tailplane and fin, the fin's shape ratios, the fuselage outline
and the aileron's spanwise extent. Every value is an ESTIMATE scaled from the drawing.

The scale is the drawing's own span: wing-tip to wing-tip in the top view equals b = 33.4 ft
(Teper Fig. X-1 / Table X-A).

This script renders the page and repeats the pixel scans whose results are stored in
``drawing-measurements.json``. It needs the PDF, which is never committed. Download it from
https://ntrs.nasa.gov/api/citations/19690022405/downloads/19690022405.pdf; its SHA-256 must be
the one recorded in source-data.json. Run it with pypdfium2 and Pillow, which are not project
dependencies, for example::

    uv run --no-project --with pypdfium2 --with pillow --with numpy \
        python -I data/reference/navion/measure_fig_x1.py /path/to/19690022405.pdf

It prints the measured pixel values. Compare them with the ``pixels`` blocks of
``drawing-measurements.json``.
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
SHA = json.loads((HERE / "source-data.json").read_text())["sources"]["TEPER-CR96008"]["pdf_sha256"]
PAGE = 106  # PDF page (printed p.100)
SCALE = 6.0  # pypdfium2 render scale (432 dpi)


def _runs(a: np.ndarray, off: int) -> list[tuple[int, int]]:
    idx = np.nonzero(a)[0]
    out: list[tuple[int, int]] = []
    if idx.size == 0:
        return out
    s = p = int(idx[0])
    for v in idx[1:]:
        if v != p + 1:
            out.append((s + off, p + off))
            s = int(v)
        p = int(v)
    out.append((s + off, p + off))
    return out


def main(pdf: str) -> None:
    import pypdfium2 as pdfium

    data = Path(pdf).read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    if digest != SHA:
        raise SystemExit(f"SHA-256 {digest} is not the recorded {SHA}")
    img = pdfium.PdfDocument(data)[PAGE - 1].render(scale=SCALE).to_pil().convert("L")
    im = np.asarray(img) < 128
    print("image", im.shape)
    top = im[720:2610, 2700:4400]
    ys, xs = np.nonzero(top)
    print("top view bbox x", xs.min() + 2700, xs.max() + 2700, "y", ys.min() + 720, ys.max() + 720)
    for row in (800, 1550, 1340, 1400, 1500):
        print("top row", row, _runs(im[row, 2700:4400], 2700))
    for row in range(760, 1580):
        if im[row, 3300:3520].sum() > 60:
            print("chordwise line at top-view row", row)
    for x in (2847, 2900, 3000, 3100, 3550, 3600, 3700, 3800, 3900, 4000, 4100, 4200, 4300):
        c = 1673
        up = np.nonzero(im[c - 140 : c, x])[0]
        dn = np.nonzero(im[c : c + 140, x])[0]
        print("top col", x, "outline rows", c - 140 + int(up.min()), c + int(dn.max()))
    for x in (2795, 2860, 3000, 3100, 3300, 3500, 3600, 3700, 3800, 3900, 4000, 4100, 4200, 4310):
        print("side col", x, _runs(im[2860:3260, x], 2860))
    for row in (2803, 3000, 3055):
        print("side row", row, _runs(im[row, 3950:4340], 3950))
    for col in (1306, 1418):
        print("front col", col, _runs(im[2780:3240, col], 2780))


if __name__ == "__main__":
    main(sys.argv[1])
