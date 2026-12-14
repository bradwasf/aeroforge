"""Round-3 verification (R2-S1 variants): raw tar builders and a peak-RSS probe for extract_tar.

``python verify_components_r3_tar.py rss ARCHIVE [MAX_BYTES]`` extracts ARCHIVE with
aeroforge.components.archive.extract_tar (``max_bytes``, default 10**6) in this process and
prints the outcome and peak RSS (MiB). The builders are imported by tests/verify_components_r3_store.py.
"""
from __future__ import annotations

import lzma
import sys
import tempfile
from pathlib import Path


def _hdr(name: str, size: int, typ: bytes) -> bytes:
    h = bytearray(512)
    h[0:100] = name.encode()[:100].ljust(100, b"\0")
    h[100:108] = b"0000644\0"
    h[108:116] = h[116:124] = b"0000000\0"
    h[124:136] = f"{size:011o}\0".encode()
    h[136:148] = b"00000000000\0"
    h[156:157] = typ
    h[257:263], h[263:265] = b"ustar\0", b"00"
    h[148:156] = b" " * 8
    h[148:156] = f"{sum(h):06o}\0 ".encode()
    return bytes(h)


def _pad(b: bytes) -> bytes:
    return b + b"\0" * (-len(b) % 512)


def pax_record(key: str, value: str) -> bytes:
    body = f" {key}={value}\n".encode()
    n = len(body) + 1
    while len(str(n).encode()) + len(body) != n:
        n += 1
    return str(n).encode() + body


def record_of_size(key: str, total: int) -> bytes:
    """One pax record of exactly ``total`` bytes."""
    lo = total - len(key) - 4
    for vlen in range(max(lo - 10, 0), lo + 10):
        r = pax_record(key, "A" * vlen)
        if len(r) == total:
            return r
    raise ValueError(total)


def meta(typ: bytes, data: bytes, name: str = "././@PaxHeader") -> bytes:
    return _hdr(name, len(data), typ) + _pad(data)


def member(name: str, data: bytes = b"x") -> bytes:
    return _hdr(name, len(data), b"0") + _pad(data)


def finish(blocks: list[bytes], path: Path, *, xz: bool = False) -> Path:
    raw = b"".join(blocks) + b"\0" * 1024
    path.write_bytes(lzma.compress(raw, preset=1) if xz else raw)
    return path


def global_bomb(path: Path, members: int, per_member: int = 8, size: int = 1024 * 1024) -> Path:
    """``members`` regular files, each preceded by ``per_member`` pax global headers of ``size``
    bytes with keys never used before (tarfile keeps them all in TarFile.pax_headers)."""
    out, k = [], 0
    for i in range(members):
        for _ in range(per_member):
            out.append(meta(b"g", record_of_size(f"aeroforge.r3.k{k}", size), "pax_global_header"))
            k += 1
        out.append(member(f"f{i}"))
    return finish(out, path, xz=True)


def _rss() -> None:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "python"))
    from aeroforge.components.archive import extract_tar
    from aeroforge.components.errors import ComponentError
    with tempfile.TemporaryDirectory() as d:
        (Path(d) / "x").mkdir()
        try:
            max_bytes = int(sys.argv[3]) if len(sys.argv) > 3 else 10**6
            extract_tar(Path(sys.argv[2]), Path(d) / "x", max_bytes=max_bytes)
            outcome = "extracted"
        except ComponentError as e:
            outcome = f"refused: {e}"
    if sys.platform == "win32":  # no resource module: the process's peak working set
        import psutil

        peak_mib = psutil.Process().memory_info().peak_wset / 2**20
    else:
        import resource

        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        peak_mib = peak / 2**20 if sys.platform == "darwin" else peak / 1024
    print(f"{outcome}\npeak_rss_mib={peak_mib:.1f}")


if __name__ == "__main__" and sys.argv[1:2] == ["rss"]:
    _rss()
