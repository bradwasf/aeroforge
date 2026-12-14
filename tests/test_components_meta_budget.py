"""Issue #106 O4: the pax and GNU long-name metadata of one archive is bounded by the archive's
signed size (``max_bytes``) plus ``MAX_META_BYTES``, not only by the number of members. Each
header counts as ``tarfile`` reads it: its 512-byte header block plus its padded content."""

from __future__ import annotations

from pathlib import Path

import pytest
from verify_components_r2_store import _hdr, _pad, _pax_record

from aeroforge.components.archive import MAX_META_BYTES, extract_tar
from aeroforge.components.errors import UnsafeArchiveError

# (members, metadata bytes per member): each header alone is far below MAX_META_BYTES; GNU long
# names must also be extractable paths (below PATH_MAX, segments below NAME_MAX), so more of them
SHAPE = {"pax": (8, 256 * 1024), "global": (8, 256 * 1024), "gnu": (1600, 700)}


def _archive(kind: str) -> tuple[bytes, int, int]:
    """One-byte members, each preceded by a metadata header of ``kind``: (tar, members,
    metadata bytes as read: header blocks and padded contents)."""
    count, per = SHAPE[kind]
    out, meta = b"", 0
    for i in range(count):
        name = f"m{i:04d}"
        if kind in ("pax", "global"):
            rec = _pax_record("comment", "A" * (per - 20))
            out += _hdr("././@PaxHeader", len(rec), b"x" if kind == "pax" else b"g") + _pad(rec)
            meta += 512 + len(_pad(rec))
        else:  # the member's real name, in a GNU long-name header (NUL-terminated)
            seg = "/".join(["d" * 99] * 7)  # 699 characters, seven 99-character segments
            long = (f"{name}/{seg}")[: per - 1]
            data = long.encode() + b"\0"
            out += _hdr("././@LongLink", len(data), b"L") + _pad(data)
            meta += 512 + len(_pad(data))
            name = long[:99]
        out += _hdr(name, 1) + _pad(b"x")
    return out + b"\0" * 1024, count, meta


def _extract(tmp: Path, raw: bytes, max_bytes: int) -> list[str]:
    tmp.mkdir(exist_ok=True)
    p = tmp / "a.tar"
    p.write_bytes(raw)
    d = tmp / "x"
    d.mkdir()
    return extract_tar(p, d, max_bytes=max_bytes)


@pytest.mark.parametrize("kind", sorted(SHAPE))
def test_metadata_beyond_the_signed_size_plus_the_margin_is_refused(tmp_path: Path, kind: str):
    raw, count, meta = _archive(kind)
    assert meta > MAX_META_BYTES + count  # each header alone is acceptable, all of them are not
    with pytest.raises(UnsafeArchiveError, match="metadata headers exceed their budget"):
        _extract(tmp_path, raw, count)  # the signed size: one byte per member


@pytest.mark.parametrize("kind", sorted(SHAPE))
def test_the_budget_is_the_signed_size_plus_the_margin_exactly(tmp_path: Path, kind: str):
    raw, count, meta = _archive(kind)
    assert len(_extract(tmp_path / "ok", raw, meta - MAX_META_BYTES)) == count
    with pytest.raises(UnsafeArchiveError, match="budget"):
        _extract(tmp_path / "over", raw, meta - MAX_META_BYTES - 1)


def test_each_archive_gets_its_own_budget(tmp_path: Path):
    raw, count, meta = _archive("pax")
    for i in range(3):  # what one extraction used up is not carried into the next
        assert len(_extract(tmp_path / str(i), raw, meta - MAX_META_BYTES)) == count


def test_tiny_headers_count_their_blocks(tmp_path: Path):
    """Many pax headers with a few bytes each: their stated sizes add up to almost nothing, but
    each costs tarfile a header block and a content block. Counted as read, they exceed the
    budget; counted by stated size only, they would pass."""
    count = 2100
    rec = _pax_record("comment", "x")
    raw = b"".join(_hdr("././@PaxHeader", len(rec), b"x") + _pad(rec) + _hdr(f"m{i:04d}", 1)
                   + _pad(b"x") for i in range(count)) + b"\0" * 1024
    assert count * len(rec) < MAX_META_BYTES < count * 1024  # stated: tiny; as read: too much
    with pytest.raises(UnsafeArchiveError, match="metadata headers exceed their budget"):
        _extract(tmp_path, raw, count)
