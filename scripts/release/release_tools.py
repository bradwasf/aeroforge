#!/usr/bin/env python3
"""Checks used by the local release pipeline ``scripts/release.sh`` (docs/release.md).

Standard library only, except ``verify-minisig`` (needs ``cryptography``; run it with
``uv run --no-project --with cryptography``). Every subcommand prints what it found and exits
0 when the check passes, 1 when it fails and 2 on a usage error.

    release_tools.py versions --tag v0.2.0 [--root R]         # tag == Cargo == pyproject == tauri
    release_tools.py gate-log --log F --commit SHA             # a passing full gate on SHA
    release_tools.py bundling-check [--root R]                 # issue #60's check is present
    release_tools.py verify-sums --dir D                       # SHA256SUMS covers D exactly
    release_tools.py summary --dir D                           # file, size, SHA-256 (verified)
    release_tools.py verify-minisig --file F --sig F.minisig --pubkey P
    release_tools.py import-dir --dir D --version V --commit SHA [--release]  # a VM build to import
    release_tools.py remote-tag --tag T --commit SHA [--remote origin]        # tag on origin at SHA
    release_tools.py lifecycle-report --report F --commit SHA  # a complete, passing lifecycle run
    release_tools.py release-notes --notes F --out F2 [--skip-lifecycle REASON]

``versions`` reads the three manifests the release names (``Cargo.toml`` workspace version,
``pyproject.toml`` project version in its PEP 440 spelling, ``desktop/src-tauri/tauri.conf.json``)
itself, independently of ``scripts/version.py``, and also runs ``version.py check`` (which
covers every other location, the lock files included). Both must agree.

``gate-log`` accepts only a log written by ``scripts/release/gate.sh``: its header names the
commit and says the tree was clean, the mode was ``full`` and the environment variables that
change pytest's scope were cleared (``pytest-env: cleared``); its last line is ``EXIT=0`` and the
gate printed ``All checks passed.``. Any other log is refused, because nothing else ties a gate
run to a commit.

``lifecycle-report`` accepts only the JSON report of a complete ``desktop/scripts/lifecycle_test.py``
run (stages build, prepare and run; no ``--only`` filter) on a clean tree at the release commit,
with at least one result and no failure. ``release.sh --publish`` creates the draft only with
such a report, or with ``--skip-lifecycle REASON``, which ``release-notes`` writes into the
draft's release notes.
"""

from __future__ import annotations

import argparse
import ast
import base64
import hashlib
import json
import re
import subprocess
import sys
import tomllib
from collections.abc import Sequence
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SUMS = "SHA256SUMS"
SUMS_SIG = "SHA256SUMS.minisig"
# The SemVer forms accepted by scripts/version.py (pre-releases: -alpha.N, -beta.N, -rc.N only)
SEMVER_RE = re.compile(
    r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-(alpha|beta|rc)\.(0|[1-9]\d*))?$"
)
_PEP440_PRE = {"alpha": "a", "beta": "b", "rc": "rc"}
# sha256sum's text format: 64 lowercase hex digits, two spaces (or space + "*" for binary mode),
# then a plain file name. Release assets live in one flat directory, so a name with a "/" (or a
# "." / ".." name) is refused rather than resolved.
SUMS_LINE_RE = re.compile(r"^([0-9a-f]{64}) [ *](.+)$")
GATE_HEADER = "# aeroforge release gate"


class CheckError(Exception):
    """A release check failed; the message says what and where."""


# --- version consistency --------------------------------------------------------------------


def pep440(semver: str) -> str:
    """SemVer → PEP 440 (``1.2.0-beta.3`` → ``1.2.0b3``); raises CheckError for other forms."""
    m = SEMVER_RE.match(semver)
    if not m:
        raise CheckError(f"{semver!r} is not an accepted version (MAJOR.MINOR.PATCH[-alpha|beta|rc.N])")
    major, minor, patch, label, num = m.groups()
    base = f"{major}.{minor}.{patch}"
    return base if label is None else f"{base}{_PEP440_PRE[label]}{num}"


