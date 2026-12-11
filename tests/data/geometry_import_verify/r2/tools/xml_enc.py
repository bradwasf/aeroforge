"""Round-2 XML encoding probe (verifier's own, E15 / GI-V17; verify/geometry-import-r2).

Each of the three XML formats (XFLR5, CPACS, OpenVSP; the round-1 fixtures as base text) is
written with a hostile or unusual encoding declaration / byte order mark and imported in a
child process. Criterion (pre-registered, §R2.1 E15): success or a GeometryImportError
subclass, ≤ 5 s.

Usage: ``python -I xml_enc.py <outdir>`` → ``<outdir>/xml_enc.jsonl`` and a summary.
"""

from __future__ import annotations

import codecs
import json
import subprocess
import sys
import time
from pathlib import Path

V = Path(__file__).resolve().parents[2]  # tests/data/geometry_import_verify
FORMATS = {
    "xflr5": (V / "xflr5" / "verify.xml", "p.xml", {"format": "xflr5"}),
    "cpacs": (V / "cpacs" / "verify.xml", "c.xml", {"format": "cpacs"}),
    "vsp3": (V / "vsp3" / "verify.vsp3", "v.vsp3", {"units": "ft"}),
}


def _body(fmt: str) -> str:
    t = FORMATS[fmt][0].read_text(encoding="utf-8")
    if t.startswith("<?xml"):
        t = t.split("?>", 1)[1].lstrip()
    return t


def _decl(enc: str | None) -> str:
    return '<?xml version="1.0"?>\n' if enc is None else f'<?xml version="1.0" encoding="{enc}"?>\n'


def variants(fmt: str) -> dict[str, bytes]:
    body = _body(fmt)
    # a non-ASCII character inside a name element, so decoding matters
    accented = body.replace("<Name>", "<Name>é", 1).replace("<name>", "<name>é", 1)
    v: dict[str, bytes] = {}
    for enc in ("UTF-1", "x-unknown", "", "cp500", "utf-32", "UTF-16", "utf-7", "rot13", "base64",
                "hex", "zlib", "idna", "punycode", "mbcs", "unicode_escape", "utf-8-sig",
                "x" * 10_000, "utfé8", "UTF-8\u0000"):  # fmt: skip
        try:
            v[f"decl={enc[:24]!r}_in_utf8"] = (_decl(enc) + body).encode("utf-8")
        except UnicodeEncodeError:
            pass
    v["latin1_decl_high_bytes"] = (_decl("ISO-8859-1") + accented).encode("latin-1", "replace")
    v["latin1_decl_utf8_bytes"] = (_decl("ISO-8859-1") + accented).encode("utf-8")
    v["utf8_decl_latin1_bytes"] = (_decl("UTF-8") + accented).encode("latin-1", "replace")
    v["cp500_real"] = (_decl("cp500") + body).encode("cp500")
    v["utf16_real"] = (_decl("UTF-16") + accented).encode("utf-16")
    v["utf16le_nobom_decl_utf16"] = (_decl("UTF-16") + accented).encode("utf-16-le")
    v["utf32_real"] = (_decl("UTF-32") + accented).encode("utf-32")
    v["bom_utf8_decl_utf16"] = codecs.BOM_UTF8 + (_decl("UTF-16") + accented).encode("utf-8")
    v["bom_utf16_decl_utf8"] = codecs.BOM_UTF16_LE + (_decl("UTF-8") + accented).encode("utf-16-le")
    v["bom_utf16be_content_le"] = codecs.BOM_UTF16_BE + (_decl("UTF-16") + accented).encode(
        "utf-16-le"
    )
    v["bom_utf32_decl_utf8"] = codecs.BOM_UTF32_LE + (_decl("UTF-8") + accented).encode("utf-32-le")
    v["bom_utf8_twice"] = codecs.BOM_UTF8 * 2 + (_decl("UTF-8") + body).encode("utf-8")
    v["no_decl_latin1_bytes"] = accented.encode("latin-1", "replace")
    v["invalid_utf8_seq"] = (_decl("UTF-8") + body).encode("utf-8").replace(b"<", b"\xc3<", 3)
    v["overlong_utf8"] = (
        (_decl("UTF-8") + body)
        .encode("utf-8")
        .replace(b"<Name>", b"<Name>\xc0\xaf", 1)
        .replace(b"<name>", b"<name>\xc0\xaf", 1)
    )
    v["surrogate_utf8"] = (
        (_decl("UTF-8") + body)
        .encode("utf-8")
        .replace(b"<Name>", b"<Name>\xed\xa0\x80", 1)
        .replace(b"<name>", b"<name>\xed\xa0\x80", 1)
    )
    v["nul_in_text"] = (
        (_decl("UTF-8") + body)
        .encode("utf-8")
        .replace(b"<Name>", b"<Name>\x00", 1)
        .replace(b"<name>", b"<name>\x00", 1)
    )
    v["decl_single_quotes_unknown"] = ("<?xml version='1.0' encoding='klingon'?>\n" + body).encode()
    v["decl_version_2"] = ('<?xml version="2.0" encoding="UTF-8"?>\n' + body).encode()
    v["decl_after_ws"] = (" \n" + _decl("UTF-1") + body).encode()
    return v


