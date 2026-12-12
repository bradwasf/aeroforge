"""desktop/scripts/verify_release.py: minisign verification of a release directory.

TEST ONLY: the Ed25519 keys are THROWAWAY, generated in memory per test and never written
outside pytest's temporary directory. The minisign encoding is built here independently
(https://jedisct1.github.io/minisign/ "Signature format") to check the verifier, and the
verifier is checked separately against real ``tauri signer`` output by the lifecycle test.
"""

from __future__ import annotations

import base64
import hashlib
import importlib.util
import json
import os
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

REPO = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("verify_release", REPO / "desktop/scripts/verify_release.py")
vr = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(vr)

BASE = "https://example.invalid/v0.2.0/"


def _b64(b: bytes) -> str:
    return base64.b64encode(b).decode()


class ThrowawayKey:
    def __init__(self) -> None:
        self.sk = Ed25519PrivateKey.generate()
        self.kid = os.urandom(8)

    def pub(self) -> str:
        raw = b"Ed" + self.kid + self.sk.public_key().public_bytes_raw()
        return _b64(f"untrusted comment: THROWAWAY test key\n{_b64(raw)}\n".encode())

    def sign(self, data: bytes, trusted: str) -> str:
        sig = self.sk.sign(hashlib.blake2b(data, digest_size=64).digest())
        glob = self.sk.sign(sig + trusted.encode())
        text = (f"untrusted comment: signature from tauri secret key\n{_b64(b'ED' + self.kid + sig)}\n"
                f"trusted comment: {trusted}\n{_b64(glob)}\n")
        return _b64(text.encode())


def make_release(d: Path, key: ThrowawayKey, version: str = "0.2.0") -> None:
    art = d / "AeroForge_0.2.0_aarch64.app.tar.gz"
    art.write_bytes(os.urandom(4096))
    sig = key.sign(art.read_bytes(), f"timestamp:1\tfile:{art.name}\tversion:{version}")
    (d / f"{art.name}.sig").write_text(sig)
    (d / "AeroForge_0.2.0_aarch64.dmg").write_bytes(b"dmg")
    (d / "latest.json").write_text(json.dumps({"version": version, "platforms": {
        "darwin-aarch64": {"url": BASE + art.name, "signature": sig}}}))
    (d / "artifacts-aarch64-apple-darwin.json").write_text("{}")
    files = sorted(f for f in d.iterdir() if not f.name.startswith("artifacts-"))
    (d / "SHA256SUMS").write_text("".join(
        f"{hashlib.sha256(f.read_bytes()).hexdigest()}  {f.name}\n" for f in files))


@pytest.fixture
def rel(tmp_path: Path) -> tuple[Path, ThrowawayKey]:
    k = ThrowawayKey()
    make_release(tmp_path, k)
    return tmp_path, k


def test_valid_release_verifies(rel: tuple[Path, ThrowawayKey]) -> None:
    d, k = rel
    assert vr.verify_dir(d, "0.2.0", BASE, k.pub()) == []


def test_tampered_artifact_fails(rel: tuple[Path, ThrowawayKey]) -> None:
    d, k = rel
    art = d / "AeroForge_0.2.0_aarch64.app.tar.gz"
    data = bytearray(art.read_bytes())
    data[100] ^= 1
    art.write_bytes(bytes(data))
    errs = vr.verify_dir(d, "0.2.0", BASE, k.pub())
    assert any("does not verify" in e for e in errs) and any("SHA256SUMS" in e for e in errs)


def test_other_key_fails(rel: tuple[Path, ThrowawayKey]) -> None:
    d, _ = rel
    errs = vr.verify_dir(d, "0.2.0", BASE, ThrowawayKey().pub())
    assert any("signed by key" in e for e in errs)


def test_same_key_id_other_key_fails(rel: tuple[Path, ThrowawayKey]) -> None:
    d, k = rel
    impostor = ThrowawayKey()
    impostor.kid = k.kid
    errs = vr.verify_dir(d, "0.2.0", BASE, impostor.pub())
    assert any("does not verify" in e for e in errs)


def test_edited_trusted_comment_fails(rel: tuple[Path, ThrowawayKey]) -> None:
    d, k = rel
    s = d / "AeroForge_0.2.0_aarch64.app.tar.gz.sig"
    lines = base64.b64decode(s.read_text()).decode().splitlines()
    lines[2] = lines[2].replace("version:0.2.0", "version:0.3.0")
    s.write_text(_b64(("\n".join(lines) + "\n").encode()))
    errs = vr.verify_dir(d, "0.2.0", BASE, k.pub())
    assert any("does not verify" in e for e in errs)


