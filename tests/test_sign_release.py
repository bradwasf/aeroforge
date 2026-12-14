"""scripts/release/sign_release.py: offline local signing of an unsigned draft.

Expectations, fixed before running:
- an unsigned draft made by ``make_release.py --unsigned`` is checked, signed with a THROWAWAY key
  (``testkeys.py``, generated in pytest's temporary directory, deleted with it), finalised and
  verified by ``verify_release.py``; ``--no-upload`` never calls ``gh``;
- the private key, its password and the key file's content never appear in the output;
- a draft is refused when a file differs from ``SHA256SUMS``, an extra file is unlisted, the
  template points elsewhere, a platform key names another architecture's file, or signing output
  is already present; a key that does not match ``--pubkey`` stops before anything is uploaded.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "desktop" / "scripts"))
sys.path.insert(0, str(REPO / "scripts" / "release"))
import make_release  # noqa: E402
import sign_release  # noqa: E402
import testkeys  # noqa: E402
import verify_release  # noqa: E402

V = "0.2.0"
BASE = f"https://github.com/bradwasf/aeroforge/releases/download/v{V}/"
needs_cli = pytest.mark.skipif(
    shutil.which("node") is None or not (REPO / "desktop" / "node_modules" / ".bin" / "tauri").exists(),
    reason="needs desktop/node_modules (the gate runs `npm ci` in desktop/ first)")


def unsigned_draft(tmp: Path) -> Path:
    d = tmp / "draft"
    d.mkdir()
    art = f"AeroForge_{V}_aarch64.app.tar.gz"
    (d / art).write_bytes(os.urandom(8192))
    (d / f"AeroForge_{V}_aarch64.dmg").write_bytes(os.urandom(1024))
    (d / "THIRD_PARTY_NOTICES-aarch64-apple-darwin.md").write_text("notices\n")
    (d / "artifacts-aarch64-apple-darwin.json").write_text(json.dumps({"version": V, "files": [
        {"file": art, "role": "update", "platform": "darwin-aarch64"},
        {"file": f"AeroForge_{V}_aarch64.dmg", "role": "installer", "platform": None}]}))
    r = subprocess.run([sys.executable, str(REPO / "desktop" / "scripts" / "make_release.py"),
                        "--unsigned", "--dir", str(d), "--version", V, "--notes-text", "notes"],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    for m in d.glob("artifacts-*.json"):
        m.unlink()  # release.sh moves build metadata to meta/, it is not uploaded
    return d


def test_unsigned_draft_has_template_and_sums_but_no_signature(tmp_path):
    d = unsigned_draft(tmp_path)
    tpl = json.loads((d / make_release.TEMPLATE).read_text())
    assert tpl["version"] == V and tpl["base_url"] == BASE
    assert set(tpl["platforms"]) == {"darwin-aarch64"} and "signature" not in tpl["platforms"]["darwin-aarch64"]
    assert not list(d.glob("*.sig")) and not (d / "latest.json").exists()
    assert sign_release.check_draft(d, V)["version"] == V


@pytest.mark.parametrize("damage", ["modified", "unlisted", "base", "platform", "stale-sig", "version"])
def test_damaged_drafts_are_refused(tmp_path, damage):
    d = unsigned_draft(tmp_path)
    tpl_path = d / make_release.TEMPLATE
    tpl = json.loads(tpl_path.read_text())
    if damage == "modified":
        f = d / f"AeroForge_{V}_aarch64.app.tar.gz"
        b = bytearray(f.read_bytes())
        b[10] ^= 1
        f.write_bytes(bytes(b))
    elif damage == "unlisted":
        (d / "extra.bin").write_bytes(b"x")
    elif damage == "stale-sig":
        (d / f"AeroForge_{V}_aarch64.app.tar.gz.sig").write_text("x")
    else:
        if damage == "base":
            tpl["base_url"] = "https://evil.example/"
        elif damage == "platform":
            tpl["platforms"]["darwin-x86_64"] = tpl["platforms"].pop("darwin-aarch64")
        elif damage == "version":
            tpl["version"] = "0.2.1"
        tpl_path.write_text(json.dumps(tpl))
        make_release.write_sums(d)  # a consistent but wrong template
    with pytest.raises(sign_release.ReleaseError):
        sign_release.check_draft(d, V)


@needs_cli
def test_sign_locally_verify_and_never_upload(tmp_path, monkeypatch, capsys):
    keys = tmp_path / "keys"
    key, pub = testkeys.generate(keys, "t")
    (keys / "pub.txt").write_text(pub)
    d = unsigned_draft(tmp_path)

    def no_gh(*a):
        raise AssertionError(f"gh called with --no-upload: {a}")

    monkeypatch.setattr(sign_release, "gh", no_gh)
    monkeypatch.setattr(sys, "stdin", __import__("io").StringIO("\n"))
    work = tmp_path / "work"
    rc = sign_release.main(["--tag", f"v{V}", "--from-dir", str(d), "--work", str(work),
                            "--key", str(key), "--pubkey", str(keys / "pub.txt"),
                            "--password-stdin", "--no-upload"])
    out = capsys.readouterr()
    assert rc == 0, out.err
    assert verify_release.verify_dir(work, V, BASE, pub) == []
    assert not (work / make_release.TEMPLATE).exists(), "the template is not a release asset"
    latest = json.loads((work / "latest.json").read_text())
    assert set(latest["platforms"]) == {"darwin-aarch64"}
    secret = key.read_text().strip()
    assert secret not in out.out + out.err and "AEROFORGE THROWAWAY" not in out.out + out.err
    shutil.rmtree(keys)


@needs_cli
def test_a_key_that_does_not_match_the_public_key_stops_before_upload(tmp_path, monkeypatch, capsys):
    keys = tmp_path / "keys"
    key, _ = testkeys.generate(keys, "signing")
    _, other_pub = testkeys.generate(keys, "other")
    (keys / "other.txt").write_text(other_pub)
    d = unsigned_draft(tmp_path)
    monkeypatch.setattr(sign_release, "gh", lambda *a: (_ for _ in ()).throw(AssertionError("gh")))
    monkeypatch.setattr(sys, "stdin", __import__("io").StringIO("\n"))
    rc = sign_release.main(["--tag", f"v{V}", "--from-dir", str(d), "--work", str(tmp_path / "w"),
                            "--key", str(key), "--pubkey", str(keys / "other.txt"),
                            "--password-stdin", "--yes"])
    assert rc == 1 and "does not verify" in capsys.readouterr().err
    shutil.rmtree(keys)


def test_only_drafts_are_signed(monkeypatch):
    monkeypatch.setattr(sign_release, "gh", lambda *a: json.dumps({"isDraft": False, "tagName": "v1", "assets": []}))
    with pytest.raises(sign_release.ReleaseError, match="not a draft"):
        sign_release.require_draft("v1.0.0", "bradwasf/aeroforge")


def test_the_signer_reads_no_key_from_the_environment():
    src = (REPO / "scripts" / "release" / "sign_release.py").read_text()
    src += (REPO / "desktop" / "scripts" / "make_release.py").read_text()
    assert "os.environ.get(\"TAURI_SIGNING_PRIVATE_KEY\")" not in src
    assert "TAURI_SIGNING_PRIVATE_KEY\"]" not in src and "env[\"TAURI_SIGNING_PRIVATE_KEY\"]" not in src