def manifest_versions(root: Path) -> dict[str, str]:
    """The version each release manifest states, read directly from the files."""
    out: dict[str, str] = {}
    out["VERSION"] = (root / "VERSION").read_text(encoding="utf-8").strip()
    cargo = tomllib.loads((root / "Cargo.toml").read_text(encoding="utf-8"))
    out["Cargo.toml"] = str(cargo.get("workspace", {}).get("package", {}).get("version", ""))
    py = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    out["pyproject.toml"] = str(py.get("project", {}).get("version", ""))
    tauri = json.loads((root / "desktop" / "src-tauri" / "tauri.conf.json").read_text(encoding="utf-8"))
    out["desktop/src-tauri/tauri.conf.json"] = str(tauri.get("version", ""))
    return out


def version_errors(root: Path, tag: str) -> list[str]:
    """Every way ``tag`` disagrees with the manifests (empty list: consistent)."""
    errors: list[str] = []
    try:
        found = manifest_versions(root)
    except (OSError, ValueError, tomllib.TOMLDecodeError) as e:
        return [f"cannot read the version manifests: {e}"]
    version = found["VERSION"]
    try:
        want_py = pep440(version)
    except CheckError as e:
        return [f"VERSION: {e}"]
    if tag != f"v{version}":
        errors.append(f"tag {tag!r} does not match VERSION {version!r} (expected 'v{version}')")
    for name in ("Cargo.toml", "desktop/src-tauri/tauri.conf.json"):
        if found[name] != version:
            errors.append(f"{name}: version {found[name]!r} != VERSION {version!r}")
    if found["pyproject.toml"] != want_py:
        errors.append(f"pyproject.toml: version {found['pyproject.toml']!r} != {want_py!r} "
                      f"(PEP 440 spelling of {version!r})")
    return errors


def version_py_errors(root: Path) -> list[str]:
    """``scripts/version.py check`` (every location, lock files included) on ``root``."""
    script = root / "scripts" / "version.py"
    p = subprocess.run([sys.executable, "-I", str(script), "--root", str(root), "check"],
                       capture_output=True, text=True)
    if p.returncode == 0:
        return []
    return [line for line in (p.stderr + p.stdout).splitlines() if line.strip()] or [
        f"version.py check exited {p.returncode}"]


# --- gate log --------------------------------------------------------------------------------