def test_manifest_checks(rel: tuple[Path, ThrowawayKey]) -> None:
    d, k = rel
    m = json.loads((d / "latest.json").read_text())
    m["version"] = "0.2.1"
    m["platforms"]["darwin-aarch64"]["url"] = "http://example.invalid/x.tar.gz"
    (d / "latest.json").write_text(json.dumps(m))
    errs = vr.verify_dir(d, "0.2.0", BASE, k.pub())
    assert any("latest.json version" in e for e in errs)
    assert any("not under" in e for e in errs)
    assert any("signature differs" in e for e in errs)


def test_unlisted_asset_fails(rel: tuple[Path, ThrowawayKey]) -> None:
    d, k = rel
    (d / "extra.exe").write_bytes(b"x")
    assert any("does not cover" in e for e in vr.verify_dir(d, "0.2.0", BASE, k.pub()))


# --- SHA256SUMS.minisig with --sums-pubkey (issue #83) -----------------------------------------


def _plain(b64_text: str) -> str:
    """The minisign file text that ThrowawayKey's Tauri spelling (base64 of the text) wraps."""
    return base64.b64decode(b64_text).decode()


def _sign_sums(d: Path, key: ThrowawayKey, comment: str) -> None:
    (d / "SHA256SUMS.minisig").write_text(_plain(key.sign((d / "SHA256SUMS").read_bytes(), comment)))


SUMS_COMMENT = "aeroforge v0.2.0 commit " + "1" * 40 + " file SHA256SUMS"


def test_sums_signature_verifies_with_the_sums_key(rel: tuple[Path, ThrowawayKey]) -> None:
    d, k = rel
    sums_key = ThrowawayKey()
    _sign_sums(d, sums_key, SUMS_COMMENT)
    assert vr.verify_dir(d, "0.2.0", BASE, k.pub(), _plain(sums_key.pub())) == []


def test_sums_signature_refusals(rel: tuple[Path, ThrowawayKey]) -> None:
    """Each of: another key, edited SHA256SUMS, a comment for another version or file, and no
    signature at all is refused once --sums-pubkey is given."""
    d, k = rel
    sums_key = ThrowawayKey()

    def errs(pub: ThrowawayKey = sums_key) -> list[str]:
        return [e for e in vr.verify_dir(d, "0.2.0", BASE, k.pub(), _plain(pub.pub()))
                if e.startswith("SHA256SUMS.minisig")]

    assert errs() == ["SHA256SUMS.minisig is missing (--sums-pubkey was given)"]
    _sign_sums(d, sums_key, SUMS_COMMENT)
    assert any("signed by key" in e for e in errs(ThrowawayKey()))
    for comment in (SUMS_COMMENT.replace("v0.2.0", "v0.2.1"),
                    SUMS_COMMENT.replace("v0.2.0", "v0.2.0-beta.1"),
                    SUMS_COMMENT.replace("v0.2.0", "v0.2"),
                    SUMS_COMMENT.replace("file SHA256SUMS", "file latest.json"),
                    SUMS_COMMENT + " extra"):
        _sign_sums(d, sums_key, comment)
        assert any("trusted comment is not" in e for e in errs()), comment
    _sign_sums(d, sums_key, SUMS_COMMENT)
    with (d / "SHA256SUMS").open("a") as f:
        f.write("0" * 64 + "  forged.bin\n")
    assert any("does not verify" in e for e in errs())


def test_sums_signature_is_checked_only_with_the_option(rel: tuple[Path, ThrowawayKey], capsys) -> None:
    """Without --sums-pubkey a present signature is not checked (as before) and the tool says
    so; with it, main() fails on a bad one."""
    d, k = rel
    (d / "SHA256SUMS.minisig").write_text("not a signature")
    pub = d.parent / "updater.pub"
    pub.write_text(k.pub())
    assert vr.main(["--dir", str(d), "--version", "0.2.0", "--base-url", BASE, "--pubkey", str(pub)]) == 0
    assert "SHA256SUMS.minisig was NOT checked" in capsys.readouterr().out
    sums_pub = d.parent / "aeroforge-sums.pub"
    sums_key = ThrowawayKey()
    sums_pub.write_text(_plain(sums_key.pub()))
    argv = ["--dir", str(d), "--version", "0.2.0", "--base-url", BASE, "--pubkey", str(pub),
            "--sums-pubkey", str(sums_pub)]
    assert vr.main(argv) == 1
    assert "FAIL SHA256SUMS.minisig" in capsys.readouterr().err
    _sign_sums(d, sums_key, SUMS_COMMENT)
    assert vr.main(argv) == 0
    assert "and SHA256SUMS.minisig against" in capsys.readouterr().out
