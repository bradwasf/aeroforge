"""Malformed STEP variants of the round-3 B-spline loft (R3-E1d). Pure text edits of a STEP
file written by ``cad_shapes.py loft step``; every variant still parses as STEP syntax except
``truncated``. Used by tests/verify_geometry_import_r3_cad.py."""

from __future__ import annotations

import re


def _surface_block(text: str) -> tuple[int, int]:
    i = text.index("RATIONAL_B_SPLINE_SURFACE((")
    j = text.index(")))", i)
    return i + len("RATIONAL_B_SPLINE_SURFACE("), j + 2


def _weights(text: str, w: str) -> str:
    i, j = _surface_block(text)
    block = re.sub(r"[-+]?\d+\.\d*(?:E[-+]?\d+)?", w, text[i:j])
    return text[:i] + block + text[j:]


def _poles(text: str) -> list[str]:
    head = text.index("B_SPLINE_SURFACE(2,2,(")
    end = text.index(".UNSPECIFIED.", head)
    return re.findall(r"#\d+", text[head:end])


def _set_points(text: str, ids: list[str], coords: str) -> str:
    for pid in ids:
        text = re.sub(
            rf"^{pid} = CARTESIAN_POINT\('',\([^;]*\);",
            f"{pid} = CARTESIAN_POINT('',({coords}));",
            text,
            flags=re.MULTILINE,
        )
    return text


def variants(text: str) -> dict[str, str]:
    poles = _poles(text)
    out = {
        "weights_zero": _weights(text, "0."),
        "weights_negative": _weights(text, "-1."),
        "weights_huge": _weights(text, "1.E300"),
        "pole_huge": _set_points(text, poles[:1], "1.E300,1.E300,1.E300"),
        "poles_coincident": _set_points(text, poles, "0.1,0.1,0.1"),
        "mults_inconsistent": text.replace("((1,2,2,2,2,1),", "((5,5,5,5,5,5),", 1),
        "degree_zero": text.replace("B_SPLINE_SURFACE(2,2,(", "B_SPLINE_SURFACE(0,0,(", 1),
        "degree_huge": text.replace("B_SPLINE_SURFACE(2,2,(", "B_SPLINE_SURFACE(99,99,(", 1),
        "truncated": text[: int(len(text) * 0.6)],
    }
    for k, v in out.items():
        assert k == "truncated" or v != text, k
    return out
