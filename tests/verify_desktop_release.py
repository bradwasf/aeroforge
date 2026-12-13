"""Independent verification of the T21 release pipeline (validation/reports/desktop-verification.md §1.5).

Static review of ``.github/workflows/release.yml`` (never run), the maintainer's verifier
``desktop/scripts/verify_release.py`` and ``promote_beta.py``'s version order.

Expectations were committed before these tests ran (E5.1-E5.8, E1.18). Signing material here is
a THROWAWAY Ed25519 key generated in memory per test with ``cryptography``; it is never written
to disk or printed. Defects are strict xfails named DV-n (see the report's defect table).
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

REPO = Path(__file__).resolve().parent.parent
WORKFLOW = REPO / ".github" / "workflows" / "release.yml"
sys.path.insert(0, str(REPO / "desktop" / "scripts"))
import promote_beta  # noqa: E402
import verify_release  # noqa: E402


# ---------------------------------------------------------------------------------------------
# throwaway minisign (Ed25519, "ED" = BLAKE2b-512 pre-hashed), in memory only
# ---------------------------------------------------------------------------------------------
class ThrowawayKey:
    def __init__(self) -> None:
        self.sk = Ed25519PrivateKey.generate()
        self.key_id = os.urandom(8)

    def pubkey_text(self) -> str:
        from cryptography.hazmat.primitives import serialization

        pk = self.sk.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
        body = base64.b64encode(b"Ed" + self.key_id + pk).decode()
        text = f"untrusted comment: verify_desktop throwaway key\n{body}\n"
        return base64.b64encode(text.encode()).decode()

    def sign(self, data: bytes, trusted: str) -> str:
        sig = self.sk.sign(hashlib.blake2b(data, digest_size=64).digest())
        glob = self.sk.sign(sig + trusted.encode())
        text = (f"untrusted comment: signature from verify_desktop throwaway key\n"
                f"{base64.b64encode(b'ED' + self.key_id + sig).decode()}\n"
                f"trusted comment: {trusted}\n{base64.b64encode(glob).decode()}\n")
        return base64.b64encode(text.encode()).decode()


def release_dir(tmp: Path, key: ThrowawayKey, *, file_version: str, signed_version: str,
                manifest_version: str, name: str | None = None) -> tuple[Path, str]:
    d = tmp / "rel"
    d.mkdir()
    name = name or f"AeroForge_{file_version}_aarch64.app.tar.gz"
    art = d / name
    art.write_bytes(os.urandom(4096))
    trusted = f"timestamp:1765400000\tfile:{name}\tversion:{signed_version}"
    sig = key.sign(art.read_bytes(), trusted)
    (d / f"{name}.sig").write_text(sig)
    base = f"https://github.com/bradwasf/aeroforge/releases/download/v{manifest_version}/"
    (d / "latest.json").write_text(json.dumps({
        "version": manifest_version, "notes": "x", "pub_date": "2026-12-10T00:00:00Z",
        "platforms": {"darwin-aarch64": {"url": base + name, "signature": sig}}}))
    sums = [f"{hashlib.sha256(f.read_bytes()).hexdigest()}  {f.name}"
            for f in sorted(d.iterdir()) if f.is_file()]
    (d / "SHA256SUMS").write_text("\n".join(sums) + "\n")
    return d, base


# ---------------------------------------------------------------------------------------------
# E5.8 verify_release.py
# ---------------------------------------------------------------------------------------------
def test_verify_release_accepts_a_correct_release(tmp_path):
    """Positive control: a release signed for its own version verifies."""
    k = ThrowawayKey()
    d, base = release_dir(tmp_path, k, file_version="0.2.0", signed_version="0.2.0",
                          manifest_version="0.2.0")
    assert verify_release.verify_dir(d, "0.2.0", base, k.pubkey_text()) == []


def test_verify_release_rejects_a_wrong_key_and_a_modified_file(tmp_path):
    k, other = ThrowawayKey(), ThrowawayKey()
    d, base = release_dir(tmp_path, k, file_version="0.2.0", signed_version="0.2.0",
                          manifest_version="0.2.0")
    assert any("signed by key" in e for e in verify_release.verify_dir(d, "0.2.0", base, other.pubkey_text()))
    art = next(d.glob("*.tar.gz"))
    b = bytearray(art.read_bytes())
    b[100] ^= 1
    art.write_bytes(bytes(b))
    errs = verify_release.verify_dir(d, "0.2.0", base, k.pubkey_text())
    assert any("does not verify" in e for e in errs) and any("SHA256SUMS" in e for e in errs)


def test_verify_release_catches_a_wrong_signed_version_when_the_name_lacks_the_version(tmp_path):
    """Control for DV-3: without the version in the file name the substring test does work."""
    k = ThrowawayKey()
    d, base = release_dir(tmp_path, k, file_version="x", signed_version="0.1.0",
                          manifest_version="0.2.0", name="update.app.tar.gz")
    errs = verify_release.verify_dir(d, "0.2.0", base, k.pubkey_text())
    assert any("does not name version 0.2.0" in e for e in errs), errs


def test_verify_release_rejects_an_artifact_signed_for_another_version(tmp_path):
    k = ThrowawayKey()
    d, base = release_dir(tmp_path, k, file_version="0.2.0", signed_version="0.1.0",
                          manifest_version="0.2.0")
    errs = verify_release.verify_dir(d, "0.2.0", base, k.pubkey_text())
    assert errs, "a release whose signatures bind version 0.1.0 verified as 0.2.0"


def test_verify_release_rejects_a_prerelease_signature_for_the_stable_version(tmp_path):
    k = ThrowawayKey()
    d, base = release_dir(tmp_path, k, file_version="x", signed_version="0.1.0-beta.1",
                          manifest_version="0.1.0", name="update.app.tar.gz")
    errs = verify_release.verify_dir(d, "0.1.0", base, k.pubkey_text())
    # round 2 (report §3.2, T-1): since the platform/file-name binding, this release also fails
    # for its name, so a bare `assert errs` no longer guards DV-3; check the version error itself
    assert any("does not name version 0.1.0" in e for e in errs), errs


# ---------------------------------------------------------------------------------------------
# E1.18 promote_beta's order = SemVer §11
# ---------------------------------------------------------------------------------------------
def test_promote_beta_order_is_semver_precedence():
    # SemVer 2.0.0 §11 example chain, plus numeric-vs-lexical and rc after beta
    chain = ["1.0.0-alpha", "1.0.0-alpha.1", "1.0.0-alpha.beta", "1.0.0-beta", "1.0.0-beta.2",
             "1.0.0-beta.11", "1.0.0-rc.1", "1.0.0", "1.0.1-beta.1", "1.0.1", "1.10.0"]
    keys = [promote_beta.semver_key(v) for v in chain]
    assert keys == sorted(keys) and len(set(keys)) == len(keys)
    for bad in ("1.0", "v1.0.0", "1.0.0+build.1", "1.0.0-beta.1\u200b"):
        with pytest.raises(SystemExit):
            promote_beta.semver_key(bad)
    # E1.17 as committed: "rejected, or treated exactly as the ASCII SemVer value". Python's \d
    # matches fullwidth digits and `$` matches before a final newline; both map to the ASCII value
    # (observation in the report, not a defect under the committed criterion).
    for odd in ("\uff11.0.0", "1.0.0\n"):
        assert promote_beta.semver_key(odd) == promote_beta.semver_key("1.0.0")


# ---------------------------------------------------------------------------------------------
# E5.x workflow, static (the workflow is never run here)
# ---------------------------------------------------------------------------------------------
@pytest.fixture(scope="module")
def wf() -> dict:
    doc = yaml.safe_load(WORKFLOW.read_text())
    doc["on"] = doc.pop(True, doc.get("on"))  # YAML 1.1 reads the key `on` as boolean True
    return doc


def test_triggers_are_tags_and_dispatch_only(wf):
    assert set(wf["on"]) == {"push", "workflow_dispatch"}
    assert set(wf["on"]["push"]) == {"tags"}


def test_top_level_permissions_empty_and_least_privilege_per_job(wf):
    assert wf["permissions"] == {}
    perms = {name: job.get("permissions") for name, job in wf["jobs"].items()}
    # Offline signing policy: no `sign` job; the maintainer signs locally (sign_release.py)
    assert perms == {"verify": {"contents": "read"}, "build": {"contents": "read"},
                     "lifecycle": {"contents": "read"}, "release": {"contents": "write"}}


def test_every_action_is_pinned_to_a_full_sha(wf):
    uses = [s["uses"] for j in wf["jobs"].values() for s in j["steps"] if "uses" in s]
    assert uses and all(re.fullmatch(r"[\w.-]+/[\w.-]+@[0-9a-f]{40}", u) for u in uses), uses


def test_dispatch_can_never_release_and_a_tag_only_drafts(wf):
    cond = wf["jobs"]["release"]["if"]
    assert "github.event_name == 'push'" in cond and "github.ref_type == 'tag'" in cond
    assert sorted(wf["jobs"]["release"]["needs"]) == ["build", "lifecycle"]
    text = WORKFLOW.read_text()
    assert "gh release create" in text and "--draft" in text
    assert "--draft=false" not in text and "gh release edit" not in text


def test_no_job_references_any_secret_or_signing_key(wf):
    """Offline signing policy (removes DV-1 and DV-6 by construction): the workflow reads no secret at
    all; the minisign key exists only on the maintainer's machine."""
    text = WORKFLOW.read_text()
    assert not re.search(r"\bsecrets\.[A-Za-z_]", text), "a secrets.<NAME> expression"
    for name, job in wf["jobs"].items():
        blob = json.dumps(job)
        assert "TAURI_SIGNING_PRIVATE_KEY" not in blob, name
        assert "signer sign" not in blob and "--key-file" not in blob, name


