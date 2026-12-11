#!/usr/bin/env python3
"""Build a python-wheels component (``wheelset.tar``) from ``uv.lock`` (design §6, §7, §10).

* The closure of the definition's ``build.roots`` is taken from ``uv.lock`` (markers evaluated
  for the target), minus the distributions the AeroForge runtime itself provides (the closure of
  the project's base dependencies), whose exact versions go into ``requires.python.runtime_provides``.
* Each wheel is downloaded from the URL in ``uv.lock`` over HTTPS and verified against the lock's
  SHA-256. Wheel selection uses ``packaging.tags`` for the build host's interpreter.
* Paths listed under ``build.exclude`` are removed and the wheel's ``RECORD`` is rewritten. A listed
  path that is not found fails the build, so upstream layout changes are noticed. Removed files
  and both hashes are recorded; the filtered wheel is marked ``modified``.
* Every wheel is judged by ``scripts/license_audit.py`` exactly like the environment audit, with
  ``distributed = True``. The component verdict is the worst wheel verdict. Strict semantics: only
  ``pass``/``accepted`` builds unless ``--allow-blocked`` (display-only entry).
* ``--policy`` evaluates against another policy file. Fragments built that way are marked
  ``test_policy`` and ``make_index.py`` refuses them unless ``--test``.
* The set is installed into a scratch tree with the production installer and the definition's
  smoke test is run with the host interpreter, with nothing else on ``sys.path`` but the runtime.

Build hosts only.
"""

from __future__ import annotations

import argparse
import base64
import csv
import email.parser
import hashlib
import io
import os
import platform
import subprocess
import sys
import time
import tomllib
import urllib.request
import zipfile
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _common import (
    POLICY,
    ROOT,
    WORK,
    builder_facts,
    fresh_dir,
    la,
    load_definition,
    now_iso,
    runtime_python,
    write_fragment,
)
from packaging.markers import Marker
from packaging.tags import sys_tags
from packaging.utils import canonicalize_name, parse_wheel_filename

from aeroforge.components.archive import file_sha256
from aeroforge.components.publish import make_wheelset_tar
from aeroforge.components.wheels import install_wheelset

RELEASE = WORK / "release"
RANK = {la.PASS: 0, la.ACCEPTED: 1, la.NEEDS_REVIEW: 2, la.VIOLATION: 3}


def lock_packages() -> dict[str, dict[str, Any]]:
    data = tomllib.loads((ROOT / "uv.lock").read_text())
    return {canonicalize_name(p["name"]): p for p in data["package"]}


def closure(pk: dict[str, dict[str, Any]], roots: list[str], env: dict[str, str]) -> set[str]:
    seen: set[str] = set()
    todo = [canonicalize_name(r) for r in roots]
    while todo:
        n = todo.pop()
        if n in seen:
            continue
        seen.add(n)
        for dep in pk[n].get("dependencies", []):
            if "marker" in dep and not Marker(dep["marker"]).evaluate(env):
                continue
            todo.append(canonicalize_name(dep["name"]))
    return seen


def pick_wheel(p: dict[str, Any]) -> dict[str, Any]:
    order = {t: i for i, t in enumerate(sys_tags())}
    best = None
    for w in p.get("wheels", []):
        name = w["url"].rsplit("/", 1)[1]
        _, _, _, tags = parse_wheel_filename(name)
        rank = min((order[t] for t in tags if t in order), default=None)
        if rank is not None and (best is None or rank < best[0]):
            best = (rank, w, name)
    if best is None:
        raise SystemExit(f"no wheel of {p['name']} {p['version']} fits this interpreter (sdists are not built)")
    return {**best[1], "file": best[2]}


def download(w: dict[str, Any], dest: Path) -> Path:
    algo, digest = w["hash"].split(":", 1)
    assert algo == "sha256" and w["url"].startswith("https://")
    f = dest / w["file"]
    if not f.exists() or file_sha256(f) != digest:
        dest.mkdir(parents=True, exist_ok=True)
        req = urllib.request.Request(w["url"], headers={"User-Agent": "aeroforge-components-build/1"})
        with urllib.request.urlopen(req, timeout=120) as r:
            f.with_suffix(".part").write_bytes(r.read())
        f.with_suffix(".part").replace(f)
    if file_sha256(f) != digest:
        f.unlink()
        raise SystemExit(f"{w['file']}: SHA-256 differs from uv.lock")
    return f


def _record_hash(data: bytes) -> str:
    return "sha256=" + base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()


