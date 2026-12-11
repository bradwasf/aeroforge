"""Round-3 verifier helpers for the AVL COMPONENT checks (R3-A1, R3-A2; verify/geometry-import-r3).

Written by the verifier from the AVL 3.52 source:
- ``ainput.f:301-305``: every SURFACE increments NSURF, and its default component index is
  ``LNCOMP(ISURF) = ISURF``.
- ``ainput.f:469``: ``COMPONENT`` (or ``INDEX``) sets ``LNCOMP(ISURF)``.
- ``amake.f:736, 886``: a YDUPLICATE image is the next surface (NSURF + 1) and shares its
  parent's ``LNCOMP``.

:func:`partition` gives the effective component partition of an AVL file's text, which AVL then
uses as the composite-surface grouping (asetup.f LVCOMP, atpforc.f:163).
"""

from __future__ import annotations


def _lines(text: str) -> list[str]:
    out = []
    for ln in text.splitlines()[1:]:  # first line is the title
        s = ln.split("#", 1)[0].split("!", 1)[0].strip()
        if s:
            out.append(s)
    return out


def surfaces(text: str) -> list[tuple[str, int]]:
    """[(surface name, effective component index)], YDUPLICATE images as ``name + "'"``."""
    ls = _lines(text)
    out: list[tuple[str, int]] = []
    nsurf = 0
    cur: dict | None = None

    def flush() -> None:
        nonlocal nsurf
        if cur is None:
            return
        out.append((cur["name"], cur["comp"]))
        if cur["ydup"]:
            nsurf += 1  # the image is surface NSURF+1 and shares LNCOMP (amake.f SDUPL)
            out.append((cur["name"] + "'", cur["comp"]))

    i = 0
    while i < len(ls):
        k = ls[i][:4].upper()
        if k == "SURF":
            flush()
            nsurf += 1
            cur = {"name": ls[i + 1], "comp": nsurf, "ydup": False}
            i += 2
            continue
        if k == "BODY":
            flush()
            cur = None
        elif cur is not None and k in ("COMP", "INDE"):
            cur["comp"] = int(ls[i + 1].split()[0])
            i += 2
            continue
        elif cur is not None and k == "YDUP":
            cur["ydup"] = True
        i += 1
    flush()
    return out


def partition(text: str) -> list[frozenset[str]]:
    """Effective component groups (sets of surface names) of an AVL file, sorted."""
    g: dict[int, set[str]] = {}
    for name, c in surfaces(text):
        g.setdefault(c, set()).add(name)
    return sorted((frozenset(v) for v in g.values()), key=lambda s: sorted(s))


def stray_members(text: str, losses: list[str]) -> list[tuple[int, list[str]]]:
    """Surfaces that share an inferred ``COMPONENT n`` (one a loss line names "COMPONENT n
    inferred") without being named in that loss line. AVL then treats them as one composite
    surface by number collision (for example, a surface written without COMPONENT whose
    default index ``ISURF`` equals n). Names are compared without the image prime."""
    out = []
    groups: dict[int, list[str]] = {}
    for name, c in surfaces(text):
        groups.setdefault(c, []).append(name)
    for c, members in sorted(groups.items()):
        loss = next((x for x in losses if f"COMPONENT {c} inferred" in x), None)
        if loss is None:
            continue
        named = loss.split(":", 1)[0]
        stray = [m for m in members if m.rstrip("'") not in named]
        if stray:
            out.append((c, stray))
    return out
