"""Round-2 verifier's grammar-aware airfoil-file generator (own code; not the PR's fuzzers).

``airfoil_file`` draws a section with a known intended geometry and writes it in one of the
documented formats with documented quirks; ``mutated_file`` corrupts such a file.
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import numpy as np
from hypothesis import strategies as st

sys.path.insert(0, str(Path(__file__).parent))
from _verify_r2_oracle import A_THICK, NacaR2, section_points, selig_u

HEADERS = {
    "xy": [("x", "y"), ("x/c", "y/c"), ("X", "Y"), ("x", "z")],
    "x_yu_yl": [("x", "yu", "yl"), ("x/c", "y_upper", "y_lower"), ("x", "yl", "yu"),
                ("x", "upper", "lower")],
    "xy_xy": [("x", "yu", "x", "yl"), ("xu", "yu", "xl", "yl"), ("xl", "yl", "xu", "yu"),
              ("x", "yl", "x", "yu")],
}


def _num(v: float, style: str) -> str:
    if style == "repr":
        return repr(float(v))
    if style == "e":
        return f"{v:.17e}"
    if style == "D":
        return f"{v:.17E}".replace("E", "D")
    return f"{v:.17g}"


def _tf(p: np.ndarray, deg: float, s: float, off: tuple[float, float]) -> np.ndarray:
    a = math.radians(deg)
    c, sn = math.cos(a), math.sin(a)
    return np.column_stack([s * (c * p[:, 0] - sn * p[:, 1]) + off[0],
                            s * (sn * p[:, 0] + c * p[:, 1]) + off[1]])


def _vertical(m: float, p: float, t: float, n: int, closed: bool) -> tuple[np.ndarray, np.ndarray]:
    """Upper and lower surfaces at the same x (y = yc ± yt, vertical; a test shape)."""
    x = 0.5 * (1 - np.cos(np.linspace(0, math.pi, n + 1)))
    a = A_THICK
    yt = 5 * t * (a[0] * np.sqrt(x) + a[1] * x + a[2] * x**2 + a[3] * x**3 + a[4] * x**4)
    if closed:
        yt = yt - x * yt[-1]
    sec = NacaR2("4", m, p, t)
    yc = np.array([float(sec.camber(float(v))[0]) for v in x])
    return np.column_stack([x, yc + yt]), np.column_stack([x, yc - yt])


@st.composite
def airfoil_file(draw):
    """(bytes, intended raw Selig CCW loop, format id, import kwargs)."""
    m = draw(st.sampled_from([0.0, 0.02, 0.04]))
    p = draw(st.sampled_from([0.3, 0.4, 0.5]))
    t = draw(st.sampled_from([0.09, 0.12, 0.15, 0.21]))
    n = draw(st.integers(24, 70))
    closed = draw(st.booleans())
    fmt = draw(st.sampled_from(["selig", "xfoil_plain", "lednicer", "ises", "mses", "table",
                                "json"]))
    layout = draw(st.sampled_from(["xy", "x_yu_yl", "xy_xy"])) if fmt == "table" else "xy"
    deg = draw(st.sampled_from([0.0, 3.0, -7.5, 12.0])) if layout == "xy" else 0.0
    s = draw(st.sampled_from([1.0, 0.37, 250.0, 100.0]))
    off = draw(st.sampled_from([(0.0, 0.0), (-500.0, 30.0), (12.5, -3.0)]))
    style = draw(st.sampled_from(["repr", "e", "D", "g"]))
    if layout == "xy":
        loop = section_points(NacaR2("4", m, p, t, closed), selig_u(n))
        up = loop[: n + 1][::-1]  # LE -> TE
        lo = loop[n:]  # LE -> TE
    else:
        up, lo = _vertical(m, p, t, n, closed)
        loop = np.vstack([up[::-1], lo[1:]])
    loop = _tf(loop, deg, s, off)
    up, lo = _tf(up, deg, s, off), _tf(lo, deg, s, off)
    order = draw(st.sampled_from(["ccw", "cw", "le_start"])) if fmt in (
        "selig", "xfoil_plain", "ises", "json") else "ccw"
    if order == "cw":
        rows = loop[::-1]
    elif order == "le_start":
        # LE -> lower -> TE_lower, then TE_upper -> upper -> (just before the LE); the importer
        # re-orders it to start at the TE, so the intended loop is unchanged
        rows = np.vstack([loop[n:], loop[:n]])
    else:
        rows = loop
    sep = draw(st.sampled_from([" ", "  ", "\t", " \t "])) if fmt != "table" else draw(
        st.sampled_from([",", ";", "\t", ", "]))
    lead = draw(st.sampled_from(["", "  "]))

    def row(vals):
        return lead + sep.join(_num(v, style) for v in vals)

    lines: list[str] = []
    kw: dict = {}
    if fmt == "json":
        doc = {"coordinates": [[float(a), float(b)] for a, b in rows]}
        text = json.dumps(doc)
        return text.encode(), loop, fmt, kw
    if fmt in ("selig", "ises", "mses", "lednicer"):
        lines.append(draw(st.sampled_from(["NACA test", "Verifier R2 section", "airfoil-x 2"])))
    if fmt in ("ises", "mses"):
        lines.append("  -2.0  3.0  -2.5  2.5")
    if fmt == "lednicer":
        cs = draw(st.sampled_from(["{a}. {b}.", "{a} {b}", "{a}.0 {b}.0"]))
        lines.append(cs.format(a=len(up), b=len(lo)))
        lines.append("")
        lines += [row(v) for v in up]
        lines.append("")
        lines += [row(v) for v in lo]
    elif fmt == "table":
        hdr = draw(st.sampled_from(HEADERS[layout]))
        if draw(st.booleans()):
            lines.append("# verifier r2 table")
        lines.append(sep.join(hdr))
        if layout == "xy":
            lines += [row(v) for v in rows]
        elif layout == "x_yu_yl":
            swap = hdr[1] in ("yl",)
            for (x, a), (_, b) in zip(up, lo, strict=True):
                lines.append(row((x, b, a) if swap else (x, a, b)))
        else:
            swap = hdr[0] == "xl" or hdr[1] == "yl"
            for a, b in zip(up, lo, strict=True):
                lines.append(row((b[0], b[1], a[0], a[1]) if swap else (a[0], a[1], b[0], b[1])))
    else:
        lines += [row(v) for v in rows]
    if fmt == "mses":
        lines.append(lead + sep.join(["999.0", "999.0"]))
        flap = _tf(section_points(NacaR2("4", 0.0, 0.0, 0.12), selig_u(20)), -10.0, 0.3 * s,
                   (off[0] + 1.05 * s, off[1] - 0.05 * s))
        lines += [row(v) for v in flap]
    eol = draw(st.sampled_from(["\n", "\r\n", "\r"]))
    text = eol.join(lines) + eol
    tail = draw(st.sampled_from(["", "eof", "eof_nul", "blank"]))
    if tail == "eof":
        text += "\x1a junk after eof 1 2 3"
    elif tail == "blank":
        text += eol * 3
    enc = draw(st.sampled_from(["utf8", "bom", "utf16le", "utf16be"]))
    if enc == "utf8":
        data = text.encode()
    elif enc == "bom":
        data = b"\xef\xbb\xbf" + text.encode()
    elif enc == "utf16le":
        data = b"\xff\xfe" + text.encode("utf-16-le")
    else:
        data = b"\xfe\xff" + text.encode("utf-16-be")
    if tail == "eof_nul" and enc in ("utf8", "bom"):
        data += b"\x1a" + b"\x00" * 32
    return data, loop, fmt, kw


TOKENS = ["0", "1", "-0", "1.5", ".5", "5.", "1e3", "1E-3", "1D2", "2d-1", "nan", "inf", "-inf",
          "1e999", "999.0", "61.", "0,5", ";", ",", "#", "!", "x", "y", "yu", "yl", "xu",
          "NACA", "\t", "1" + "0" * 30, "0x10", "1_0", "+", "-", "e5", "1e", "\uff11"]


@st.composite
def mutated_file(draw):
    data, _, _, _ = draw(airfoil_file())
    try:
        text = data.decode("utf-8-sig") if not data.startswith((b"\xff\xfe", b"\xfe\xff")) \
            else data.decode("utf-16")
    except UnicodeDecodeError:
        text = data.decode("latin-1")
    lines = text.splitlines()
    for _ in range(draw(st.integers(1, 3))):
        if not lines:
            break
        op = draw(st.sampled_from(["del", "dup", "swap", "insert", "char", "trunc", "tokens"]))
        i = draw(st.integers(0, len(lines) - 1))
        if op == "del":
            del lines[i]
        elif op == "dup":
            lines.insert(i, lines[i])
        elif op == "swap" and i + 1 < len(lines):
            lines[i], lines[i + 1] = lines[i + 1], lines[i]
        elif op == "insert":
            lines.insert(i, " ".join(draw(st.lists(st.sampled_from(TOKENS), min_size=1,
                                                   max_size=5))))
        elif op == "char" and lines[i]:
            j = draw(st.integers(0, len(lines[i]) - 1))
            c = draw(st.sampled_from([*"0123456789.-+eEdD ,;\t#x", "\x00", "\x1a"]))
            lines[i] = lines[i][:j] + c + lines[i][j + 1:]
        elif op == "trunc":
            lines = lines[: i + 1]
        elif op == "tokens":
            lines[i] = " ".join(draw(st.lists(st.sampled_from(TOKENS), min_size=1, max_size=6)))
    return "\n".join([*lines, ""]).encode("utf-8", "surrogatepass")