def filter_wheel(src: Path, dest: Path, excludes: list[dict[str, str]]) -> list[dict[str, Any]]:
    """Copy ``src`` to ``dest`` without the excluded paths; rewrite RECORD. Returns removed files."""
    removed: list[dict[str, Any]] = []
    hit = {e["path"]: 0 for e in excludes}
    with zipfile.ZipFile(src) as zin:
        infos = zin.infolist()
        record_name = next(i.filename for i in infos if i.filename.endswith(".dist-info/RECORD"))
        keep = []
        for i in infos:
            ex = next((e for e in excludes if i.filename.startswith(e["path"])), None)
            if ex is None:
                keep.append(i)
                continue
            hit[ex["path"]] += 1
            if not i.is_dir():
                removed.append({"path": i.filename, "size": i.file_size,
                                "sha256": hashlib.sha256(zin.read(i)).hexdigest(), "reason": ex["reason"]})
        missing = [p for p, n in hit.items() if n == 0]
        if missing:
            raise SystemExit(f"{src.name}: excluded paths not found (upstream layout changed?): {missing}")
        gone = {r["path"] for r in removed}
        rows = list(csv.reader(io.StringIO(zin.read(record_name).decode())))
        new_rows = [r for r in rows if r and r[0] not in gone]
        buf = io.StringIO()
        csv.writer(buf, lineterminator="\n").writerows(new_rows)
        with zipfile.ZipFile(dest, "w") as zout:
            for i in keep:
                data = buf.getvalue().encode() if i.filename == record_name else zin.read(i)
                zi = zipfile.ZipInfo(i.filename, date_time=i.date_time)
                zi.external_attr, zi.compress_type = i.external_attr, zipfile.ZIP_DEFLATED
                zout.writestr(zi, data)
    return removed


def wheel_dist_info(path: Path) -> la.DistInfo:
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        di = next(n.split("/", 1)[0] for n in names if n.split("/", 1)[0].endswith(".dist-info"))
        md = email.parser.Parser().parsestr(z.read(f"{di}/METADATA").decode("utf-8", "replace"))
        files = {}
        for n in names:
            if not n.startswith(di + "/") or n.endswith("/"):
                continue
            rel = n[len(di) + 1:]
            if rel.split("/", 1)[0] == "licenses" or la._LICENSE_FILE_RE.match(rel.rsplit("/", 1)[-1]):
                files[rel] = z.read(n).decode("utf-8", "replace")
    return la.DistInfo(name=md["Name"], version=md["Version"], license_expression=md.get("License-Expression"),
                       license_field=md.get("License"), classifiers=list(md.get_all("Classifier") or []),
                       license_files=files)


