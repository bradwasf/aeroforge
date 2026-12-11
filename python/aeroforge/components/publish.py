"""Publishing helpers: deterministic artifacts, index documents and test signing (design §10).

Used by ``scripts/components/*`` (maintainer/build hosts) and by the tests, so that the
artifacts the tests verify are made by the same code as real ones. Nothing here runs on end
users' machines during normal operation.
"""

from __future__ import annotations

import hashlib
import io
import json
import lzma
import os
import tarfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from aeroforge.components.archive import check_member_name, file_sha256, tree_digest, tree_listing
from aeroforge.components.model import INDEX_FORMAT, Index
from aeroforge.components.signing import KeyPair, sign

__all__ = [
    "artifact_entry",
    "build_index",
    "make_tar_xz",
    "make_wheelset_tar",
    "sign_detached",
    "write_signed",
]


def _iso(dt: datetime) -> str:
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def make_tar_xz(src_dir: Path, out: Path, *, preset: int = 9) -> dict[str, Any]:
    """Pack ``src_dir`` into a deterministic ``tar.xz`` (sorted, mtime 0, uid/gid 0).

    Returns the facts an artifact entry needs: ``size``, ``sha256``, ``installed_size``,
    ``tree_sha256`` and ``files``. Only regular files and directories are allowed.
    """
    src_dir = Path(src_dir)
    listing = tree_listing(src_dir)  # refuses symlinks / special files
    for rel, _, _ in listing:
        check_member_name(rel)
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.PAX_FORMAT) as tf:
        for rel, size, _ in listing:
            p = src_dir.joinpath(*rel.split("/"))
            ti = tarfile.TarInfo(rel)
            ti.size = size
            ti.mtime = 0
            ti.uid = ti.gid = 0
            ti.uname = ti.gname = ""
            ti.mode = 0o755 if os.access(p, os.X_OK) and os.name != "nt" else 0o644
            with open(p, "rb") as fh:
                tf.addfile(ti, fh)
    data = lzma.compress(buf.getvalue(), preset=preset)
    out.write_bytes(data)
    return {
        "size": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
        "installed_size": sum(s for _, s, _ in listing),
        "tree_sha256": tree_digest(listing),
        "files": len(listing),
    }


def make_wheelset_tar(wheels: list[dict[str, Any]], wheel_dir: Path, out: Path,
                      python: dict[str, str]) -> dict[str, Any]:
    """Pack wheels and ``wheelset.json`` into an uncompressed deterministic tar."""
    from aeroforge.components.wheels import WHEELSET_FORMAT

    doc = {"format": WHEELSET_FORMAT, "python": python, "wheels": wheels}
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.PAX_FORMAT) as tf:
        data = (json.dumps(doc, indent=1, sort_keys=True) + "\n").encode()
        ti = tarfile.TarInfo("wheelset.json")
        ti.size, ti.mtime, ti.mode = len(data), 0, 0o644
        tf.addfile(ti, io.BytesIO(data))
        for w in sorted(wheels, key=lambda w: w["file"]):
            p = Path(wheel_dir) / w["file"]
            ti = tarfile.TarInfo(f"wheels/{w['file']}")
            ti.size, ti.mtime, ti.mode = p.stat().st_size, 0, 0o644
            with open(p, "rb") as fh:
                tf.addfile(ti, fh)
    out.write_bytes(buf.getvalue())
    return {"size": out.stat().st_size, "sha256": file_sha256(out)}


def artifact_entry(path: Path, *, role: str, platform: dict[str, Any] | str, fmt: str,
                   installed_size: int, tree_sha256: str | None = None,
                   files: int | None = None, url: str | None = None,
                   upstream: bool = False) -> dict[str, Any]:
    """An ``artifacts[]`` manifest entry for a file on disk."""
    e: dict[str, Any] = {
        "name": path.name, "role": role, "platform": platform, "format": fmt,
        "url": url or path.name, "size": path.stat().st_size, "sha256": file_sha256(path),
        "installed_size": installed_size,
    }
    if upstream:
        e["upstream"] = True
    else:
        e["signature"] = f"{path.name}.minisig"
    if tree_sha256:
        e["tree_sha256"] = tree_sha256
    if files is not None:
        e["files"] = files
    return e


def build_index(manifests: list[dict[str, Any]], *, source: str, version: int,
                expires_days: float = 180, keyset_version: int = 1,
                issued: datetime | None = None, revoked: list[dict[str, Any]] | None = None) -> bytes:
    """Serialise and validate an (unsigned) index document."""
    issued = issued or datetime.now(UTC).replace(microsecond=0)
    doc: dict[str, Any] = {
        "format": INDEX_FORMAT,
        "spec_version": 1,
        "source": source,
        "version": version,
        "issued": _iso(issued),
        "expires": _iso(issued + timedelta(days=expires_days)),
        "keyset_version": keyset_version,
        "components": manifests,
    }
    if revoked:
        doc["revoked"] = revoked
    raw = (json.dumps(doc, indent=1, sort_keys=True) + "\n").encode("utf-8")
    Index.parse(raw)  # validate before anyone signs it
    return raw


def sign_detached(data: bytes, keys: list[KeyPair], comment: str = "") -> bytes:
    """Concatenated minisign signature blocks by each key (test and local builds only)."""
    return "".join(sign(data, k, comment or f"aeroforge-components sha256:"
                        f"{hashlib.sha256(data).hexdigest()}").to_text() for k in keys).encode()


def write_signed(path: Path, data: bytes, keys: list[KeyPair]) -> None:
    """Write ``path`` and ``path.minisig``."""
    path.write_bytes(data)
    Path(f"{path}.minisig").write_bytes(sign_detached(data, keys))
