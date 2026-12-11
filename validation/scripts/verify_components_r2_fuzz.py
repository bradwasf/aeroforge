#!/usr/bin/env python3
"""Round-2 structure-aware fuzzer for ``scripts/components/binscan.py`` (independent of the
implementer's ``test_fuzz_4000_mutations_no_crash_no_hang``).

Seeds are real files given on the command line (Mach-O thin and universal, ELF, PE); every thin
Mach-O seed is also wrapped into ``FAT_MAGIC`` and ``FAT_MAGIC_64`` containers here. Each case
applies 1-3 mutations chosen from format-aware mutators (header counts and offsets, load
commands and their string offsets, fat slice tables, ELF program headers, dynamic entries and
version-need chains, PE data directories, sections and import descriptors) and generic ones
(byte flips, truncation at structure boundaries). Every case runs in a worker process with a
per-case wall-clock limit (``SIGALRM``); outcomes: parsed, not native, ValueError, *other
exception* (a defect: only ValueError may escape), *timeout* (a defect: hang).

Usage::

    uv run python -I validation/scripts/verify_components_r2_fuzz.py --cases 20000 --seed 1 \
        --out FILE --crash-dir DIR SEED_FILE...
"""

from __future__ import annotations

import argparse
import collections
import json
import multiprocessing as mp
import os
import random
import signal
import struct
import sys
import tempfile
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "components"))

I32 = [
    0,
    1,
    2,
    7,
    8,
    0x7F,
    0x80,
    0xFF,
    0x100,
    0x7FFF,
    0x8000,
    0xFFFF,
    0x10000,
    0x7FFFFFFF,
    0x80000000,
    0xFFFFFFFF,
    0xFFFFFFF0,
]
I64 = [*I32, (1 << 63) - 1, 1 << 63, (1 << 64) - 1, (1 << 64) - 512]
I16 = [0, 1, 2, 0x7F, 0x80, 0xFF, 0x7FFF, 0x8000, 0xFFFF, 0xFFFE]


