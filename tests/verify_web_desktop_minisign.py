"""Updater signatures interoperate with an independent minisign implementation (rsign2 0.7.0).

Reference: the minisign signature and public-key formats (https://jedisct1.github.io/minisign/,
"Signature format" / "Public key format") as implemented by rsign2 0.7.0 (crates.io, MIT), built
into ``.tools/oracles`` with ``cargo install rsign2 --locked --root .tools/oracles``. Without the
oracle every test here is skipped.

Code under test:

* the release signing path: the project-local Tauri CLI through ``make_release.sign``
  (``tauri signer sign --app-version``), and the key generator ``testkeys.generate``;
* AeroForge's own verifier ``desktop/scripts/verify_release.py`` (``load_pubkey``, ``verify_sig``,
  ``signed_version``), which the maintainer runs before publishing.

Tolerance: none. Both sides implement one deterministic format (Ed25519 over BLAKE2b-512 of the
data, then over signature || trusted comment); any accept/reject disagreement is a defect.
All keys are throwaway, made in pytest's temporary directory and deleted with it.
"""

from __future__ import annotations

import base64
import random
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "desktop" / "scripts"))

import make_release  # noqa: E402
import testkeys  # noqa: E402
import verify_release  # noqa: E402

RSIGN = REPO / ".tools" / "oracles" / "bin" / "rsign"
TAURI = REPO / "desktop" / "node_modules" / ".bin" / "tauri"

pytestmark = [
    pytest.mark.oracle,
    pytest.mark.skipif(not RSIGN.exists() and shutil.which("rsign") is None,
                       reason="rsign oracle not built (cargo install rsign2 --locked --root .tools/oracles)"),
]


def _rsign() -> str:
    return str(RSIGN) if RSIGN.exists() else str(shutil.which("rsign"))


def _rsign_verify(pub_text: str, sig_text: str, data: bytes, tmp: Path) -> tuple[bool, str]:
    """rsign's verdict and the trusted comment it prints (minisign text files as input)."""
    (tmp / "o.pub").write_text(pub_text)
    (tmp / "o.sig").write_bytes(sig_text.encode("utf-8", "surrogateescape"))
    (tmp / "o.dat").write_bytes(data)
    p = subprocess.run([_rsign(), "verify", "-p", tmp / "o.pub", "-x", tmp / "o.sig", tmp / "o.dat"],
                       capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=60)
    trusted = ""
    for line in (p.stdout + p.stderr).splitlines():  # rsign 0.7.0 reports on stderr
        if line.startswith("Trusted comment: "):
            trusted = line[len("Trusted comment: "):]
    return p.returncode == 0, trusted


def _ours(pub_b64: str, sig_text: str, data: bytes) -> tuple[bool, str]:
    """AeroForge's verdict (verify_release takes the Tauri base64-wrapped forms)."""
    try:
        kid, pk = verify_release.load_pubkey(pub_b64)
        sig_b64 = base64.b64encode(sig_text.encode("utf-8", "surrogateescape")).decode()
        return True, verify_release.verify_sig(data, sig_b64, kid, pk)
    except (ValueError, IndexError, UnicodeDecodeError):
        return False, ""


@pytest.fixture(scope="module")
def tauri_signed(tmp_path_factory: pytest.TempPathFactory) -> dict:
    if not TAURI.exists():
        pytest.skip("desktop/node_modules is missing (npm ci in desktop/)")
    d = tmp_path_factory.mktemp("tauri")
    key, marked_pub_b64 = testkeys.generate(d, "p1")
    art = d / "AeroForge_0.2.0_aarch64.app.tar.gz"
    art.write_bytes(random.Random(811).randbytes(70_000))
    sig_b64 = make_release.sign(art, "0.2.0", key, "")
    key.unlink()  # the throwaway private key is not needed any more
    return {
        "pub_b64": marked_pub_b64,
        "pub_text": base64.b64decode(marked_pub_b64).decode(),
        "sig_text": base64.b64decode(sig_b64).decode(),
        "data": art.read_bytes(),
    }


@pytest.fixture(scope="module")
def rsign_signed(tmp_path_factory: pytest.TempPathFactory) -> dict:
    d = tmp_path_factory.mktemp("rsign")
    data = random.Random(812).randbytes(50_000)
    (d / "AeroForge_0.2.0_aarch64.app.tar.gz").write_bytes(data)
    run = {"capture_output": True, "text": True, "stdin": subprocess.DEVNULL, "timeout": 60, "check": True}
    subprocess.run([_rsign(), "generate", "-E", "-W", "-f", "-p", d / "k.pub", "-s", d / "k.key"], **run)
    trusted = "timestamp:1765700000\tfile:AeroForge_0.2.0_aarch64.app.tar.gz\tversion:0.2.0"
    subprocess.run([_rsign(), "sign", "-W", "-s", d / "k.key", "-x", d / "a.sig", "-t", trusted,
                    d / "AeroForge_0.2.0_aarch64.app.tar.gz"], **run)
    (d / "k.key").unlink()
    pub_text = (d / "k.pub").read_text()
    return {
        "pub_b64": base64.b64encode(pub_text.encode()).decode(),
        "pub_text": pub_text,
        "sig_text": (d / "a.sig").read_text(),
        "data": data,
        "trusted": trusted,
    }