def build(defn: dict[str, Any], args: argparse.Namespace) -> None:
    cid, b = defn["id"], defn["build"]
    host_py = f"{sys.version_info.major}.{sys.version_info.minor}"
    if host_py != b["python"]:
        raise SystemExit(f"run with CPython {b['python']} (this is {host_py}); wheel tags follow the interpreter")
    if sys.platform != "darwin" or platform.machine() != "arm64":
        raise SystemExit("wheel sets are built for the build host's platform; this script was exercised on macos-aarch64")
    plat_tag = "macos-aarch64"
    if args.test_accept:
        args.policy = str(_test_policy(args.test_accept.split(","), args.test_policy_ref))
    policy_path = Path(args.policy).resolve() if args.policy else POLICY
    policy = la.Policy.load(policy_path)

    pk = lock_packages()
    from packaging.markers import default_environment

    env = default_environment()
    wanted = closure(pk, b["roots"], env)
    runtime = closure(pk, [d["name"] for d in pk["aeroforge"].get("dependencies", [])], env)
    in_set = sorted(wanted - runtime)
    provides = {}
    for n in in_set:
        for dep in pk[n].get("dependencies", []):
            dn = canonicalize_name(dep["name"])
            if dn in runtime and ("marker" not in dep or Marker(dep["marker"]).evaluate(env)):
                provides[dn] = pk[dn]["version"]

    work = fresh_dir(WORK / cid / plat_tag)
    wheel_dir = work / "wheels"
    wheel_dir.mkdir()
    entries, verdicts = [], []
    for n in in_set:
        p = pk[n]
        w = pick_wheel(p)
        up = download(w, WORK / "dl" / "wheels")
        excl = b.get("exclude", {}).get(n, [])
        out_whl = wheel_dir / w["file"]
        removed: list[dict[str, Any]] = []
        if excl:
            removed = filter_wheel(up, out_whl, excl)
        else:
            out_whl.write_bytes(up.read_bytes())
        info = wheel_dist_info(out_whl)
        det = la.detect(info, policy)
        v = la.judge("python", info.name, info.version, det, policy, True)
        verdicts.append({"name": info.name, "version": info.version, "verdict": v.status,
                         "expression": v.expression, "reasons": v.reasons})
        entries.append({
            "file": w["file"], "name": p["name"], "version": p["version"],
            "sha256": file_sha256(out_whl), "size": out_whl.stat().st_size,
            "upstream": {"url": w["url"], "sha256": w["hash"].split(":", 1)[1], "size": w["size"]},
            "modified": bool(removed), "removed": removed,
            "licence": {"verdict": v.status, "expression": v.expression},
        })
    worst = max(verdicts, key=lambda x: RANK[x["verdict"]])["verdict"]
    blocked = [f"{x['name']} {x['version']}: {x['verdict']}" for x in verdicts if RANK[x["verdict"]] >= 2]
    if blocked and not args.allow_blocked:
        raise SystemExit("licence verdicts block this wheel set (strict semantics, design §7):\n  "
                         + "\n  ".join(blocked) + "\nuse --allow-blocked for a display-only entry")
    exprs = sorted({x["expression"] or "NOASSERTION" for x in verdicts})

    python = {"implementation": "cpython", "version": b["python"]}
    stem = f"{cid}-{defn['version']}-r{defn['revision']}-{plat_tag}-cp{b['python'].replace('.', '')}"
    RELEASE.mkdir(parents=True, exist_ok=True)
    name = f"{stem}{'-testpolicy' if args.policy else ''}.wheelset.tar"
    tar_facts = make_wheelset_tar(entries, wheel_dir, RELEASE / name, python)

    # Install with the production installer and smoke-test with only the runtime + the set.
    tree = fresh_dir(work / "install-test")
    extracted = fresh_dir(work / "extracted")
    import tarfile

    with tarfile.open(RELEASE / name) as tf:
        tf.extractall(extracted, filter="data")
    t0 = time.monotonic()
    install_wheelset(extracted, tree, max_bytes=4 << 30)
    install_s = time.monotonic() - t0
    tree_bytes = sum(f.stat().st_size for f in tree.rglob("*") if f.is_file())
    # The client caps the uncompressed wheel members at installed_size (decompression-bomb guard),
    # so installed_size is the larger of the unpacked tree and the members' total.
    members = sum(i.file_size for e in entries for i in zipfile.ZipFile(wheel_dir / e["file"]).infolist())
    installed = max(tree_bytes, members)
    files = sum(1 for f in tree.rglob("*") if f.is_file())
    code = f"import sys, site; site.addsitedir({str(tree / 'site-packages')!r}); {b['smoke_test']}"
    smoke_env = {"PATH": "/usr/bin:/bin", "HOME": str(work), "MPLCONFIGDIR": str(work / "mpl")}
    rt_py = runtime_python(work / "runtime")
    code += f"; import neuralfoil; assert neuralfoil.__file__.startswith({str(tree)!r}), neuralfoil.__file__"
    proc = subprocess.run([str(rt_py), "-I", "-c", code], capture_output=True, text=True, env=smoke_env,
                          cwd=work, timeout=600, check=False)
    if proc.returncode != 0:
        raise SystemExit(f"smoke test (clean runtime venv) failed:\n{proc.stdout}\n{proc.stderr}")
    # The smoke test compiled bytecode into the tree; measure the installed size before that.
    frag = {
        "component": cid, "version": defn["version"], "revision": defn["revision"], "platform_tag": plat_tag,
        "built_at": now_iso(), "test_policy": (f"licenses/policy.toml from {args.test_policy_ref or 'the working tree'} with "
                         f"{args.test_accept} accepted (TEST ONLY)"
                        if args.test_accept else str(policy_path) if args.policy else None),
        "licence": {"verdict": worst, "expression": " AND ".join(f"({e})" if " " in e else e for e in exprs),
                    "reasons": [f"{x['name']} {x['version']}: {x['verdict']} ({x['expression']})" for x in verdicts],
                    "policy_sha256": file_sha256(policy_path), "wheels": verdicts},
        "requires": {"python": {**python, "abi": f"cp{b['python'].replace('.', '')}", "runtime_provides": provides}},
        "provenance": {
            "recipe": {"source_ref": "uv.lock", "description": f"closure of {b['roots']} in uv.lock minus the runtime",
                       "files": [{"path": "uv.lock", "sha256": file_sha256(ROOT / "uv.lock")},
                                 *({"path": p, "sha256": file_sha256(ROOT / p)} for p in (
                                     "scripts/components/build_wheelset.py", "scripts/components/_common.py",
                                     f"packaging/components/{cid}.json"))]},
            "builder": builder_facts({"python": sys.version.split()[0], "installer": _ver("installer")}),
            "facts": {"wheels": len(entries), "wheels_compressed_bytes": sum(e["size"] for e in entries),
                      "modified_wheels": [e["file"] for e in entries if e["modified"]],
                      "removed_files": sum(len(e["removed"]) for e in entries),
                      "removed_bytes": sum(r["size"] for e in entries for r in e["removed"]),
                      "install_seconds": round(install_s, 1), "smoke_test": proc.stdout.strip(),
                      "tree_bytes": tree_bytes, "uncompressed_member_bytes": members},
            # The full per-file removal list is inside the signed wheelset.json; the manifest
            # (and so the index every update check downloads) carries a summary per path.
            "inputs": [{**{k: e[k] for k in ("file", "sha256", "size", "upstream", "modified")},
                        "removed": _removal_summary(e["removed"], b.get("exclude", {}).get(canonicalize_name(e["name"]), []))}
                       for e in entries],
        },
        "artifacts": [{"name": name, "role": "payload",
                       "platform": {"os": "macos", "arch": "aarch64", "macos_min": _macos_floor(entries)},
                       "format": "wheelset.tar", "size": tar_facts["size"], "sha256": tar_facts["sha256"],
                       "installed_size": installed, "files": files}],
    }
    write_fragment(f"{cid}-{plat_tag}{'-testpolicy' if args.policy else ''}", frag)
    print(f"{cid} {plat_tag}: {len(entries)} wheels, wheelset {tar_facts['size']} B, installed {installed} B "
          f"({files} files), verdict {worst}; smoke: {proc.stdout.strip()}")


