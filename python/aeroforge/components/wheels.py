"""Wheel sets: install verbatim (or recorded-filtered) wheels into a component tree (design §6).

A ``wheelset.tar`` holds ``wheelset.json`` and ``wheels/*.whl``. ``wheelset.json``::

    {"format": "aeroforge.wheelset", "python": {"implementation": "cpython", "version": "3.13"},
     "wheels": [{"file": "neuralfoil-0.3.3-py3-none-any.whl", "name": "neuralfoil",
                 "version": "0.3.3", "sha256": "…", "size": 7555964,
                 "upstream": {"url": "https://files.pythonhosted.org/…", "sha256": "…"},
                 "modified": false, "removed": []}]}

Wheels are installed with pypa ``installer`` into ``<tree>/site-packages`` (scripts into
``<tree>/bin``); no package code runs during installation and no bytecode is compiled.
Each wheel's ``RECORD`` is validated against its contents before installation.

A wheel set may also carry ``NOTICES/``: licence and notice texts for the code its wheels bundle
(``build.notices`` of the component definition). They are copied to ``<tree>/NOTICES`` unchanged
and count towards the signed installed size. A wheel-set artifact carries no ``tree_sha256``:
the NOTICES are covered, like the wheels, by the artifact's SHA-256 in the signed index.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import zipfile
from pathlib import Path
from typing import Any

from aeroforge.components.archive import check_member_name
from aeroforge.components.errors import ManifestError, UnsafeArchiveError, VerificationError

__all__ = ["WHEELSET_FORMAT", "install_wheelset", "read_wheelset"]

WHEELSET_FORMAT = "aeroforge.wheelset"
SITE_DIR = "site-packages"
NOTICES_DIR = "NOTICES"


def read_wheelset(root: Path) -> dict[str, Any]:
    """Load and validate ``wheelset.json`` from an extracted wheel set directory."""
    f = Path(root) / "wheelset.json"
    try:
        doc = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        raise ManifestError(f"wheel set has no valid wheelset.json: {e}") from e
    if not isinstance(doc, dict) or doc.get("format") != WHEELSET_FORMAT:
        raise ManifestError(f"wheelset.json format must be {WHEELSET_FORMAT!r}")
    wheels = doc.get("wheels")
    if not isinstance(wheels, list) or not wheels:
        raise ManifestError("wheelset.json lists no wheels")
    for w in wheels:
        if not isinstance(w, dict) or not {"file", "name", "version", "sha256", "size"} <= set(w):
            raise ManifestError("wheelset.json wheel entries need file, name, version, sha256, size")
        check_member_name(w["file"])
        if "/" in w["file"] or not w["file"].endswith(".whl"):
            raise ManifestError(f"wheel file name {w['file']!r} invalid")
    return doc


def _script_kind() -> str:
    if os.name != "nt":
        return "posix"
    from aeroforge.components.platforms import host_machine

    # not platform.machine(): on Windows it also reads the host name (see host_machine)
    return "win-arm64" if host_machine().lower() in ("arm64", "aarch64") else "win-amd64"


def install_wheelset(extracted: Path, tree: Path, *, max_bytes: int,
                     interpreter: str | None = None) -> list[dict[str, str]]:
    """Install every wheel listed in ``extracted/wheelset.json`` into ``tree``.

    Returns ``[{name, version}]``. Raises on a hash mismatch, a RECORD mismatch, an unsafe
    member name, or when the uncompressed total exceeds ``max_bytes``.
    """
    from installer import install
    from installer.destinations import SchemeDictionaryDestination
    from installer.sources import WheelFile

    doc = read_wheelset(extracted)
    site = tree / SITE_DIR
    scheme = {
        "purelib": str(site),
        "platlib": str(site),
        "headers": str(tree / "include"),
        "scripts": str(tree / "bin"),
        "data": str(tree / "data"),
    }
    for d in scheme.values():
        Path(d).mkdir(parents=True, exist_ok=True)
    dest = SchemeDictionaryDestination(
        scheme, interpreter=interpreter or sys.executable, script_kind=_script_kind(),  # type: ignore[arg-type]
        bytecode_optimization_levels=(), overwrite_existing=False,
    )
    total = 0
    installed = []
    for w in doc["wheels"]:
        path = Path(extracted) / "wheels" / w["file"]
        if not path.is_file():
            raise VerificationError(f"wheel set is missing {w['file']}")
        h = hashlib.sha256(path.read_bytes()).hexdigest()
        if h != w["sha256"] or path.stat().st_size != w["size"]:
            raise VerificationError(f"wheel {w['file']}: hash or size differs from wheelset.json")
        with zipfile.ZipFile(path) as zf:
            for info in zf.infolist():
                check_member_name(info.filename if not info.is_dir() else info.filename.rstrip("/"))
                total += info.file_size
                if total > max_bytes:
                    raise UnsafeArchiveError(
                        f"wheel set expands beyond the signed installed size ({max_bytes} bytes)")
        with WheelFile.open(path) as source:
            try:
                source.validate_record()
            except Exception as e:  # installer raises its own validation error types
                raise VerificationError(f"wheel {w['file']}: RECORD validation failed: {e}") from e
            install(source, dest, additional_metadata={"INSTALLER": b"aeroforge-components\n"})
        installed.append({"name": w["name"], "version": w["version"]})
    notices = Path(extracted) / NOTICES_DIR
    if notices.is_symlink() or (notices.exists() and not notices.is_dir()):
        raise UnsafeArchiveError(f"wheel set {NOTICES_DIR} is not a directory")
    if notices.is_dir():
        for f in sorted(notices.rglob("*")):
            rel = f.relative_to(extracted).as_posix()
            check_member_name(rel)
            if f.is_symlink() or not (f.is_dir() or f.is_file()):
                raise UnsafeArchiveError(f"wheel set member {rel} is not a regular file")
            if f.is_dir():
                continue
            total += f.stat().st_size
            if total > max_bytes:
                raise UnsafeArchiveError(
                    f"wheel set expands beyond the signed installed size ({max_bytes} bytes)")
            dest = tree / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(f, dest)
    return installed
