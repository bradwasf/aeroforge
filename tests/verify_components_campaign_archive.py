"""Component archives against the tar/xz specifications and an independent tar implementation.

References (design §5.4, §10):
- POSIX.1-2017 (IEEE Std 1003.1-2017), ``pax`` utility, "ustar Interchange Format" and "pax
  Interchange Format": 512-byte headers, magic ``ustar\\0`` version ``00``, octal fields,
  checksum = sum of the header bytes with the checksum field taken as eight spaces, extended
  header records ``"<len> <key>=<value>\\n"``, end of archive = two zero blocks.
- The .xz File Format 1.0.4 (Tukaani project): stream header magic ``FD 37 7A 58 5A 00``,
  stream footer magic ``YZ``.
- Independent implementations: libarchive's ``bsdtar`` and the ``xz`` utility (XZ Utils).

``publish.make_tar_xz`` output is decoded by ``xz`` and read by a header parser written here
from the POSIX text and by ``bsdtar``; ``archive.extract_tar`` reads archives that ``bsdtar``
wrote. All comparisons are exact.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import unicodedata
from pathlib import Path

import pytest

from aeroforge.components import archive, publish
from aeroforge.components.errors import UnsafeArchiveError

BSDTAR = shutil.which("bsdtar")
XZ = shutil.which("xz")
needs_tools = pytest.mark.skipif(not (BSDTAR and XZ), reason="needs bsdtar (libarchive) and xz")
# macOS bsdtar stores extended attributes as AppleDouble ``._name`` members unless told not to
NO_META = ["--no-mac-metadata", "--no-xattrs"] if sys.platform == "darwin" else []

LONG_DIR = "d" * 60
LONG_FILE = "f" * 80  # LONG_DIR/LONG_FILE is 141 bytes: needs ustar prefix or a pax/GNU name


def _tree(root: Path, *, very_long: bool = False) -> dict[str, bytes]:
    files = {
        "bin/solver": b"#!/bin/sh\necho solver\n",
        "share/data.txt": b"x" * 5000 + b"\n",
        "share/empty.dat": b"",
        "licences/NOTICE.txt": "Notice éè — UTF-8\n".encode(),
        f"{LONG_DIR}/{LONG_FILE}": os.urandom(1500),
        "share/café.txt": b"accented name\n",
    }
    if very_long:
        files[f"{'a' * 150}/{'b' * 150}"] = b"over 255 bytes of path\n"
    for rel, data in files.items():
        p = root.joinpath(*rel.split("/"))
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
    os.chmod(root / "bin" / "solver", 0o775)
    os.chmod(root / "share" / "data.txt", 0o600)
    return files


def _expected_digest(files: dict[str, bytes]) -> str:
    """Tree digest as ``archive.tree_digest`` documents it, computed here from the bytes."""
    h = hashlib.sha256()
    for rel in sorted(files):
        h.update(f"{rel}\0{len(files[rel])}\0{hashlib.sha256(files[rel]).hexdigest()}\n".encode())
    return h.hexdigest()


def _octal(field: bytes) -> int:
    s = field.rstrip(b"\0 ").strip()
    return int(s, 8) if s else 0


def parse_tar(raw: bytes) -> list[dict]:
    """Minimal POSIX ustar/pax reader (regular files and pax ``x`` headers only)."""
    assert len(raw) % 512 == 0
    out, i, pending = [], 0, {}
    while True:
        hdr = raw[i:i + 512]
        assert len(hdr) == 512, "archive ends without two zero blocks"
        if hdr == bytes(512):
            assert raw[i + 512:i + 1024] == bytes(512), "end of archive needs two zero blocks"
            assert not any(raw[i + 1024:]), "only zero padding after the end of archive"
            break
        assert hdr[257:263] == b"ustar\0" and hdr[263:265] == b"00", hdr[257:265]
        chk = sum(hdr[:148]) + 8 * 0x20 + sum(hdr[156:])
        assert chk == _octal(hdr[148:156]), "header checksum"
        size = _octal(hdr[124:136])
        data = raw[i + 512:i + 512 + size]
        i += 512 + (size + 511) // 512 * 512
        flag = hdr[156:157]
        if flag == b"x":
            pos = 0
            while pos < len(data):
                sp = data.index(b" ", pos)
                n = int(data[pos:sp])
                key, _, val = data[sp + 1:pos + n - 1].partition(b"=")
                assert data[pos + n - 1:pos + n] == b"\n"
                pending[key.decode()] = val.decode("utf-8")
                pos += n
            continue
        assert flag in (b"0", b"\0"), f"unexpected type {flag!r}"
        name = hdr[0:100].rstrip(b"\0").decode("utf-8")
        prefix = hdr[345:500].rstrip(b"\0").decode("utf-8")
        if prefix:
            name = f"{prefix}/{name}"
        name = pending.pop("path", name)
        out.append({"name": name, "mode": _octal(hdr[100:108]), "uid": _octal(hdr[108:116]),
                    "gid": _octal(hdr[116:124]), "mtime": _octal(hdr[136:148]),
                    "uname": hdr[265:297].rstrip(b"\0"), "data": data, "pax": dict(pending)})
        pending = {}
    return out


@needs_tools
def test_b8_make_tar_xz_follows_the_xz_and_pax_formats(tmp_path):
    src = tmp_path / "src"
    files = _tree(src, very_long=True)
    out = tmp_path / "a.tar.xz"
    facts = publish.make_tar_xz(src, out)
    blob = out.read_bytes()
    # xz container (format 1.0.4): header magic and footer magic; the xz tool's own check
    assert blob[:6] == bytes.fromhex("fd377a585a00") and blob[-2:] == b"YZ"
    subprocess.run([XZ, "-t", str(out)], check=True)
    raw = subprocess.run([XZ, "-dc", str(out)], check=True, capture_output=True).stdout
    members = parse_tar(raw)
    assert [m["name"] for m in members] == sorted(files)  # sorted, files only
    for m in members:
        assert m["data"] == files[m["name"]]
        assert m["mtime"] == 0 and m["uid"] == 0 and m["gid"] == 0 and m["uname"] == b""
        assert m["mode"] == (0o755 if m["name"] == "bin/solver" else 0o644)
    # independent facts
    assert facts["sha256"] == hashlib.sha256(blob).hexdigest() and facts["size"] == len(blob)
    assert facts["installed_size"] == sum(len(d) for d in files.values())
    assert facts["files"] == len(files)
    assert facts["tree_sha256"] == _expected_digest(files)
    # libarchive reads it to the same bytes
    dest = tmp_path / "bsd"
    dest.mkdir()
    subprocess.run([BSDTAR, "-xf", str(out), "-C", str(dest)], check=True)
    got = {unicodedata.normalize("NFC", p.relative_to(dest).as_posix()): p.read_bytes()
           for p in dest.rglob("*") if p.is_file()}  # macOS bsdtar writes names as NFD
    assert got == files
    # deterministic: a second build is byte-identical
    out2 = tmp_path / "b.tar.xz"
    publish.make_tar_xz(src, out2)
    assert out2.read_bytes() == blob


FORMATS = [("ustar", ""), ("pax", ""), ("gnutar", ""), ("pax", "-z"), ("pax", "-j"),
           ("gnutar", "-J"), ("ustar", "-J")]


@needs_tools
@pytest.mark.parametrize(("fmt", "comp"), FORMATS, ids=[f"{f}{c}" for f, c in FORMATS])
def test_b9_extract_tar_reads_archives_written_by_libarchive(tmp_path, fmt, comp):
    src = tmp_path / "src"
    files = _tree(src, very_long=fmt != "ustar")
    arc = tmp_path / "a.tar"
    cmd = [BSDTAR, *NO_META, "--format", fmt, "-cf", str(arc), "-C", str(src)]
    if comp:
        cmd.insert(1, comp)
    subprocess.run([*cmd, *sorted(os.listdir(src))], check=True)
    dest = tmp_path / "dest"
    dest.mkdir()
    extracted = archive.extract_tar(arc, dest, max_bytes=sum(len(d) for d in files.values()))
    assert sorted(extracted) == sorted(files)
    got = {p.relative_to(dest).as_posix(): p.read_bytes() for p in dest.rglob("*") if p.is_file()}
    assert got == files
    assert archive.tree_digest(archive.tree_listing(dest)) == _expected_digest(files)
    if os.name != "nt":  # §5.4: modes reduced to 0755 / 0644
        assert (dest / "bin" / "solver").stat().st_mode & 0o7777 == 0o755
        assert (dest / "share" / "data.txt").stat().st_mode & 0o7777 == 0o644
    # E2: the signed installed size is a hard cap
    dest2 = tmp_path / "dest2"
    dest2.mkdir()
    with pytest.raises(UnsafeArchiveError):
        archive.extract_tar(arc, dest2, max_bytes=sum(len(d) for d in files.values()) - 1)


def _outside(tmp_path: Path) -> set[str]:
    return {p.name for p in tmp_path.iterdir()}


@needs_tools
@pytest.mark.parametrize("case", ["absolute", "dotdot", "symlink", "hardlink", "fifo"])
def test_b10_unsafe_archives_written_by_libarchive_are_refused(tmp_path, case):
    work = tmp_path / "work"
    (work / "src").mkdir(parents=True)
    victim = work / "victim.txt"
    victim.write_bytes(b"outside\n")
    arc = work / "bad.tar"
    s = work / "src"
    (s / "ok.txt").write_bytes(b"ok\n")
    if case == "absolute":
        subprocess.run([BSDTAR, *NO_META, "-P", "-cf", str(arc), str(victim)], check=True)
    elif case == "dotdot":
        subprocess.run([BSDTAR, *NO_META, "-cf", str(arc), "-C", str(s), "-s", ",^ok.txt$,../escaped.txt,",
                        "ok.txt"], check=True)
    elif case == "symlink":
        os.symlink(victim, s / "link")
        subprocess.run([BSDTAR, *NO_META, "-cf", str(arc), "-C", str(s), "ok.txt", "link"], check=True)
    elif case == "hardlink":
        os.link(s / "ok.txt", s / "hard.txt")
        subprocess.run([BSDTAR, *NO_META, "-cf", str(arc), "-C", str(s), "ok.txt", "hard.txt"], check=True)
    else:
        os.mkfifo(s / "pipe")
        subprocess.run([BSDTAR, *NO_META, "-cf", str(arc), "-C", str(s), "ok.txt", "pipe"], check=True)
    listing = subprocess.run([BSDTAR, "-tvf", str(arc)], check=True, capture_output=True,
                             text=True).stdout
    hostile = {"absolute": str(victim), "dotdot": "../escaped.txt", "symlink": "link ->",
               "hardlink": "hard.txt link to ok.txt", "fifo": "pipe"}[case]
    assert hostile in listing, listing  # the archive really holds the hostile member
    dest = work / "dest"
    dest.mkdir()
    before = _outside(work)
    with pytest.raises(UnsafeArchiveError):
        archive.extract_tar(arc, dest, max_bytes=1 << 20)
    assert _outside(work) == before
    assert victim.read_bytes() == b"outside\n"
    assert not any(p.is_symlink() for p in dest.rglob("*"))
