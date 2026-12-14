"""Adversarial checks of the T21 release pipeline.

Static review of the release path (the local pipeline ``scripts/release.sh``, the only one: no
GitHub Actions workflow builds, signs or publishes a release), the maintainer's verifier
``desktop/scripts/verify_release.py`` and ``promote_beta.py``'s version order.

Expectations were committed before these tests ran (E5.1-E5.8, E1.18). Signing material here is
a THROWAWAY Ed25519 key generated in memory per test with ``cryptography``; it is never written
to disk or printed. Defects are strict xfails named DV-n.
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
WORKFLOWS = REPO / ".github" / "workflows"
RELEASE_SH = REPO / "scripts" / "release.sh"
BUILD_TARGET = REPO / "scripts" / "release" / "build_target.sh"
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
    # round 2 (T-1): since the platform/file-name binding, this release also fails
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
    # (an observation, not a defect under the committed criterion).
    for odd in ("\uff11.0.0", "1.0.0\n"):
        assert promote_beta.semver_key(odd) == promote_beta.semver_key("1.0.0")


# ---------------------------------------------------------------------------------------------
# E5.x release path, static: scripts/release.sh is the only release path (the GitHub Actions
# release workflow was removed); the remaining workflows never release, sign or read a secret
# ---------------------------------------------------------------------------------------------
def _workflows() -> dict[str, str]:
    return {p.name: p.read_text() for p in sorted(WORKFLOWS.glob("*.y*ml"))}


def test_no_workflow_releases_signs_or_reads_a_secret():
    """Offline signing policy (removes DV-1 and DV-6 by construction): no workflow creates or edits
    a release, pushes a tag, signs anything or reads a secret; ``release.yml`` is gone."""
    wfs = _workflows()
    assert "release.yml" not in wfs and "release.yaml" not in wfs
    for name, text in wfs.items():
        assert not re.search(r"\bsecrets\.[A-Za-z_]", text), (name, "a secrets.<NAME> expression")
        assert "gh release" not in text and "git push" not in text, name
        for marker in ("TAURI_SIGNING_PRIVATE_KEY", "signer sign", "--key-file", "minisign -S",
                       "APPLE_CERTIFICATE", "WINDOWS_CERTIFICATE", "APPLE_API_KEY"):
            assert marker not in text, (name, marker)
        doc = yaml.safe_load(text)
        on = doc.get(True, doc.get("on"))  # YAML 1.1 reads the key `on` as boolean True
        assert "release" not in (on or {}), name
        assert doc.get("permissions") == {"contents": "read"}, name


def test_every_action_is_pinned_to_a_full_sha():
    uses = [u for text in _workflows().values() for u in re.findall(r"^\s*(?:-\s*)?uses:\s*(\S+)", text, re.M)]
    assert uses and all(re.fullmatch(r"[\w.-]+/[\w.-]+@[0-9a-f]{40}", u) for u in uses), uses


def test_no_attacker_controlled_expression_in_shell():
    """Tag names, refs, PR/issue text and inputs never reach a `run:` through `${{ }}`."""
    risky = re.compile(r"\$\{\{\s*(github\.(event|head_ref|ref_name|ref)\b|inputs\.)")
    for name, text in _workflows().items():
        for job_name, job in yaml.safe_load(text)["jobs"].items():
            for st in job.get("steps", []):
                assert not risky.search(st.get("run", "")), (name, job_name, st.get("name"))


def test_the_pipeline_only_drafts_and_never_publishes():
    text = RELEASE_SH.read_text()
    creates = [ln for ln in text.splitlines() if "gh release create" in ln and not ln.lstrip().startswith("#")]
    assert creates and all("--draft" in ln and "--verify-tag" in ln for ln in creates), creates
    assert "--draft=false" not in text and "gh release edit" not in text
    assert not re.search(r"^\s*git push\b", text, re.M)
    # a TEST build can never be published
    assert 'if [[ $publish == 1 && $testkey == 1 ]]; then' in text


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


def test_no_step_with_signing_material_builds_the_project():
    """DV-1: the steps of release.sh that hold a signing key run outside the project environment
    (``uv run --no-project``), so no project build (maturin, cargo build scripts) runs next to it."""
    text = RELEASE_SH.read_text()
    signing = [ln for ln in text.splitlines() if "sign_release.py" in ln and "uv run" in ln]
    assert signing and all("--no-project" in ln for ln in signing), signing
    assert "py() { uv run --no-project" in text and "pyc() { uv run --no-project" in text
    signer = (REPO / "scripts" / "release" / "sign_release.py").read_text()
    assert "--no-project" in signer, "sign_release.py documents running outside the project env"


def test_bundled_resources_are_made_not_group_or_world_writable():
    """MH-3: the build removes group/other write permission from the UI and runtime before bundling."""
    bt = BUILD_TARGET.read_text()
    i_chmod = bt.index("chmod -R go-w")
    assert i_chmod < bt.index('tauri_build --bundles "$bundles"')
    block = bt[bt.rindex("for d in", 0, i_chmod):i_chmod]
    assert "web/dist" in block and "desktop/runtime" in block, block
