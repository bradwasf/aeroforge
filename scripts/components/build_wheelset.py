#!/usr/bin/env python3
"""Build a python-wheels component (``wheelset.tar``) from ``uv.lock`` (design §6, §7, §10).

* The closure of the definition's ``build.roots`` is taken from ``uv.lock`` (markers evaluated
  for the target), minus the distributions the AeroForge runtime itself provides, whose exact
  versions go into ``requires.python.runtime_provides``. ``build.runtime`` says which runtime:
  ``"base"`` (default; the closure of the project's base dependencies) or ``"bundle"`` (the
  desktop installer's runtime: the locked export of every extra that
  ``desktop/scripts/build_runtime.py`` bundles, i.e. all but its ``EXCLUDED_EXTRAS``).
* Each wheel is downloaded from the URL in ``uv.lock`` over HTTPS and verified against the lock's
  SHA-256. Wheel selection uses ``packaging.tags`` for the build host's interpreter.
* Paths listed under ``build.exclude`` are removed and the wheel's ``RECORD`` is rewritten. A listed
  path that is not found fails the build, so upstream layout changes are noticed. Removed files
  and both hashes are recorded; the filtered wheel is marked ``modified``. The paths that
  ``licenses/policy.toml`` keeps out of any bundle (``bundle_exclude`` of the wheel's override)
  are removed the same way, with the policy's reason; the licence judgement then checks that the
  filtered wheel contains none of them.
* Every wheel is judged by ``scripts/license_audit.py`` exactly like the environment audit, with
  ``distributed = True`` (``licence_recheck.wheel_outcome``: an override with ``bundling =
  "needs-review"`` keeps the wheel at needs-review, since AeroForge redistributes it). The
  component verdict is the worst wheel verdict. Strict semantics: only ``pass``/``accepted``
  builds unless ``--allow-blocked`` (display-only entry). Each wheel's licence inputs (what the
  detector reads from its dist-info) are recorded so that ``licence_recheck.py`` can re-judge the
  set under a later policy without the wheels.
* ``--policy`` evaluates against another policy file. Fragments built that way are marked
  ``test_policy`` and ``make_index.py`` refuses them unless ``--test``.
* ``build.licence_conditions_met`` states, per distribution, how the component meets the
  conditions of an ``accepted-with-conditions`` override (``licence_recheck.wheel_outcome``).
* ``build.notices`` (a repository directory) is shipped inside the wheel set as ``NOTICES/``,
  which the client installs next to ``site-packages``; every file is recorded by hash.
* ``build.sources`` (``file``, HTTPS ``url``, ``sha256``, ``what``) are downloaded, verified and
  published, with the notices and a ``SOURCES.txt``, as the platform-independent ``role: source``
  artifact ``<id>-<version>-r<rev>-source.tar.xz`` (corresponding source of copyleft code in the
  wheels).
* The set is installed into a scratch tree with the production installer and the definition's
  smoke test is run with the host interpreter, with nothing else on ``sys.path`` but the runtime.
  Each module in ``build.tree_modules`` must then import from the installed tree.

Build hosts only.
"""

from __future__ import annotations

import argparse
import base64
import csv
import hashlib
import io
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import time
import tomllib
import urllib.request
import zipfile
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import binscan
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
from licence_recheck import (
    licence_inputs,
    test_policy_text,
    wheel_dist_info,
    wheel_outcome,
    wheelset_outcome,
)
from packaging.markers import Marker
from packaging.tags import sys_tags
from packaging.utils import canonicalize_name, parse_wheel_filename

from aeroforge.components.archive import file_sha256
from aeroforge.components.publish import make_tar_xz, make_wheelset_tar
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


def exclude_match(name: str, excludes: list[dict[str, str]]) -> dict[str, str] | None:
    """The first exclude covering the wheel member ``name``. Definition excludes match by prefix;
    policy ones (``"policy": True``) by ``license_audit.bundle_path_match``."""
    for e in excludes:
        if la.bundle_path_match(name, e["path"]) if e.get("policy") else name.startswith(e["path"]):
            return e
    return None