def _val(rnd: random.Random, width: int, n: int, cur: int) -> int:
    pool = {2: I16, 4: I32, 8: I64}[width]
    mask = (1 << (8 * width)) - 1
    c = rnd.random()
    if c < 0.5:
        v = rnd.choice(pool)
    elif c < 0.7:
        v = rnd.choice([n, n - 1, n + 1, n // 2, n - 8, n + 512])
    elif c < 0.85:
        v = cur + rnd.choice([-8, -4, -1, 1, 4, 8, 16, 0x1000])
    else:
        v = rnd.getrandbits(8 * width)
    return v & mask


def _put(b: bytearray, off: int, width: int, v: int, e: str = "<") -> None:
    if 0 <= off <= len(b) - width:
        b[off : off + width] = v.to_bytes(width, "little" if e == "<" else "big")


def _get(b: bytes | bytearray, off: int, width: int, e: str = "<") -> int:
    if 0 <= off <= len(b) - width:
        return int.from_bytes(b[off : off + width], "little" if e == "<" else "big")
    return 0


# ---- Mach-O ------------------------------------------------------------------------------
def _macho_fields(b: bytes, base: int = 0) -> list[tuple[int, int]]:
    """(offset, width) of interesting fields of a thin Mach-O at ``base``."""
    out = [(base + 4, 4), (base + 16, 4), (base + 20, 4)]  # cputype, ncmds, sizeofcmds
    ncmds, size = _get(b, base + 16, 4), _get(b, base + 20, 4)
    off, end = base + 32, base + 32 + size
    for _ in range(min(ncmds, 512)):
        if off + 8 > min(end, len(b)):
            break
        cmd, csz = _get(b, off, 4), _get(b, off + 4, 4)
        out += [(off, 4), (off + 4, 4)]
        if cmd & 0x7FFFFFFF in (0xC, 0xD, 0x18, 0x1F, 0x20, 0x23, 0x1C, 0xE, 0x27, 0x32, 0x24):
            out.append((off + 8, 4))  # name offset / platform / version
            out.append((off + 12, 4))
        if csz < 8:
            break
        off += csz
    return out


def _fat(slices: list[bytes], fat64: bool) -> bytes:
    hdr = struct.pack(">II", 0xCAFEBABF if fat64 else 0xCAFEBABE, len(slices))
    off, ents, body = 0x4000, b"", b""
    for s in slices:
        cpu, sub = struct.unpack_from("<ii", s, 4)
        if fat64:
            ents += struct.pack(">iiQQII", cpu, sub, off + len(body), len(s), 14, 0)
        else:
            ents += struct.pack(">iiIII", cpu, sub, off + len(body), len(s), 14)
        body += s.ljust((len(s) + 0x3FFF) // 0x4000 * 0x4000, b"\0")
    return (hdr + ents).ljust(off, b"\0") + body


def mutate_macho(rnd: random.Random, b: bytearray) -> str:
    if b[:4] in (b"\xca\xfe\xba\xbe", b"\xca\xfe\xba\xbf"):
        fat64 = b[3] == 0xBF
        n = _get(b, 4, 4, ">")
        es = 32 if fat64 else 20
        c = rnd.random()
        if c < 0.25:
            _put(b, 4, 4, _val(rnd, 4, len(b), n), ">")
            return "fat.nfat_arch"
        if c < 0.7 and n:
            i = rnd.randrange(min(n, 8))
            base = 8 + es * i
            fld = rnd.choice(["cpu", "off", "size"])
            if fld == "cpu":
                _put(b, base, 4, _val(rnd, 4, len(b), _get(b, base, 4, ">")), ">")
            else:
                w = 8 if fat64 else 4
                o = base + 8 + (0 if fld == "off" else w)
                _put(b, o, w, _val(rnd, w, len(b), _get(b, o, w, ">")), ">")
            return f"fat.slice.{fld}"
        # mutate inside a slice
        if n:
            i = rnd.randrange(min(n, 8))
            base = 8 + es * i
            so = _get(b, base + 8, 8 if fat64 else 4, ">")
            fields = _macho_fields(b, so) if so < len(b) else []
            if fields:
                o, w = rnd.choice(fields)
                _put(b, o, w, _val(rnd, w, len(b), _get(b, o, w)))
                return "fat.inner"
        return "fat.noop"
    fields = _macho_fields(b)
    c = rnd.random()
    if c < 0.75 and fields:
        o, w = rnd.choice(fields)
        _put(b, o, w, _val(rnd, w, len(b), _get(b, o, w)))
        return "macho.field"
    if c < 0.85:
        # remove the NUL of a load-command string
        idx = b.find(b"/usr/lib/", 0, min(len(b), 0x8000))
        if idx > 0:
            z = b.find(b"\0", idx)
            if z > 0:
                b[z] = 0x41
                return "macho.unterminated"
    del b[rnd.randrange(32, max(33, min(len(b), 0x4000))) :]
    return "macho.truncate"


# ---- ELF ---------------------------------------------------------------------------------
def _elf_layout(b: bytes) -> dict:
    is64, e = b[4] == 2, "<" if b[5] == 1 else ">"
    L: dict = {"is64": is64, "e": e, "fields": []}
    if is64:
        L["fields"] += [(32, 8), (40, 8), (54, 2), (56, 2), (58, 2), (60, 2), (62, 2), (18, 2)]
        phoff, phent, phnum = _get(b, 32, 8, e), _get(b, 54, 2, e), _get(b, 56, 2, e)
        phs = []
        for i in range(min(phnum, 64)):
            o = phoff + i * phent
            if o + 56 > len(b):
                break
            t, off, va, fsz = (
                _get(b, o, 4, e),
                _get(b, o + 8, 8, e),
                _get(b, o + 16, 8, e),
                _get(b, o + 32, 8, e),
            )
            phs.append((o, t, off, va, fsz))
            L["fields"] += [(o, 4), (o + 8, 8), (o + 16, 8), (o + 32, 8)]
        L["phs"] = phs
        loads = [p for p in phs if p[1] == 1]

        def v2o(va: int) -> int | None:
            for _, _, off, v, fsz in loads:
                if v <= va < v + fsz:
                    return off + va - v
            return None

        dyn = [p for p in phs if p[1] == 2]
        tags: dict[int, int] = {}
        if dyn:
            o0, sz = dyn[0][2], dyn[0][4]
            for i in range(min(sz // 16, 256)):
                o = o0 + 16 * i
                if o + 16 > len(b):
                    break
                tag, val = _get(b, o, 8, e), _get(b, o + 8, 8, e)
                L["fields"] += [(o, 8), (o + 8, 8)]
                tags.setdefault(tag, val)
                if tag == 0:
                    break
        vn = v2o(tags[0x6FFFFFFE]) if 0x6FFFFFFE in tags else None
        if vn is not None:
            o = vn
            for _ in range(32):
                if o + 16 > len(b):
                    break
                L["fields"] += [(o + 2, 2), (o + 8, 4), (o + 12, 4)]  # vn_cnt, vn_aux, vn_next
                a = o + _get(b, o + 8, 4, e)
                for _ in range(8):
                    if a + 16 > len(b):
                        break
                    L["fields"] += [(a + 8, 4), (a + 12, 4)]  # vna_name, vna_next
                    nx = _get(b, a + 12, 4, e)
                    if not nx:
                        break
                    a += nx
                nx = _get(b, o + 12, 4, e)
                if not nx:
                    break
                o += nx
    return L


def mutate_elf(rnd: random.Random, b: bytearray) -> str:
    L = _elf_layout(bytes(b))
    c = rnd.random()
    if c < 0.08:
        _put(b, 60, 2, 0, L["e"])  # e_shnum = 0 (section headers stripped)
        _put(b, 40, 8, 0, L["e"])
        return "elf.strip_sections"
    if c < 0.12:
        b[rnd.choice([4, 5])] = rnd.choice([0, 1, 2, 3, 0xFF])
        return "elf.ident"
    if c < 0.9 and L["fields"]:
        o, w = rnd.choice(L["fields"])
        _put(b, o, w, _val(rnd, w, len(b), _get(b, o, w, L["e"])), L["e"])
        return "elf.field"
    cut = rnd.choice([p[2] + rnd.randrange(-16, 64) for p in (L.get("phs") or [(0, 0, 64, 0, 0)])])
    del b[max(52, cut) :]
    return "elf.truncate"


# ---- PE ----------------------------------------------------------------------------------
def mutate_pe(rnd: random.Random, b: bytearray) -> str:
    lf = _get(b, 0x3C, 4)
    fields = [(0x3C, 4), (lf + 6, 2), (lf + 20, 2)]
    opt = lf + 24
    magic = _get(b, opt, 2)
    nrva_off = opt + (92 if magic == 0x10B else 108)
    dd = nrva_off + 4
    fields += [
        (opt, 2),
        (nrva_off, 4),
        (dd + 8, 4),
        (dd + 12, 4),
        (dd + 8 * 13, 4),
        (dd + 8 * 13 + 4, 4),
    ]
    nsec, optsize = _get(b, lf + 6, 2), _get(b, lf + 20, 2)
    secs = []
    for i in range(min(nsec, 32)):
        o = opt + optsize + 40 * i
        fields += [(o + 8, 4), (o + 12, 4), (o + 16, 4), (o + 20, 4)]
        secs.append(
            (_get(b, o + 12, 4), max(_get(b, o + 8, 4), _get(b, o + 16, 4)), _get(b, o + 20, 4))
        )
    imp = _get(b, dd + 8, 4)
    for va, vs, raw in secs:
        if va <= imp < va + vs:
            o = raw + imp - va
            for i in range(16):
                if o + 20 * i + 20 > len(b) or b[o + 20 * i : o + 20 * i + 20] == b"\0" * 20:
                    break
                fields.append((o + 20 * i + 12, 4))  # Name RVA
    c = rnd.random()
    if c < 0.85:
        o, w = rnd.choice(fields)
        _put(b, o, w, _val(rnd, w, len(b), _get(b, o, w)))
        return "pe.field"
    del b[rnd.randrange(0x40, max(0x41, len(b))) :]
    return "pe.truncate"


def mutate_generic(rnd: random.Random, b: bytearray) -> str:
    for _ in range(rnd.randint(1, 8)):
        if b:
            b[rnd.randrange(len(b))] = rnd.getrandbits(8)
    return "generic.flip"


def mutate(rnd: random.Random, seed: bytes) -> tuple[bytes, list[str]]:
    b = bytearray(seed)
    ops = []
    for _ in range(rnd.randint(1, 3)):
        if rnd.random() < 0.15:
            ops.append(mutate_generic(rnd, b))
        elif b[:4] == b"\x7fELF" and len(b) > 64:
            ops.append(mutate_elf(rnd, b))
        elif b[:2] == b"MZ":
            ops.append(mutate_pe(rnd, b))
        elif b[:4] in (b"\xca\xfe\xba\xbe", b"\xca\xfe\xba\xbf", b"\xcf\xfa\xed\xfe"):
            ops.append(mutate_macho(rnd, b))
        else:
            ops.append(mutate_generic(rnd, b))
    return bytes(b), ops


# ---- worker ------------------------------------------------------------------------------
class _Timeout(BaseException):
    pass


def _alarm(*_: object) -> None:
    raise _Timeout


_TMP: Path | None = None


def _init() -> None:
    global _TMP
    _TMP = Path(tempfile.mkdtemp(prefix="binscan-fuzz-"))
    signal.signal(signal.SIGALRM, _alarm)


def run_case(job: tuple[int, bytes, float, bool]) -> tuple[int, str, str, float]:
    import binscan

    i, data, limit, via_scan = job
    assert _TMP is not None
    d = _TMP / f"t{os.getpid()}"
    d.mkdir(exist_ok=True)
    f = d / "bin"
    f.write_bytes(data)
    t0 = time.monotonic()
    signal.setitimer(signal.ITIMER_REAL, limit)
    try:
        if via_scan:
            binscan.scan(
                d,
                {"os": "linux", "arch": "aarch64", "libc": "glibc", "libc_min": "2.17"},
                notices=True,
            )
            outcome, detail = "scanned", ""
        else:
            r = binscan.read_binary(f, "bin")
            outcome, detail = ("parsed" if r else "not-native"), ""
    except _Timeout:
        outcome, detail = "TIMEOUT", ""
    except ValueError as e:
        outcome, detail = "ValueError", str(e)[:120]
    except Exception as e:
        outcome, detail = f"OTHER:{type(e).__name__}", traceback.format_exc()[-600:]
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
    return i, outcome, detail, time.monotonic() - t0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("seeds", nargs="+", type=Path)
    ap.add_argument("--cases", type=int, default=20000)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--timeout", type=float, default=5.0)
    ap.add_argument("--jobs", type=int, default=8)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--crash-dir", type=Path, required=True)
    a = ap.parse_args()
    seeds: dict[str, bytes] = {}
    for p in a.seeds:
        data = p.read_bytes()
        seeds[p.name] = data
        if data[:4] == b"\xcf\xfa\xed\xfe":
            seeds[p.name + "+FAT"] = _fat([data], False)
            seeds[p.name + "+FAT64"] = _fat([data], True)
    rnd = random.Random(a.seed)
    names = sorted(seeds)
    jobs, meta = [], {}
    for i in range(a.cases):
        name = rnd.choice(names)
        data, ops = mutate(rnd, seeds[name])
        jobs.append((i, data, a.timeout, rnd.random() < 0.1))
        meta[i] = (name, ops)
    a.crash_dir.mkdir(parents=True, exist_ok=True)
    outcomes: collections.Counter[str] = collections.Counter()
    per_seed: dict[str, collections.Counter[str]] = collections.defaultdict(collections.Counter)
    findings, slowest = [], (0.0, -1)
    t0 = time.monotonic()
    with mp.get_context("fork").Pool(a.jobs, initializer=_init) as pool:
        for i, outcome, detail, dt in pool.imap_unordered(run_case, jobs, chunksize=16):
            outcomes[outcome] += 1
            per_seed[meta[i][0]][outcome] += 1
            slowest = max(slowest, (dt, i))
            if outcome == "TIMEOUT" or outcome.startswith("OTHER"):
                (a.crash_dir / f"case-{i}.bin").write_bytes(jobs[i][1])
                findings.append(
                    {
                        "case": i,
                        "seed": meta[i][0],
                        "ops": meta[i][1],
                        "outcome": outcome,
                        "detail": detail,
                    }
                )
    summary = {
        "cases": a.cases,
        "seed": a.seed,
        "timeout_s": a.timeout,
        "seconds": round(time.monotonic() - t0, 1),
        "outcomes": dict(outcomes),
        "per_seed": {k: dict(v) for k, v in per_seed.items()},
        "slowest_case_s": round(slowest[0], 3),
        "slowest_case": slowest[1],
        "findings": findings[:50],
        "n_findings": len(findings),
    }
    a.out.write_text(json.dumps(summary, indent=1) + "\n")
    print(
        json.dumps(
            {
                k: summary[k]
                for k in ("cases", "seconds", "outcomes", "slowest_case_s", "n_findings")
            }
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
