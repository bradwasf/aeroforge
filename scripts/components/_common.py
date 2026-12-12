"""Shared helpers for the component build scripts (design §10). Build hosts only."""

from __future__ import annotations

import hashlib
import json
import platform
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "python"))
sys.path.insert(0, str(ROOT / "scripts"))

import license_audit as la  # noqa: E402

from aeroforge.components.archive import file_sha256  # noqa: E402

PACKAGING = ROOT / "packaging" / "components"
BUILT = PACKAGING / "built"
WORK = ROOT / ".tools" / "components-build"
POLICY = ROOT / "licenses" / "policy.toml"


def now_iso() -> str:
    return datetime.now(UTC).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")


def run(cmd: list[str], **kw: Any) -> subprocess.CompletedProcess[str]:
    print("+", " ".join(cmd), flush=True)
    return subprocess.run(cmd, check=True, text=True, **kw)


def out(cmd: list[str], **kw: Any) -> str:
    return subprocess.run(cmd, check=True, text=True, capture_output=True, **kw).stdout


def load_definition(cid: str) -> dict[str, Any]:
    return json.loads((PACKAGING / f"{cid}.json").read_text())


def fresh_dir(path: Path) -> Path:
    shutil.rmtree(path, ignore_errors=True)
    path.mkdir(parents=True)
    return path


#: Inputs every fragment records besides its own build script and definition (issue #54 F5):
#: the tar writer and the archive helpers decide the artifact bytes, and the platform policy
#: decides ``release_eligible``. An edit to any of them makes the fragment gate ask for a rebuild.
ARTIFACT_INPUTS = ("python/aeroforge/components/publish.py",
                   "python/aeroforge/components/archive.py",
                   "packaging/components/platform-policy.json")


def recorded_inputs(paths: list[str] | tuple[str, ...]) -> list[dict[str, str]]:
    """``{"path", "sha256"}`` of ``paths`` and of :data:`ARTIFACT_INPUTS` (for a fragment)."""
    return [{"path": p, "sha256": file_sha256(ROOT / p)} for p in (*paths, *ARTIFACT_INPUTS)]


def git_commit(ref: str) -> str:
    return out(["git", "-C", str(ROOT), "rev-parse", f"{ref}^{{commit}}"]).strip()


def git_archive(ref: str, paths: list[str], dest: Path) -> list[dict[str, str]]:
    """Extract ``paths`` of ``ref`` into the fresh directory ``dest`` (no checkout).

    Returns ``[{path, sha256, git_blob}]`` for every extracted file, for provenance.
    """
    fresh_dir(dest)
    with tempfile.TemporaryDirectory() as td:
        tar_path = Path(td) / "recipe.tar"
        run(["git", "-C", str(ROOT), "archive", "--format=tar", "-o", str(tar_path), ref, "--", *paths])
        with tarfile.open(tar_path) as tf:
            tf.extractall(dest, filter="data")
    files = []
    blobs = {}
    for line in out(["git", "-C", str(ROOT), "ls-tree", "-r", ref, "--", *paths]).splitlines():
        meta, path = line.split("\t", 1)
        blobs[path] = meta.split()[2]
    for p in sorted(x for x in dest.rglob("*") if x.is_file()):
        rel = p.relative_to(dest).as_posix()
        files.append({"path": rel, "sha256": file_sha256(p), "git_blob": blobs[rel]})
    return files


def download_verified(url: str, sha256: str, dest_dir: Path) -> Path:
    """HTTPS download into a cache, verified against the pinned SHA-256."""
    if not url.startswith("https://"):
        raise SystemExit(f"refusing non-HTTPS URL {url}")
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / url.rsplit("/", 1)[1]
    if not dest.exists() or file_sha256(dest) != sha256:
        print(f"downloading {url}", flush=True)
        req = urllib.request.Request(url, headers={"User-Agent": "aeroforge-components-build/1"})
        part = dest.with_suffix(dest.suffix + ".part")
        with urllib.request.urlopen(req, timeout=60) as r, open(part, "wb") as fh:
            shutil.copyfileobj(r, fh)
        part.replace(dest)
    got = file_sha256(dest)
    if got != sha256:
        dest.unlink()
        raise SystemExit(f"SHA-256 mismatch for {url}: got {got}, expected {sha256}")
    return dest


def policy_sha256() -> str:
    return file_sha256(POLICY)


def override_verdict(ecosystem: str, name: str, version: str, *, distributed: bool = True) -> dict[str, Any]:
    """Licence verdict for a non-Python artifact from its ``[[override]]`` (design §7)."""
    policy = la.Policy.load(POLICY)
    ov = policy.find_override(ecosystem, name, version)
    if ov is None:
        return {"verdict": la.NEEDS_REVIEW, "expression": None,
                "reasons": [f"no [[override]] ecosystem={ecosystem!r} name={name!r} version={version!r}"
                            " in licenses/policy.toml"]}
    v = la.judge(ecosystem, name, version, la.Detection(None, "override", []), policy, distributed)
    return {"verdict": v.status, "expression": v.expression, "reasons": v.reasons}


def builder_facts(tools: dict[str, str]) -> dict[str, Any]:
    return {"host": f"{platform.system()} {platform.release()} {platform.machine()}", "tools": tools}


def write_fragment(name: str, doc: dict[str, Any]) -> Path:
    BUILT.mkdir(parents=True, exist_ok=True)
    path = BUILT / f"{name}.json"
    path.write_text(json.dumps(doc, indent=1, sort_keys=True) + "\n")
    print(f"wrote {path.relative_to(ROOT)}")
    return path


def runtime_python(d: Path) -> Path:
    """A clean venv with exactly AeroForge's locked base dependencies (no extras, no groups).

    Stands in for the pinned desktop runtime in smoke tests, so that imports can only come from
    the component under test (the development venv has the oracle group installed).
    """
    py = d / "bin" / "python"
    if py.exists():
        return py
    req = d.parent / f"{d.name}-requirements.txt"
    req.parent.mkdir(parents=True, exist_ok=True)
    req.write_text(out(["uv", "export", "--frozen", "--no-dev", "--no-emit-project",
                        "--format", "requirements-txt"], cwd=ROOT))
    run(["uv", "venv", "-q", "--python", sys.executable, str(d)])
    run(["uv", "pip", "install", "-q", "--python", str(py), "-r", str(req)])
    return py


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()