def _removal_summary(removed: list[dict[str, Any]], excludes: list[dict[str, str]]) -> list[dict[str, Any]]:
    out = []
    for ex in excludes:
        rs = sorted((r for r in removed if r["path"].startswith(ex["path"])), key=lambda r: r["path"])
        listing = "".join(f"{r['path']}\0{r['size']}\0{r['sha256']}\n" for r in rs).encode()
        out.append({"path": ex["path"], "reason": ex["reason"], "files": len(rs),
                    "bytes": sum(r["size"] for r in rs), "listing_sha256": hashlib.sha256(listing).hexdigest()})
    return out


def _test_policy(names: list[str], ref: str | None) -> Path:
    """A copy of licenses/policy.toml (from the working tree or git ``ref``) in the build work
    dir with ``names``' needs-review overrides marked accepted. Local end-to-end tests only."""
    import subprocess as sp

    text = (sp.run(["git", "-C", str(ROOT), "show", f"{ref}:licenses/policy.toml"], check=True,
                   capture_output=True, text=True).stdout if ref else POLICY.read_text())
    for n in names:
        if f'name = "{n}"\nversions' in text and "accepted = true" in text[text.index(f'name = "{n}"'):][:400]:
            continue
        head = f'[[override]]\necosystem = "python"\nname = "{n}"\n'
        i = text.index(head)
        j = text.index('status = "needs-review"', i)
        nxt = text.find("[[override]]", i + 1)
        if nxt != -1 and nxt < j:
            raise SystemExit(f"override for {n} is not needs-review")
        text = text[:j] + "accepted = true" + text[j + len('status = "needs-review"'):]
    out_p = WORK / "test-policy.toml"
    WORK.mkdir(parents=True, exist_ok=True)
    out_p.write_text(text)
    return out_p


def _ver(dist: str) -> str:
    import importlib.metadata as md

    return md.version(dist)


def _macos_floor(entries: list[dict[str, Any]]) -> str:
    """Highest ``macosx_X_Y`` platform tag among the wheels."""
    best = (11, 0)
    for e in entries:
        for t in parse_wheel_filename(e["file"])[3]:
            if t.platform.startswith("macosx_"):
                major, minor = (int(x) for x in t.platform.split("_")[1:3])
                best = max(best, (major, minor))
    return f"{best[0]}.{best[1]}"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--component", required=True)
    ap.add_argument("--policy", help="evaluate against this policy file instead (test builds only)")
    ap.add_argument("--allow-blocked", action="store_true")
    ap.add_argument("--test-policy-ref", metavar="REF", help="take the test policy from this git ref")
    ap.add_argument("--test-accept", metavar="NAMES",
                    help="comma list of python overrides to treat as accepted (TEST builds only)")
    args = ap.parse_args(argv)
    os.environ.setdefault("PYTHONDONTWRITEBYTECODE", "1")
    build(load_definition(args.component), args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