def test_no_attacker_controlled_expression_in_shell(wf):
    """Tag names, refs, PR/issue text and VERSION never reach a `run:` through `${{ }}`."""
    risky = re.compile(r"\$\{\{\s*(github\.(event|head_ref|ref_name|ref)\b|inputs\.)")
    for name, job in wf["jobs"].items():
        for s in job["steps"]:
            assert not risky.search(s.get("run", "")), (name, s.get("name"))


def test_uv_run_builds_the_project_with_the_callers_environment(tmp_path):
    """Fact behind DV-1: `uv run` in a project syncs it, which runs the project's build backend
    (for AeroForge: maturin -> cargo -> every dependency's build script) with the caller's
    environment. Shown with an in-tree backend that records the variable names it can see."""
    uv = shutil.which("uv")
    assert uv, "uv is on PATH in the gate"
    proj = tmp_path / "probe"
    proj.mkdir()
    (proj / "pyproject.toml").write_text(
        '[build-system]\nrequires = []\nbuild-backend = "probe_backend"\nbackend-path = ["."]\n'
        '[project]\nname = "probe"\nversion = "0.0.0"\nrequires-python = ">=3.12"\n')
    seen = tmp_path / "seen.txt"
    (proj / "probe_backend.py").write_text(f'''
import os, zipfile, base64, hashlib
def _w(d, editable=False):
    os.makedirs(d, exist_ok=True)
    with open({str(seen)!r}, "a") as f:
        f.write("\\n".join(sorted(k for k in os.environ if "SIGNING" in k)) + "\\n")
    name = "probe-0.0.0-py3-none-any.whl"
    di = "probe-0.0.0.dist-info"
    files = {{di + "/METADATA": b"Metadata-Version: 2.1\\nName: probe\\nVersion: 0.0.0\\n",
             di + "/WHEEL": b"Wheel-Version: 1.0\\nGenerator: probe\\nRoot-Is-Purelib: true\\nTag: py3-none-any\\n"}}
    rec = [p + ",sha256=" + base64.urlsafe_b64encode(hashlib.sha256(b).digest()).rstrip(b"=").decode() + "," + str(len(b)) for p, b in files.items()]
    files[di + "/RECORD"] = ("\\n".join(rec + [di + "/RECORD,,"]) + "\\n").encode()
    with zipfile.ZipFile(os.path.join(d, name), "w") as z:
        for p, b in files.items(): z.writestr(p, b)
    return name
def build_wheel(d, config_settings=None, metadata_directory=None): return _w(d)
def build_editable(d, config_settings=None, metadata_directory=None): return _w(d, True)
def get_requires_for_build_wheel(config_settings=None): return []
def get_requires_for_build_editable(config_settings=None): return []
''')
    env = {k: v for k, v in os.environ.items() if not k.startswith(("VIRTUAL_ENV", "UV_"))}
    env["TAURI_SIGNING_PRIVATE_KEY"] = "not-a-key-only-a-marker"  # a marker, never a real key
    r = subprocess.run([uv, "run", "--no-cache", "--offline", "python", "-c", "pass"], cwd=proj,
                       env=env, capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr[-2000:]
    assert "TAURI_SIGNING_PRIVATE_KEY" in seen.read_text()


def test_no_step_with_signing_material_builds_the_project(wf):
    """DV-1, now by construction: no workflow step holds a signing key, and the release job
    that assembles the draft runs a bare ``python3 -I`` (no ``uv run``, so no project build)."""
    release_runs = [s.get("run", "") for s in wf["jobs"]["release"]["steps"]]
    assert any("python3 -I desktop/scripts/make_release.py --unsigned" in r for r in release_runs)
    assert not any(re.search(r"\buv run\b", r) for r in release_runs)
    signer = (REPO / "scripts" / "release" / "sign_release.py").read_text()
    assert "--no-project" in signer, "sign_release.py documents running outside the project env"


def test_platform_signing_secrets_are_not_in_the_workflow(wf):
    """DV-6, now by construction: platform code signing is not done in CI at all."""
    for name, job in wf["jobs"].items():
        assert not any("secrets." in str(v) for v in job.get("env", {}).values()), name
        for st in job["steps"]:
            assert not any("secrets." in str(v) for v in st.get("env", {}).values()), (name, st.get("name"))
    text = WORKFLOW.read_text()
    for name in ("APPLE_CERTIFICATE", "WINDOWS_CERTIFICATE", "APPIMAGE_GPG_KEY", "APPLE_API_KEY"):
        assert name not in text, name


def test_bundled_resources_are_made_not_group_or_world_writable(wf):
    """MH-3: the bundle step removes group/other write permission from the UI and runtime."""
    steps = wf["jobs"]["build"]["steps"]
    i_chmod = next(i for i, st in enumerate(steps) if "chmod -R go-w" in st.get("run", ""))
    i_build = next(i for i, st in enumerate(steps) if "tauri build" in st.get("run", ""))
    assert i_chmod < i_build
    assert "web/dist" in steps[i_chmod]["run"] and "desktop/runtime" in steps[i_chmod]["run"]
