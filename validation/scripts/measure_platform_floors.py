"""Measure the OS floor of everything a component release ships (platform minimums follow the maximum measured dependency floor).

Usage (from the repository root):

  uv run python validation/scripts/measure_platform_floors.py \
      --out validation/reports/components-platform-floors.json  LABEL=PATH ...

PATH may be a payload ``.tar.xz`` (extracted with the client's safe extractor), a
``.wheelset.tar`` (every wheel inside is opened), a ``.whl``, or a directory (an installed tree,
e.g. T22-05's ``.tools/opt/su2-8.6.0-omp``). Nothing is executed. For each input it reports,
per OS:

- macOS: the highest Mach-O minimum (``LC_BUILD_VERSION`` / ``LC_VERSION_MIN_MACOSX``), and the
  file that sets it;
- Linux: the highest ``GLIBC_*`` version needed, the highest ``GLIBCXX_*``/``CXXABI_*``/``GCC_*``
  needs, and the file that sets the glibc floor;
- Windows: the highest PE subsystem version;
- wheels: the floor in the platform tag (``macosx_X_Y``, ``manylinux_2_N``/``manylinux2014``),
  besides the measured floor of the native files inside.

Readers are ``scripts/components/binscan.py`` (the same code the build and release checks use).
"""

from __future__ import annotations

import argparse
import io
import json
import re
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "scripts" / "components"), str(ROOT / "python")]
import binscan  # noqa: E402
from aeroforge.components.archive import extract_tar  # noqa: E402

MANYLINUX_LEGACY = {"manylinux1": "2.5", "manylinux2010": "2.12", "manylinux2014": "2.17"}


def tag_floor(wheel_name: str) -> dict[str, str]:
    """Floors stated by a wheel's platform tag(s)."""
    plat = wheel_name.removesuffix(".whl").split("-")[-1]
    out: dict[str, str] = {}
    for t in plat.split("."):
        if m := re.match(r"macosx_(\d+)_(\d+)_", t):
            out["macos"] = min([out.get("macos", "999"), f"{m.group(1)}.{m.group(2)}"], key=binscan._vkey)
        elif m := re.match(r"manylinux_(\d+)_(\d+)_", t):
            out["glibc"] = min([out.get("glibc", "999"), f"{m.group(1)}.{m.group(2)}"], key=binscan._vkey)
        elif t.split("_")[0] in MANYLINUX_LEGACY:
            out["glibc"] = min([out.get("glibc", "999"), MANYLINUX_LEGACY[t.split("_")[0]]], key=binscan._vkey)
    return out


def _floors(tree: Path) -> dict[str, Any]:
    rep = binscan.scan(tree)
    res: dict[str, Any] = {"native_files": len(rep.binaries)}
    for key, attr in (("macos", "macos_min"), ("glibc", "glibc_min"), ("windows", "windows_min")):
        v = getattr(rep, attr)
        if v:
            res[key] = v
            res[f"{key}_set_by"] = sorted(b.path for b in rep.binaries if getattr(b, attr) == v)[:5]
    if rep.other_version_needs:
        res["other_version_needs"] = rep.other_version_needs
    return res


def _unzip_native(whl: bytes, dest: Path) -> None:
    with zipfile.ZipFile(io.BytesIO(whl)) as z:
        for info in z.infolist():
            p = PurePosixPath(info.filename)
            if info.is_dir() or p.is_absolute() or ".." in p.parts:
                continue
            data = z.read(info)
            if data[:4] in binscan.MAGICS or data[:2] == b"MZ":
                out = dest / p
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_bytes(data)


def measure(path: Path) -> dict[str, Any]:
    with tempfile.TemporaryDirectory() as td:
        work = Path(td)
        if path.is_dir():
            return {"kind": "tree", **_floors(path)}
        if path.name.endswith(".tar.xz"):
            (work / "x").mkdir()
            extract_tar(path, work / "x", max_bytes=4 << 30)
            return {"kind": "payload", **_floors(work / "x")}
        wheels: list[tuple[str, bytes]] = []
        if path.name.endswith(".whl"):
            wheels.append((path.name, path.read_bytes()))
        elif path.name.endswith(".tar"):
            with tarfile.open(path) as tf:
                for m in tf:
                    if m.isfile() and m.name.endswith(".whl"):
                        fh = tf.extractfile(m)
                        assert fh is not None
                        wheels.append((PurePosixPath(m.name).name, fh.read()))
        else:
            raise SystemExit(f"{path}: unsupported input")
        per = []
        for name, data in sorted(wheels):
            d = work / name
            d.mkdir()
            _unzip_native(data, d)
            per.append({"wheel": name, "tag": tag_floor(name), **_floors(d)})
        res: dict[str, Any] = {"kind": "wheels", "wheels": per}
        for key in ("macos", "glibc"):
            vals = [w[key] for w in per if key in w] + [w["tag"][key] for w in per if key in w["tag"]]
            if vals:
                top = binscan._vmax(vals)
                res[key] = top
                res[f"{key}_set_by"] = [w["wheel"] for w in per
                                        if w.get(key) == top or w["tag"].get(key) == top]
        return res


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", type=Path)
    ap.add_argument("--context", action="append", default=[], metavar="LABEL=PATH",
                    help="measured and reported, but not a shipped component payload (excluded from "
                         "the summary that the platform policy must equal)")
    ap.add_argument("inputs", nargs="+", metavar="LABEL=PATH", help="shipped component artifacts")
    args = ap.parse_args(argv)
    rows = {}
    context = {item.partition("=")[0] for item in args.context}
    for item in [*args.inputs, *args.context]:
        label, _, p = item.partition("=")
        rp = Path(p).resolve()
        # record a path relative to this checkout, or the last three parts for other checkouts
        shown = str(rp.relative_to(ROOT)) if rp.is_relative_to(ROOT) else "…/" + "/".join(rp.parts[-3:])
        rows[label] = {"path": shown, "shipped": label not in context, **measure(Path(p))}
    summary: dict[str, Any] = {}
    for key in ("macos", "glibc", "windows"):
        vals = {lab: r[key] for lab, r in rows.items() if key in r and r["shipped"]}
        if vals:
            top = binscan._vmax(list(vals.values()))
            summary[key] = {"max": top, "set_by": sorted(lab for lab, v in vals.items() if v == top)}
    doc = {"format": "aeroforge-platform-floors/1", "summary": summary, "inputs": rows}
    text = json.dumps(doc, indent=1) + "\n"
    if args.out:
        args.out.write_text(text)
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