PROBE = r"""
import json, sys, time
from aeroforge.io import GeometryImportError, import_geometry
path, kw = sys.argv[1], json.loads(sys.argv[2])
t0 = time.perf_counter()
try:
    import_geometry(path, **kw); out = {"outcome": "ok", "exc": "", "msg": ""}
except GeometryImportError as e:
    out = {"outcome": "typed", "exc": type(e).__name__, "msg": str(e)[:200]}
except BaseException as e:
    out = {"outcome": "untyped", "exc": type(e).__name__, "msg": str(e)[:200]}
out["s"] = time.perf_counter() - t0
print(json.dumps(out))
"""


def run(path: Path, kw: dict, timeout: float = 20.0) -> dict:
    try:
        p = subprocess.run([sys.executable, "-I", "-c", PROBE, str(path), json.dumps(kw)],
                           capture_output=True, text=True, timeout=timeout, cwd=path.parent)  # fmt: skip
    except subprocess.TimeoutExpired:
        return {"outcome": "timeout", "s": timeout}
    lines = [s for s in p.stdout.splitlines() if s.startswith("{")]
    return (
        json.loads(lines[-1])
        if lines
        else {"outcome": "crash", "exc": f"exit {p.returncode}", "msg": p.stderr[-200:], "s": 0}
    )


def main(out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    rows = []
    for fmt, (_, name, kw) in FORMATS.items():
        for case, data in variants(fmt).items():
            d = out / "work" / fmt
            d.mkdir(parents=True, exist_ok=True)
            p = d / name
            p.write_bytes(data)
            if fmt == "xflr5":
                (d / "vfoil.dat").write_bytes((V / "xflr5" / "vfoil.dat").read_bytes())
            if fmt == "vsp3":
                (d / "vfoil.dat").write_bytes((V / "vsp3" / "vfoil.dat").read_bytes())
            r = run(p, kw)
            r.update({"fmt": fmt, "case": case})
            r["verdict"] = "pass" if r["outcome"] in ("ok", "typed") and r["s"] <= 5.0 else "FAIL"
            rows.append(r)
    with (out / "xml_enc.jsonl").open("w") as fh:
        for r in rows:
            fh.write(json.dumps(r) + "\n")
    n = {}
    for r in rows:
        n[(r["fmt"], r["outcome"])] = n.get((r["fmt"], r["outcome"]), 0) + 1
    print(f"{len(rows)} cases; max s {max(r['s'] for r in rows):.3f}")
    for k, c in sorted(n.items()):
        print(k, c)
    for r in rows:
        if r["verdict"] == "FAIL":
            print("FAIL", json.dumps(r))
    _ = time


if __name__ == "__main__":
    main(Path(sys.argv[1]))