def test_p1_1_tauri_signed_artifact_verifies_with_rsign(tauri_signed: dict, tmp_path: Path) -> None:
    ok, rs_trusted = _rsign_verify(tauri_signed["pub_text"], tauri_signed["sig_text"], tauri_signed["data"], tmp_path)
    assert ok, "rsign2 refuses the Tauri CLI's signature of the update artifact"
    ok2, our_trusted = _ours(tauri_signed["pub_b64"], tauri_signed["sig_text"], tauri_signed["data"])
    assert ok2
    assert rs_trusted == our_trusted
    assert verify_release.signed_version(our_trusted) == "0.2.0"
    # the Tauri CLI writes the prehashed algorithm ("ED"), the current minisign default
    raw = base64.b64decode(tauri_signed["sig_text"].splitlines()[1])
    assert raw[:2] == b"ED"


def test_p1_2_rsign_signed_artifact_is_accepted_by_verify_release(rsign_signed: dict) -> None:
    ok, trusted = _ours(rsign_signed["pub_b64"], rsign_signed["sig_text"], rsign_signed["data"])
    assert ok, "verify_release refuses a standard minisign (rsign2) signature"
    assert trusted == rsign_signed["trusted"]
    assert verify_release.signed_version(trusted) == "0.2.0"


def _mutants(base: dict, other: dict, rng: random.Random) -> list[tuple[str, str, bytes]]:
    """(label, signature text, data) cases derived from one signed pair."""
    sig_lines = base["sig_text"].splitlines()
    data = base["data"]
    out: list[tuple[str, str, bytes]] = [("original", base["sig_text"], data)]

    def with_block(i: int, raw: bytes) -> str:
        lines = list(sig_lines)
        lines[i] = base64.b64encode(raw).decode()
        return "\n".join(lines) + "\n"

    block = base64.b64decode(sig_lines[1])
    glob = base64.b64decode(sig_lines[3])
    for _ in range(40):
        b = bytearray(data)
        b[rng.randrange(len(b))] ^= 1 << rng.randrange(8)
        out.append(("data bit flip", base["sig_text"], bytes(b)))
    for _ in range(40):
        b = bytearray(block)
        b[rng.randrange(len(b))] ^= 1 << rng.randrange(8)
        out.append(("signature block bit flip", with_block(1, bytes(b)), data))
    for _ in range(25):
        b = bytearray(glob)
        b[rng.randrange(len(b))] ^= 1 << rng.randrange(8)
        out.append(("global signature bit flip", with_block(3, bytes(b)), data))
    for _ in range(25):
        lines = list(sig_lines)
        tc = bytearray(lines[2].encode())
        i = rng.randrange(len("trusted comment: "), len(tc))
        tc[i] = ord(rng.choice("0123456789abcdefxyz:."))
        lines[2] = tc.decode()
        out.append(("trusted comment edit", "\n".join(lines) + "\n", data))
    out.append(("truncated data", base["sig_text"], data[:-1024]))
    out.append(("empty data", base["sig_text"], b""))
    out.append(("another key's signature", other["sig_text"], data))
    return out


def test_p1_3_verify_release_and_rsign_agree_on_every_mutant(tauri_signed: dict, rsign_signed: dict,
                                                              tmp_path: Path) -> None:
    rng = random.Random(5813)
    cases = [("tauri", tauri_signed, m) for m in _mutants(tauri_signed, rsign_signed, rng)]
    cases += [("rsign", rsign_signed, m) for m in _mutants(rsign_signed, tauri_signed, rng)]
    assert len(cases) >= 200
    disagreements, wrongly_accepted = [], []
    for origin, base, (label, sig_text, data) in cases:
        rs_ok, rs_tc = _rsign_verify(base["pub_text"], sig_text, data, tmp_path)
        our_ok, our_tc = _ours(base["pub_b64"], sig_text, data)
        if (rs_ok, rs_tc if rs_ok else "") != (our_ok, our_tc if our_ok else ""):
            disagreements.append((origin, label, rs_ok, our_ok))
        unchanged = sig_text == base["sig_text"] and data == base["data"]
        if our_ok and not unchanged:
            wrongly_accepted.append((origin, label))
    assert disagreements == []
    assert wrongly_accepted == []