def policy_excludes(policy: la.Policy, name: str, version: str) -> list[dict[str, Any]]:
    ov = policy.find_override("python", name, version)
    return [{"path": e["path"], "reason": f"licenses/policy.toml bundle_exclude: {e['reason']}", "policy": True}
            for e in (ov.bundle_exclude if ov is not None else [])]


def filter_wheel(src: Path, dest: Path, excludes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Copy ``src`` to ``dest`` without the excluded paths; rewrite RECORD. Returns removed files."""
    removed: list[dict[str, Any]] = []
    hit = {e["path"]: 0 for e in excludes}
    with zipfile.ZipFile(src) as zin:
        infos = zin.infolist()
        record_name = next(i.filename for i in infos if i.filename.endswith(".dist-info/RECORD"))
        keep = []
        for i in infos:
            ex = exclude_match(i.filename, excludes)
            if ex is None:
                keep.append(i)
                continue
            for e in excludes:  # found = matched by any member (a nested path may follow its parent)
                if exclude_match(i.filename, [e]) is e:
                    hit[e["path"]] += 1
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
    runtime_kind = b.get("runtime", "base")
    if runtime_kind == "base":
        runtime = closure(pk, [d["name"] for d in pk["aeroforge"].get("dependencies", [])], env)
        runtime_req = None
    elif runtime_kind == "bundle":
        runtime_req = bundle_requirements()
        runtime = set(_pinned(runtime_req))
        if missing := sorted(n for n, v in _pinned(runtime_req).items() if pk[n]["version"] != v):
            raise SystemExit(f"uv export and uv.lock disagree on {missing}")
    else:
        raise SystemExit(f"build.runtime must be 'base' or 'bundle', not {runtime_kind!r}")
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
    conditions_met = b.get("licence_conditions_met", {})
    all_excludes: dict[str, list[dict[str, Any]]] = {}
    for n in in_set:
        p = pk[n]
        w = pick_wheel(p)
        up = download(w, WORK / "dl" / "wheels")
        excl = all_excludes[n] = [*b.get("exclude", {}).get(n, []), *policy_excludes(policy, p["name"], p["version"])]
        out_whl = wheel_dir / w["file"]
        removed: list[dict[str, Any]] = []
        if excl:
            removed = filter_wheel(up, out_whl, excl)
        else:
            out_whl.write_bytes(up.read_bytes())
        info = wheel_dist_info(out_whl)
        v = wheel_outcome(info, policy, conditions_met)
        verdicts.append({**v, "licence_inputs": licence_inputs(info, policy)})
        entries.append({
            "file": w["file"], "name": p["name"], "version": p["version"],
            "sha256": file_sha256(out_whl), "size": out_whl.stat().st_size,
            "upstream": {"url": w["url"], "sha256": w["hash"].split(":", 1)[1], "size": w["size"]},
            "modified": bool(removed), "removed": removed,
            "licence": {"verdict": v["verdict"], "expression": v["expression"]},
        })
    overall = wheelset_outcome(verdicts)
    worst = overall["verdict"]
    blocked = [f"{x['name']} {x['version']}: {x['verdict']}" for x in verdicts if RANK[x["verdict"]] >= 2]
    if blocked and not args.allow_blocked:
        raise SystemExit("licence verdicts block this wheel set (strict semantics, design §7):\n  "
                         + "\n  ".join(blocked) + "\nuse --allow-blocked for a display-only entry")

    python = {"implementation": "cpython", "version": b["python"]}
    stem = f"{cid}-{defn['version']}-r{defn['revision']}-{plat_tag}-cp{b['python'].replace('.', '')}"
    RELEASE.mkdir(parents=True, exist_ok=True)
    name = f"{stem}{'-testpolicy' if args.policy else ''}.wheelset.tar"
    make_wheelset_tar(entries, wheel_dir, RELEASE / name, python)
    notice_files = add_notices(RELEASE / name, b.get("notices"))
    tar_facts = {"size": (RELEASE / name).stat().st_size, "sha256": file_sha256(RELEASE / name)}

    # Install with the production installer and smoke-test with only the runtime + the set.
    tree = fresh_dir(work / "install-test")
    extracted = fresh_dir(work / "extracted")
    with tarfile.open(RELEASE / name) as tf:
        tf.extractall(extracted, filter="data")
    t0 = time.monotonic()
    install_wheelset(extracted, tree, max_bytes=4 << 30)
    if notice_files and not (tree / "NOTICES").is_dir():
        raise SystemExit("the installer did not install NOTICES/ from the wheel set")
    install_s = time.monotonic() - t0
    tree_bytes = sum(f.stat().st_size for f in tree.rglob("*") if f.is_file())
    # A wheel's platform tag can understate what its bundled libraries need (cadquery-ocp's
    # macosx_11_0 wheel holds OCCT libraries built for 11.1): the declared floor is the higher
    # of the tags and the minimum OS the installed Mach-O files record (binscan, as the release
    # check measures it).
    measured_floor = binscan.scan(tree).macos_min
    # The client caps the uncompressed wheel members at installed_size (decompression-bomb guard),
    # so installed_size is the larger of the unpacked tree and the members' total.
    members = (sum(i.file_size for e in entries for i in zipfile.ZipFile(wheel_dir / e["file"]).infolist())
               + sum(f["size"] for f in notice_files))
    installed = max(tree_bytes, members)
    files = sum(1 for f in tree.rglob("*") if f.is_file())
    code = f"import sys, site; site.addsitedir({str(tree / 'site-packages')!r}); {b['smoke_test']}"
    smoke_env = {"PATH": "/usr/bin:/bin", "HOME": str(work), "MPLCONFIGDIR": str(work / "mpl")}
    rt_py = runtime_python(work / "runtime") if runtime_req is None else bundle_python(work / "runtime-bundle", runtime_req)
    for mod in b["tree_modules"]:
        code += f"; import {mod}; assert {mod}.__file__.startswith({str(tree)!r}), {mod}.__file__"
    proc = subprocess.run([str(rt_py), "-I", "-c", code], capture_output=True, text=True, env=smoke_env,
                          cwd=work, timeout=600, check=False)
    if proc.returncode != 0:
        raise SystemExit(f"smoke test (clean runtime venv) failed:\n{proc.stdout}\n{proc.stderr}")
    # the smoke test's own result is its last line (native libraries may print to stdout first)
    smoke = (proc.stdout.strip().splitlines() or [""])[-1].strip()
    sources = build_sources(defn, b, work) if b.get("sources") else None
    # The smoke test compiled bytecode into the tree; measure the installed size before that.
    frag = {
        "component": cid, "version": defn["version"], "revision": defn["revision"], "platform_tag": plat_tag,
        "built_at": now_iso(), "test_policy": (f"licenses/policy.toml from {args.test_policy_ref or 'the working tree'} with "
                         f"{args.test_accept} accepted (TEST ONLY)"
                        if args.test_accept else str(policy_path) if args.policy else None),
        "licence": {**overall, "policy_sha256": file_sha256(policy_path), "wheels": verdicts,
                    **({"test_accept": args.test_accept.split(",")} if args.test_accept else {})},
        "requires": {"python": {**python, "abi": f"cp{b['python'].replace('.', '')}", "runtime_provides": provides}},
        "provenance": {
            "recipe": {"source_ref": "uv.lock",
                       "description": f"closure of {b['roots']} in uv.lock minus the {runtime_kind} runtime",
                       "files": [{"path": "uv.lock", "sha256": file_sha256(ROOT / "uv.lock")},
                                 *({"path": p, "sha256": file_sha256(ROOT / p)} for p in (
                                     "scripts/components/build_wheelset.py", "scripts/components/_common.py",
                                     "scripts/components/licence_recheck.py",
                                     f"packaging/components/{cid}.json",
                                     *(["desktop/scripts/build_runtime.py", "pyproject.toml"]
                                       if runtime_kind == "bundle" else []))),
                                 *({"path": f["repo_path"], "sha256": f["sha256"]} for f in notice_files)]},
            "builder": builder_facts({"python": sys.version.split()[0], "installer": _ver("installer")}),
            "facts": {"wheels": len(entries), "wheels_compressed_bytes": sum(e["size"] for e in entries),
                      "modified_wheels": [e["file"] for e in entries if e["modified"]],
                      "removed_files": sum(len(e["removed"]) for e in entries),
                      "removed_bytes": sum(r["size"] for e in entries for r in e["removed"]),
                      "install_seconds": round(install_s, 1), "smoke_test": smoke,
                      "tree_bytes": tree_bytes, "uncompressed_member_bytes": members,
                      **({"notices": {"files": len(notice_files), "bytes": sum(f["size"] for f in notice_files)}}
                         if notice_files else {}),
                      **({"sources": sources["facts"]} if sources else {})},
            # The full per-file removal list is inside the signed wheelset.json; the manifest
            # (and so the index every update check downloads) carries a summary per path.
            "inputs": [{**{k: e[k] for k in ("file", "sha256", "size", "upstream", "modified")},
                        "removed": _removal_summary(e["removed"], all_excludes.get(canonicalize_name(e["name"]), []))}
                       for e in entries],
        },
        "artifacts": [{"name": name, "role": "payload",
                       "platform": {"os": "macos", "arch": "aarch64", "macos_min": _macos_floor(entries, measured_floor)},
                       "format": "wheelset.tar", "size": tar_facts["size"], "sha256": tar_facts["sha256"],
                       "installed_size": installed, "files": files},
                      *([sources["artifact"]] if sources else [])],
    }
    write_fragment(f"{cid}-{plat_tag}{'-testpolicy' if args.policy else ''}", frag)
    print(f"{cid} {plat_tag}: {len(entries)} wheels, wheelset {tar_facts['size']} B, installed {installed} B "
          f"({files} files), verdict {worst}; smoke: {smoke}")


def _removal_summary(removed: list[dict[str, Any]], excludes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for ex in excludes:
        rs = sorted((r for r in removed if exclude_match(r["path"], excludes) is ex), key=lambda r: r["path"])
        listing = "".join(f"{r['path']}\0{r['size']}\0{r['sha256']}\n" for r in rs).encode()
        out.append({"path": ex["path"], "reason": ex["reason"], "files": len(rs),
                    "bytes": sum(r["size"] for r in rs), "listing_sha256": hashlib.sha256(listing).hexdigest()})
    return out


def bundle_requirements() -> str:
    """``uv export`` of the desktop installer's runtime (the extras build_runtime.py bundles)."""
    import importlib.util

    spec = importlib.util.spec_from_file_location("build_runtime", ROOT / "desktop" / "scripts" / "build_runtime.py")
    assert spec is not None and spec.loader is not None
    br = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(br)
    cmd = ["uv", "export", "--frozen", "--no-dev", "--no-emit-project", "--format", "requirements-txt"]
    for e in br.runtime_extras():
        cmd += ["--extra", e]
    return subprocess.run(cmd, cwd=ROOT, check=True, capture_output=True, text=True).stdout


def _pinned(req: str) -> dict[str, str]:
    """``name==version`` lines of a requirements export (markers already resolved by uv)."""
    out = {}
    for line in req.splitlines():
        if line and not line[0].isspace() and not line.startswith("#") and "==" in line:
            n, v = line.split(" ", 1)[0].split(";", 1)[0].split("==", 1)
            out[canonicalize_name(n)] = v
    return out


def bundle_python(d: Path, req: str) -> Path:
    """A clean venv with exactly the installer runtime's locked distributions (no groups)."""
    py = d / "bin" / "python"
    if py.exists() and (d / "requirements.txt").is_file() and (d / "requirements.txt").read_text() == req:
        return py
    shutil.rmtree(d, ignore_errors=True)
    subprocess.run(["uv", "venv", "-q", "--python", sys.executable, str(d)], check=True)
    (d / "requirements.txt").write_text(req)
    subprocess.run(["uv", "pip", "install", "-q", "--python", str(py), "--require-hashes", "--no-deps",
                    "-r", str(d / "requirements.txt")], check=True)
    return py


def _tar_add(tf: tarfile.TarFile, arc: str, data: bytes) -> None:
    ti = tarfile.TarInfo(arc)
    ti.size, ti.mtime, ti.mode = len(data), 0, 0o644
    tf.addfile(ti, io.BytesIO(data))


def add_notices(tar: Path, rel: str | None) -> list[dict[str, Any]]:
    """Append the repository directory ``rel`` to the wheel set as ``NOTICES/`` (deterministic)."""
    if not rel:
        return []
    src = ROOT / rel
    if not src.is_dir():
        raise SystemExit(f"build.notices: {rel} is not a directory")
    files = []
    with tarfile.open(tar, "a", format=tarfile.PAX_FORMAT) as tf:
        for f in sorted(p for p in src.rglob("*") if p.is_file()):
            if f.is_symlink():
                raise SystemExit(f"build.notices: {f} is a symbolic link")
            data = f.read_bytes()
            arc = "NOTICES/" + f.relative_to(src).as_posix()
            _tar_add(tf, arc, data)
            files.append({"path": arc, "repo_path": f.relative_to(ROOT).as_posix(), "size": len(data),
                          "sha256": hashlib.sha256(data).hexdigest()})
    if not files:
        raise SystemExit(f"build.notices: {rel} is empty")
    return files


def build_sources(defn: dict[str, Any], b: dict[str, Any], work: Path) -> dict[str, Any]:
    """The ``role: source`` artifact: the pinned ``build.sources``, the notices and SOURCES.txt."""
    tree = fresh_dir(work / "source-tree")
    lines = [f"Corresponding source for the AeroForge component {defn['id']} {defn['version']} "
             f"(revision {defn['revision']}).", "",
             "Each archive below was downloaded over HTTPS and checked against the SHA-256 recorded in",
             f"packaging/components/{defn['id']}.json before it was packed. NOTICES/ (also inside the",
             "wheel set) says which bundled code each archive is the source of.", ""]
    facts = []
    for s in b["sources"]:
        if not s["url"].startswith("https://") or "/" in s["file"] or not s["file"]:
            raise SystemExit(f"build.sources: {s['file']!r}: HTTPS URL and a plain file name required")
        f = download({"url": s["url"], "hash": f"sha256:{s['sha256']}", "file": s["file"]}, WORK / "dl" / "sources")
        shutil.copyfile(f, tree / s["file"])
        lines += [f"{s['file']}", f"  sha256 {s['sha256']}", f"  from   {s['url']}", f"  {s['what']}", ""]
        facts.append({"file": s["file"], "sha256": s["sha256"], "size": f.stat().st_size, "url": s["url"]})
    if b.get("notices"):
        shutil.copytree(ROOT / b["notices"], tree / "NOTICES")
    (tree / "SOURCES.txt").write_text("\n".join(lines))
    name = f"{defn['id']}-{defn['version']}-r{defn['revision']}-source.tar.xz"
    out = RELEASE / name
    meta = make_tar_xz(tree, out, preset=1)  # the archives inside are compressed already
    return {"facts": {"archive": name, "files": facts},
            "artifact": {"name": name, "role": "source", "platform": "any", "format": "tar.xz",
                         **{k: meta[k] for k in ("size", "sha256", "installed_size", "tree_sha256", "files")}}}


def _test_policy(names: list[str], ref: str | None) -> Path:
    """A copy of licenses/policy.toml (from the working tree or git ``ref``) in the build work
    dir with ``names``' overrides accepted (``licence_recheck.test_policy_text``). Local
    end-to-end tests only."""
    import subprocess as sp

    text = (sp.run(["git", "-C", str(ROOT), "show", f"{ref}:licenses/policy.toml"], check=True,
                   capture_output=True, text=True).stdout if ref else POLICY.read_text())
    try:
        text = test_policy_text(text, names)
    except ValueError as e:
        raise SystemExit(str(e)) from e
    out_p = WORK / "test-policy.toml"
    WORK.mkdir(parents=True, exist_ok=True)
    out_p.write_text(text)
    return out_p


def _ver(dist: str) -> str:
    import importlib.metadata as md

    return md.version(dist)


def _macos_floor(entries: list[dict[str, Any]], measured: str | None = None) -> str:
    """Highest ``macosx_X_Y`` platform tag among the wheels, or the ``measured`` floor if higher."""
    best = (11, 0)
    if measured:
        major, minor = (int(x) for x in [*measured.split("."), "0"][:2])
        best = max(best, (major, minor))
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