def gate_log_errors(text: str, commit: str) -> list[str]:
    """Why ``text`` is not a passing full gate log for ``commit`` (empty list: it is)."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != GATE_HEADER:
        return [f"not a release gate log (first line must be {GATE_HEADER!r}; "
                "write one with scripts/release/gate.sh)"]
    header: dict[str, str] = {}
    errors = []
    for line in lines[1:]:
        if not line.startswith("# "):
            break
        key, _, value = line[2:].partition(":")
        if key.strip() in header:
            errors.append(f"header field {key.strip()!r} appears more than once")
        header[key.strip()] = value.strip()
    if sum(1 for line in lines if line.strip() == GATE_HEADER) != 1:
        errors.append("more than one gate header (logs appended together)")
    if sum(1 for line in lines if line.strip().startswith("EXIT=")) != 1:
        errors.append("not exactly one EXIT= line (logs appended together)")
    if header.get("commit") != commit:
        errors.append(f"gate ran on commit {header.get('commit')!r}, not {commit!r}")
    if header.get("tree-clean") != "yes":
        errors.append("gate ran on a working tree with uncommitted changes")
    if header.get("mode") != "full":
        errors.append(f"gate mode is {header.get('mode')!r}, not 'full'")
    if header.get("pytest-env") != "cleared":
        errors.append("the log does not record that pytest's scope variables (PYTEST_ADDOPTS, ...) "
                      "were cleared ('# pytest-env: cleared'; write it with the current gate.sh)")
    tail = [line for line in lines if line.strip()]
    if not tail or tail[-1].strip() != "EXIT=0":
        errors.append(f"last line is {tail[-1].strip() if tail else ''!r}, not 'EXIT=0'")
    pass_count = sum(1 for line in lines if line.strip() == "All checks passed.")
    if pass_count == 0:
        errors.append("the gate did not print 'All checks passed.'")
    elif pass_count > 1:
        errors.append("more than one 'All checks passed.' line (spoofed or appended log)")
    elif len(tail) < 2 or tail[-2].strip() != "All checks passed.":
        errors.append("'All checks passed.' must appear immediately before 'EXIT=0'")
    return errors


def import_meta_errors(text: str, version: str, commit: str, release: bool) -> list[str]:
    """Why a target build's ``meta/build-<triple>.txt`` may not be imported (empty list: it may).

    The fields are written by ``build_target.sh`` itself, so this catches a stale or dirty build
    (e.g. on the Windows VM), not a deliberately forged file.
    """
    meta: dict[str, str] = {}
    for line in text.splitlines():
        key, sep, value = line.partition("=")
        if sep:
            meta[key.strip()] = value.strip()
    errors = []
    if meta.get("version") != version:
        errors.append(f"built for version {meta.get('version')!r}, not {version!r}")
    if release:
        if meta.get("test_key") != "0":
            errors.append("a TEST build cannot go into a release")
        if meta.get("commit") != commit:
            errors.append(f"built from commit {meta.get('commit')!r}, not the tag's commit {commit!r}")
        if meta.get("tree_clean") not in ("yes", "archive"):
            errors.append(f"not built from a clean tree (tree_clean={meta.get('tree_clean')!r})")
        if meta.get("components_bundle") != "yes":
            errors.append("built without the components bundle")
    return errors


def import_dir_errors(d: Path, version: str, commit: str, release: bool) -> tuple[str | None, list[str]]:
    """``(triple, errors)`` for a target build to import (``release.sh --import DIR``): ``DIR``
    holds ``assets/`` with exactly one ``artifacts-<triple>.json`` and ``meta/`` with that
    target's ``build-<triple>.txt``, which :func:`import_meta_errors` accepts. ``release.sh`` runs
    this in its preflight (``--plan`` too), so a stale or dirty VM build is refused before the
    gate and the builds, and again before it copies the files (issue #83)."""
    if not (d / "assets").is_dir() or not (d / "meta").is_dir():
        return None, [f"{d}: needs assets/ and meta/ (build_target.sh --out DIR/assets --meta DIR/meta)"]
    arts = sorted((d / "assets").glob("artifacts-*.json"))
    if len(arts) != 1:
        return None, [f"{d}/assets: needs exactly one artifacts-<target>.json, found "
                      f"{[a.name for a in arts]}"]
    triple = arts[0].name[len("artifacts-"):-len(".json")]
    bt = d / "meta" / f"build-{triple}.txt"
    if not bt.is_file():
        return triple, [f"{d}: no meta/build-{triple}.txt"]
    errors = import_meta_errors(bt.read_text(encoding="utf-8", errors="replace"), version, commit, release)
    return triple, [f"{d} ({triple}): {e}" for e in errors]


# --- the tag on the remote (--publish) ----------------------------------------------------------


def remote_tag_commit(tag: str, remote: str = "origin", cwd: Path = REPO_ROOT) -> str | None:
    """The commit ``tag`` names on ``remote`` (an annotated tag's peeled ``^{}`` entry, else the
    tag itself), or ``None`` if the remote has no such tag. Raises ``CheckError`` when the remote
    cannot be listed. Reads only (``git ls-remote``); never creates or pushes a tag."""
    import os

    ref = f"refs/tags/{tag}"
    try:
        out = subprocess.run(["git", "ls-remote", "--tags", remote, ref, ref + "^{}"], cwd=cwd,
                             capture_output=True, text=True, check=True,
                             env={**os.environ, "GIT_TERMINAL_PROMPT": "0"}).stdout
    except (OSError, subprocess.CalledProcessError) as e:
        detail = getattr(e, "stderr", "") or str(e)
        raise CheckError(f"cannot list the tags of {remote}: {detail.strip()}") from None
    refs = {}
    for line in out.splitlines():
        sha, sep, name = line.partition("\t")
        if sep:
            refs[name.strip()] = sha.strip()
    return refs.get(ref + "^{}") or refs.get(ref)


def remote_tag_errors(tag: str, commit: str, remote: str = "origin", cwd: Path = REPO_ROOT) -> list[str]:
    """Why ``tag`` is not on ``remote`` at ``commit`` (empty list: it is). ``release.sh
    --publish`` checks this in its preflight, before the gate and the builds, and again just
    before it uploads (issue #83)."""
    try:
        found = remote_tag_commit(tag, remote, cwd)
    except CheckError as e:
        return [str(e)]
    if found != commit:
        return [f"the tag {tag} is not on {remote} at {commit} (found: {found or 'none'}). "
                f"Push it yourself: git push {remote} {tag}"]
    return []


# --- bundling policy (issue #60) ----------------------------------------------------------------


def _defines(path: Path, name: str) -> bool:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return any(isinstance(n, ast.FunctionDef) and n.name == name for n in tree.body)


def _calls(path: Path, name: str) -> bool:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for n in ast.walk(tree):
        if isinstance(n, ast.Call):
            f = n.func
            if (isinstance(f, ast.Attribute) and f.attr == name) or (isinstance(f, ast.Name) and f.id == name):
                return True
    return False


def bundling_check_status(root: Path) -> tuple[bool, str]:
    """Whether issue #60's installer bundling check is in this tree, and how it was found.

    The check is ``license_audit.bundle_blockers`` (fix/installer-bundling), applied by
    ``desktop/scripts/installer_notices.py`` for every target: present means the function is
    defined and installer_notices calls it, so each target build fails on a package the policy
    does not clear for bundling.
    """
    la = root / "scripts" / "license_audit.py"
    notices = root / "desktop" / "scripts" / "installer_notices.py"
    if not la.is_file() or not notices.is_file():
        return False, "scripts/license_audit.py or desktop/scripts/installer_notices.py is missing"
    if not _defines(la, "bundle_blockers"):
        return False, "scripts/license_audit.py has no bundle_blockers() (issue #60 not merged)"
    if not _calls(notices, "bundle_blockers"):
        return False, "installer_notices.py does not call bundle_blockers() (issue #60 not merged)"
    return True, "license_audit.bundle_blockers() is defined and installer_notices.py applies it"


# --- checksums -------------------------------------------------------------------------------


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def parse_sums(text: str) -> dict[str, str]:
    """``SHA256SUMS`` text → {name: hex digest}. Raises CheckError on any malformed line."""
    out: dict[str, str] = {}
    for i, line in enumerate(text.splitlines(), 1):
        m = SUMS_LINE_RE.match(line)
        if not m:
            raise CheckError(f"{SUMS} line {i} is malformed: {line!r}")
        digest, name = m.groups()
        if "/" in name or "\\" in name or name in (".", "..") or name != name.strip():
            raise CheckError(f"{SUMS} line {i}: {name!r} is not a plain file name")
        if name in out:
            raise CheckError(f"{SUMS} line {i}: {name!r} is listed twice")
        out[name] = digest
    if not out:
        raise CheckError(f"{SUMS} is empty")
    return out


def sums_errors(d: Path) -> list[str]:
    """Every file of ``d`` (except SHA256SUMS and its signature) is listed and matches, and every
    listed file exists. Subdirectories are refused: release assets are one flat directory."""
    sums = d / SUMS
    if not sums.is_file():
        return [f"no {SUMS} in {d}"]
    try:
        listed = parse_sums(sums.read_text(encoding="utf-8"))
    except (CheckError, UnicodeDecodeError) as e:
        return [str(e)]
    errors = []
    present = set()
    for p in sorted(d.iterdir()):
        if p.is_symlink() or not p.is_file():
            errors.append(f"{p.name}: not a regular file (assets must be plain files)")
            continue
        if p.name in (SUMS, SUMS_SIG):
            continue
        present.add(p.name)
        if p.name not in listed:
            errors.append(f"{p.name}: not listed in {SUMS}")
        elif sha256_file(p) != listed[p.name]:
            errors.append(f"{p.name}: SHA-256 differs from {SUMS}")
    for name in sorted(set(listed) - present):
        errors.append(f"{name}: listed in {SUMS} but not in {d}")
    return errors


def summary_lines(d: Path) -> list[str]:
    """``<sha256>  <size>  <name>`` for every asset, after ``sums_errors`` found nothing."""
    errors = sums_errors(d)
    if errors:
        raise CheckError("; ".join(errors))
    listed = parse_sums((d / SUMS).read_text(encoding="utf-8"))
    out = [f"{digest}  {(d / name).stat().st_size:>12}  {name}" for name, digest in sorted(listed.items())]
    for extra in (SUMS, SUMS_SIG):
        if (d / extra).is_file():
            out.append(f"{sha256_file(d / extra)}  {(d / extra).stat().st_size:>12}  {extra}")
    return out


# --- minisign signature of SHA256SUMS ------------------------------------------------------------


def verify_minisig(data: bytes, sig_text: str, pub_text: str) -> str:
    """Verify a minisign signature (``.minisig`` text) with a minisign public key (``.pub`` text).

    Uses the project's independent minisign verifier ``desktop/scripts/verify_release.py``
    (Ed25519, legacy ``Ed`` and pre-hashed ``ED``, trusted comment included), which takes the
    Tauri spelling: the base64 of the files' text. Returns the trusted comment.
    """
    sys.path.insert(0, str(REPO_ROOT / "desktop" / "scripts"))
    try:
        import verify_release as vr  # needs cryptography: imported only by this subcommand
    finally:
        sys.path.pop(0)
    try:
        key_id, pk = vr.load_pubkey(base64.b64encode(pub_text.encode()).decode())
        return vr.verify_sig(data, base64.b64encode(sig_text.encode()).decode(), key_id, pk)
    except (ValueError, IndexError) as e:
        raise CheckError(f"signature check failed: {e}") from None


# --- CLI ------------------------------------------------------------------------------------------


# --- lifecycle report (release.sh --publish) ---------------------------------------------------


LIFECYCLE_STAGES = ["build", "prepare", "run"]


def lifecycle_report_errors(text: str, commit: str) -> list[str]:
    """Why ``text`` is not the report of a complete, passing lifecycle run on ``commit``."""
    try:
        r = json.loads(text)
    except ValueError:
        return ["not a lifecycle report (not JSON; write one with desktop/scripts/lifecycle_test.py "
                "--report FILE)"]
    if not isinstance(r, dict) or not isinstance(r.get("results"), list):
        return ["not a lifecycle report (no results list)"]
    errors = []
    if r.get("commit") != commit:
        errors.append(f"lifecycle test ran on commit {r.get('commit')!r}, not {commit!r}")
    if r.get("tree_clean") is not True:
        errors.append("lifecycle test ran on a working tree with uncommitted changes")
    if sorted(r.get("stages") or []) != sorted(LIFECYCLE_STAGES):
        errors.append(f"lifecycle stages {r.get('stages')!r}, not all of {LIFECYCLE_STAGES}")
    if r.get("only"):
        errors.append(f"lifecycle run limited to {r.get('only')!r} (--only)")
    failed = [x.get("id", "?") for x in r["results"] if not (isinstance(x, dict) and x.get("pass") is True)]
    if failed:
        errors.append(f"{len(failed)} lifecycle case(s) failed: {', '.join(map(str, failed[:10]))}")
    if not r["results"]:
        errors.append("the report has no results")
    if r.get("failed") != len(failed) or r.get("passed") != len(r["results"]) - len(failed):
        errors.append("the report's passed/failed counts do not match its results")
    return errors


def release_notes(notes: str, skip_lifecycle: str | None) -> str:
    """The draft release's notes: the committed notes, plus the reason when the lifecycle gate
    was skipped (``release.sh --skip-lifecycle``), so the skip is visible on the release."""
    if skip_lifecycle is None:
        return notes
    reason = " ".join(skip_lifecycle.split())
    if not reason:
        raise ValueError("--skip-lifecycle needs a reason")
    return (notes.rstrip("\n") + "\n\n## Release checks\n\n"
            "The update lifecycle test (desktop/scripts/lifecycle_test.py) was **not run** for this "
            f"release. Reason given by the maintainer: {reason}\n")


def _report(errors: list[str], ok: str) -> int:
    for e in errors:
        print(f"FAIL: {e}", file=sys.stderr)
    if not errors:
        print(ok)
    return 1 if errors else 0


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("versions", help="tag matches VERSION, Cargo, pyproject and tauri")
    v.add_argument("--tag", required=True)
    v.add_argument("--root", type=Path, default=REPO_ROOT)
    g = sub.add_parser("gate-log", help="the log is a passing full gate on the commit")
    g.add_argument("--log", type=Path, required=True)
    g.add_argument("--commit", required=True)
    im = sub.add_parser("import-meta", help="an imported target build matches this release")
    im.add_argument("--file", type=Path, required=True)
    im.add_argument("--version", required=True)
    im.add_argument("--commit", required=True)
    im.add_argument("--release", action="store_true", help="a release (not a TEST build)")
    idr = sub.add_parser("import-dir", help="a target build directory to import matches this release")
    idr.add_argument("--dir", type=Path, required=True)
    idr.add_argument("--version", required=True)
    idr.add_argument("--commit", required=True)
    idr.add_argument("--release", action="store_true", help="a release (not a TEST build)")
    rtg = sub.add_parser("remote-tag", help="the tag is on the remote at the commit")
    rtg.add_argument("--tag", required=True)
    rtg.add_argument("--commit", required=True)
    rtg.add_argument("--remote", default="origin")
    b = sub.add_parser("bundling-check", help="issue #60's bundling check is present")
    b.add_argument("--root", type=Path, default=REPO_ROOT)
    s = sub.add_parser("verify-sums", help="SHA256SUMS covers the directory exactly")
    s.add_argument("--dir", type=Path, required=True)
    m = sub.add_parser("summary", help="verified file list with sizes and SHA-256")
    m.add_argument("--dir", type=Path, required=True)
    lr = sub.add_parser("lifecycle-report", help="a complete, passing lifecycle run on the commit")
    lr.add_argument("--report", type=Path, required=True)
    lr.add_argument("--commit", required=True)
    rn = sub.add_parser("release-notes", help="the draft's notes (records a skipped lifecycle test)")
    rn.add_argument("--notes", type=Path, required=True)
    rn.add_argument("--out", type=Path, required=True)
    rn.add_argument("--skip-lifecycle", default=None)
    k = sub.add_parser("verify-minisig", help="check a minisign signature")
    k.add_argument("--file", type=Path, required=True)
    k.add_argument("--sig", type=Path, required=True)
    k.add_argument("--pubkey", type=Path, required=True)
    args = ap.parse_args(argv)

    if args.cmd == "versions":
        root = args.root.resolve()
        errors = version_errors(root, args.tag) + version_py_errors(root)
        found = manifest_versions(root) if not errors else {}
        return _report(errors, f"{args.tag}: " + ", ".join(f"{k}={v}" for k, v in found.items()))
    if args.cmd == "gate-log":
        if not args.log.is_file():
            return _report([f"no gate log at {args.log}"], "")
        text = args.log.read_text(encoding="utf-8", errors="replace")
        return _report(gate_log_errors(text, args.commit), f"gate log {args.log}: full gate passed on {args.commit}")
    if args.cmd == "lifecycle-report":
        if not args.report.is_file():
            return _report([f"no lifecycle report at {args.report}"], "")
        text = args.report.read_text(encoding="utf-8", errors="replace")
        return _report(lifecycle_report_errors(text, args.commit),
                       f"lifecycle report {args.report}: complete run passed on {args.commit}")
    if args.cmd == "release-notes":
        try:
            out = release_notes(args.notes.read_text(encoding="utf-8"), args.skip_lifecycle)
        except ValueError as e:
            return _report([str(e)], "")
        args.out.write_text(out, encoding="utf-8")
        return _report([], f"release notes written to {args.out}")
    if args.cmd == "import-meta":
        if not args.file.is_file():
            return _report([f"no build metadata at {args.file}"], "")
        text = args.file.read_text(encoding="utf-8", errors="replace")
        return _report(import_meta_errors(text, args.version, args.commit, args.release),
                       f"{args.file}: build matches {args.version} at {args.commit}")
    if args.cmd == "import-dir":
        triple, errors = import_dir_errors(args.dir, args.version, args.commit, args.release)
        return _report(errors, f"{args.dir}: {triple} build matches {args.version} at {args.commit}")
    if args.cmd == "remote-tag":
        return _report(remote_tag_errors(args.tag, args.commit, args.remote, Path.cwd()),
                       f"{args.tag} is on {args.remote} at {args.commit}")
    if args.cmd == "bundling-check":
        ok, why = bundling_check_status(args.root.resolve())
        print(why)
        return 0 if ok else 1
    if args.cmd == "verify-sums":
        return _report(sums_errors(args.dir), f"{SUMS}: every file in {args.dir} is listed and matches")
    if args.cmd == "summary":
        try:
            print("\n".join(summary_lines(args.dir)))
        except CheckError as e:
            return _report([str(e)], "")
        return 0
    if args.cmd == "verify-minisig":
        try:
            trusted = verify_minisig(args.file.read_bytes(), args.sig.read_text(encoding="utf-8"),
                                     args.pubkey.read_text(encoding="utf-8"))
        except (CheckError, OSError, UnicodeDecodeError) as e:
            return _report([str(e)], "")
        print(f"{args.sig.name}: valid signature of {args.file.name} by {args.pubkey}; "
              f"trusted comment: {trusted}")
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
