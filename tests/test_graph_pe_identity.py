"""Windows: a loaded extension is compared with the file on disk by more than its PE header.

The PE header's time stamp has a resolution of one second and the checksum is 0 unless the
linker is asked for one (``/RELEASE``), so two builds of one extension made within the same
second, whose code changed but whose image size did not, have identical headers. The R6-5
scenario (import; rebuild; define the node) must still be uncacheable in the first process
and never serve the old build's result to the next one.
"""

from __future__ import annotations

import os
import struct
from pathlib import Path

import _native_build as native
import _verify_model_r6_helpers as H
import pytest

pytestmark = [
    pytest.mark.skipif(os.name != "nt", reason="PE images: Windows"),
    pytest.mark.skipif(not native.have_cc(), reason="no C compiler"),
]


def _header(path: Path) -> tuple[int, int]:
    """(file offset of the COFF ``TimeDateStamp``, ``SizeOfImage``)."""
    data = path.read_bytes()
    pe = struct.unpack_from("<I", data, 0x3C)[0]
    assert data[pe : pe + 4] == b"PE\0\0"
    return pe + 8, struct.unpack_from("<I", data, pe + 24 + 56)[0]


def _same_second(*paths: Path) -> None:
    """Give every file the same PE time stamp, as two builds in one second have."""
    for p in paths:
        at, _ = _header(p)
        with open(p, "r+b") as f:
            f.seek(at)
            f.write(struct.pack("<I", 0x65000000))


def test_rebuild_with_an_identical_pe_header_is_still_seen(tmp_path):
    ext, nxt, nodes = tmp_path / "ext", tmp_path / "next", tmp_path / "nodes"
    for d in (ext, nxt, nodes):
        d.mkdir()
    old, new = H.build_c(ext, 1.0), H.build_c(nxt, 2.0)
    _same_second(old, new)
    assert _header(old)[1] == _header(new)[1]  # the same image size: identical headers
    assert old.read_bytes() != new.read_bytes()
    H.node_module(nodes, "pe1", "pe1", "import amod", "amod.f()")
    pre = (
        "import amod, _native_build\n"
        f"_native_build.replace({str(new)!r}, {str(old)!r})"  # rebuilt after the import
    )
    store = tmp_path / "results"
    got = [
        H.run_node([nodes, ext], "pe1", "N", store, pre),
        H.run_node([nodes, ext], "pe1", "N", store),
        H.run_node([nodes, ext], "pe1", "N", store),
    ]
    assert got == ["executed 1.0 cw=1", "executed 2.0", "cached 2.0"]
