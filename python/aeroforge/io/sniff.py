"""Format detection for :func:`aeroforge.io.import_geometry` (extension, then content)."""

from __future__ import annotations

import re
from pathlib import Path

from aeroforge.io.safety import GeometryImportError

__all__ = ["FORMATS", "PARAMETRIC_FORMATS", "REFERENCE_FORMATS", "sniff_format"]

PARAMETRIC_FORMATS = ("vsp3", "avl", "xflr5", "cpacs")
REFERENCE_FORMATS = ("stl", "obj", "gltf", "glb", "step", "iges")
FORMATS = PARAMETRIC_FORMATS + REFERENCE_FORMATS

_EXT = {
    ".vsp3": "vsp3",
    ".avl": "avl",
    ".stl": "stl",
    ".obj": "obj",
    ".gltf": "gltf",
    ".glb": "glb",
    ".step": "step",
    ".stp": "step",
    ".iges": "iges",
    ".igs": "iges",
}
_ALIASES = {"openvsp": "vsp3", "vsp": "vsp3", "stp": "step", "igs": "iges", "xfl": "xflr5"}


def _xml_root(head: bytes) -> str | None:
    """Name of the first element in an XML prefix (comments, PIs and DOCTYPE skipped)."""
    txt = head.decode("utf-8", errors="ignore")
    txt = re.sub(r"<\?.*?\?>", "", txt, flags=re.S)
    txt = re.sub(r"<!--.*?-->", "", txt, flags=re.S)
    txt = re.sub(r"<!DOCTYPE[^>]*>", "", txt, flags=re.S | re.I)
    m = re.search(r"<\s*([A-Za-z_][\w.\-:]*)", txt)
    return m.group(1) if m else None


def sniff_format(path: Path, fmt: str | None = None, head: bytes | None = None) -> str:
    """Return the format id of ``path`` (``fmt`` overrides; aliases accepted).

    ``.xml`` files are told apart by their root element: ``Vsp_Geometry`` (OpenVSP),
    ``explane`` (XFLR5), ``cpacs`` (CPACS). Unknown extensions are sniffed from content.
    """
    if fmt is not None:
        f = _ALIASES.get(fmt.lower(), fmt.lower())
        if f not in FORMATS:
            raise GeometryImportError(f"unknown format {fmt!r}; supported: {', '.join(FORMATS)}")
        return f
    if head is None:
        try:
            with path.open("rb") as fh:
                head = fh.read(4096)
        except OSError as e:
            raise GeometryImportError(f"cannot read {path}: {e.strerror or e}") from None
    ext = path.suffix.lower()
    if ext == ".mass":
        raise GeometryImportError("an AVL .mass file is imported together with its .avl file")
    if ext in _EXT and ext != ".stl":
        return _EXT[ext]
    if ext == ".stl":
        return "stl"
    if head.startswith(b"glTF"):
        return "glb"
    if head.lstrip().startswith(b"ISO-10303-21"):
        return "step"
    root = _xml_root(head) if b"<" in head[:1024] else None
    if root is not None:
        r = root.split(":")[-1]
        if r == "Vsp_Geometry":
            return "vsp3"
        if r.lower() == "explane":
            return "xflr5"
        if r == "cpacs":
            return "cpacs"
        raise GeometryImportError(
            f"{path.name}: XML root <{root}> is not a supported geometry format"
        )
    if ext == ".json" or head.lstrip().startswith(b"{"):
        if b'"asset"' in head:
            return "gltf"
    if len(head) >= 80 and head[72:73] == b"S" and re.match(rb"^.{72}S\s*\d", head, re.S):
        return "iges"
    lines = head.decode("utf-8", errors="ignore").splitlines()
    if any(ln.startswith(("v ", "f ")) for ln in lines):
        return "obj"
    raise GeometryImportError(
        f"{path.name}: cannot determine the format; pass format= (one of {', '.join(FORMATS)})"
    )
