"""Independent verification (T23, PR #38): signatures, keysets, rotation, rollback, mix-and-match.

Verifier tests. Every key is a throwaway generated at run time (in memory or in a pytest
temporary directory), never printed and never written to the repository. Strict xfails name
the defect IDs of ``validation/reports/components-verification.md``.
"""

from __future__ import annotations

import ast
import base64
import datetime as dt
import os
import shutil
import subprocess
from pathlib import Path

import pytest
from aeroforge.components.errors import (
    ExpiredIndexError,
    ManifestError,
    NetworkError,
    RollbackError,
    SignatureError,
    TrustError,
    VerificationError,
)
from aeroforge.components.keysets import Keyset, verify_threshold
from aeroforge.components.manager import IndexSource
from aeroforge.components.publish import sign_detached
from aeroforge.components.signing import (
    PublicKey,
    SignatureBlock,
    generate_keypair,
    parse_signatures,
    sign,
    verify,
)
from components_helpers import HttpsServer, Publisher, ThrowawayCA

REPO = Path(__file__).resolve().parent.parent
PKG = REPO / "python" / "aeroforge" / "components"


@pytest.fixture(scope="module")
def ca(tmp_path_factory: pytest.TempPathFactory) -> ThrowawayCA:
    return ThrowawayCA(tmp_path_factory.mktemp("ca"))


def _accept(m, raw: bytes, sig: bytes, tr: dict | None = None) -> None:  # type: ignore[no-untyped-def]
    tr = tr or {}
    with m.store.locked():
        idx, ks, chain = m.verify_index(raw, sig, tr)
        m._accept_index(IndexSource(idx, ks), raw, sig, tr, chain, {"kind": "test"})


# ---------------------------------------------------------------------------------------
# 1. no custom cryptography
# ---------------------------------------------------------------------------------------
def test_no_custom_crypto_only_pyca_and_hashlib() -> None:
    """Every module of the package imports cryptography only from pyca and hashlib."""
    crypto_mods = set()
    for f in PKG.rglob("*.py"):
        tree = ast.parse(f.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                mod = node.module
            elif isinstance(node, ast.Import):
                mod = ",".join(a.name for a in node.names)
            else:
                continue
            if any(k in mod for k in ("crypt", "nacl", "ed25519", "curve", "blake", "hmac")):
                crypto_mods.add((f.name, mod))
    assert {m for _, m in crypto_mods} <= {
        "cryptography.exceptions",
        "cryptography.hazmat.primitives.asymmetric.ed25519",
        "cryptography.hazmat.primitives.serialization",
    }, crypto_mods
    src = (PKG / "signing.py").read_text()
    # the only primitive calls are pyca's sign/verify and hashlib.blake2b
    assert "hashlib.blake2b(data, digest_size=64)" in src
    assert "pow(" not in src and "<<" not in src


# ---------------------------------------------------------------------------------------
# 2. thresholds and duplicate keys
# ---------------------------------------------------------------------------------------
def test_same_signer_twice_counts_once() -> None:
    k = [generate_keypair() for _ in range(3)]
    ks = Keyset.parse(Keyset.build([x.public for x in k], threshold=2))
    data = b"index bytes"
    twice = sign(data, k[0]).to_text() + sign(data, k[0], "timestamp:1").to_text()
    with pytest.raises(SignatureError, match="1 valid signature"):
        verify_threshold(data, twice, ks, "index.json")


def test_duplicate_key_id_refused() -> None:
    k = generate_keypair()
    raw = Keyset.build([k.public, k.public], threshold=2)
    with pytest.raises(ManifestError, match="duplicate key ids"):
        Keyset.parse(raw)


@pytest.mark.xfail(strict=True, reason="VC-01: a keyset may list one public key twice under two "
                   "key ids; one private key then satisfies a 2-of-2 threshold")
def test_one_private_key_cannot_meet_a_two_key_threshold() -> None:
    k = generate_keypair()
    alias = PublicKey(os.urandom(8), k.public.raw, k.public.comment)  # same key, other id
    raw = Keyset.build([k.public, alias], threshold=2)
    try:
        ks = Keyset.parse(raw)
    except ManifestError:
        return  # the desired behaviour: refused at parse time
    data = b"index bytes"
    b1 = sign(data, k)
    b2 = SignatureBlock(b1.algorithm, alias.key_id, b1.signature, b1.trusted_comment,
                        b1.global_signature)
    with pytest.raises(SignatureError):
        verify_threshold(data, [b1, b2], ks, "index.json")


# ---------------------------------------------------------------------------------------
# 3. algorithm confusion and trusted-comment tampering
# ---------------------------------------------------------------------------------------
def test_algorithm_confusion_and_trusted_comment_tamper() -> None:
    k = generate_keypair()
    data = b"payload"
    good = sign(data, k, "timestamp:1 file:index.json")
    assert verify(data, [good], [k.public])
    # "ED" label on a signature over the raw (not prehashed) message
    raw_sig = k.private.sign(data)
    gs = k.private.sign(raw_sig + b"t")
    with pytest.raises(SignatureError):
        verify(data, [SignatureBlock(b"ED", k.public.key_id, raw_sig, "t", gs)], [k.public])
    # legacy "Ed" label (raw message) by a trusted key is refused outright
    with pytest.raises(SignatureError, match="legacy"):
        verify(data, [SignatureBlock(b"Ed", k.public.key_id, raw_sig, "t", gs)], [k.public])
    # unknown algorithm bytes are a parse error
    blob = base64.b64encode(b"EC" + k.public.key_id + good.signature).decode()
    txt = good.to_text().splitlines()
    txt[1] = blob
    with pytest.raises(SignatureError, match="unsupported algorithm"):
        parse_signatures("\n".join(txt) + "\n")
    # trusted comment changed: the global signature no longer verifies
    tampered = SignatureBlock(good.algorithm, good.key_id, good.signature,
                              "timestamp:1 file:other.json", good.global_signature)
    with pytest.raises(SignatureError):
        verify(data, [tampered], [k.public])
    # global signature swapped from another valid signature by the same key
    other = sign(b"other", k, "timestamp:1 file:index.json")
    mixed = SignatureBlock(good.algorithm, good.key_id, good.signature, good.trusted_comment,
                           other.global_signature)
    with pytest.raises(SignatureError):
        verify(data, [mixed], [k.public])


def test_untrusted_block_appended_by_attacker_does_not_count(tmp_path: Path) -> None:
    pub = Publisher(tmp_path, n_keys=2, threshold=2)
    pub.add_solver()
    raw = pub.publish(1, keys=pub.keys[:1])
    m = pub.manager(tmp_path / "store")
    sig = (pub.out / "index.json.minisig").read_bytes()
    evil = sign_detached(raw, [generate_keypair()])
    with pytest.raises(SignatureError, match="threshold is 2"):
        m.verify_index(raw, sig + evil, {})


# ---------------------------------------------------------------------------------------
# 4. rotation
# ---------------------------------------------------------------------------------------
def test_rotation_new_threshold_two_needs_both_new_keys(tmp_path: Path) -> None:
    pub = Publisher(tmp_path)
    pub.add_solver()
    prev = Keyset.parse(pub.current_keyset_raw())
    new = [generate_keypair(), generate_keypair()]
    raw = Keyset.build([k.public for k in new], version=2, threshold=2, previous=prev)
    (pub.out / "keyset-2.json").write_bytes(raw)
    # old key + only ONE of the two new keys
    (pub.out / "keyset-2.json.minisig").write_bytes(sign_detached(raw, pub.keys + new[:1]))
    pub.keyset_version = 2
    idx = pub.publish(1, keys=new)
    m = pub.manager(tmp_path / "store")
    with pytest.raises(TrustError, match="new keys"):
        m.verify_index(idx, (pub.out / "index.json.minisig").read_bytes(), pub.local_bundle_source())


def test_retired_key_cannot_sign_a_new_keyset_version(tmp_path: Path) -> None:
    """After v1 -> v2 is trusted, the retired v1 key cannot sign a forged v3 transition."""
    pub = Publisher(tmp_path)
    pub.add_solver()
    old = list(pub.signing_keys)
    pub.rotate()
    raw2 = pub.publish(2)
    m = pub.manager(tmp_path / "store")
    _accept(m, raw2, (pub.out / "index.json.minisig").read_bytes(), pub.local_bundle_source())
    assert m.trusted_keyset().version == 2
    # thief of the retired key writes keyset-3 with its own key, signed by retired + own key
    thief = generate_keypair()
    ks2 = Keyset.parse(pub.current_keyset_raw())
    raw3 = Keyset.build([thief.public], version=3, threshold=1, previous=ks2)
    tr = {3: (raw3, sign_detached(raw3, [*old, thief]))}
    pub.keyset_version = 3
    idx = pub.publish(3, keys=[thief])
    with pytest.raises(TrustError):
        m.verify_index(idx, (pub.out / "index.json.minisig").read_bytes(), tr)


def test_transition_cannot_skip_a_version(tmp_path: Path) -> None:
    import json

    pub = Publisher(tmp_path)
    pub.add_solver()
    prev = Keyset.parse(pub.current_keyset_raw())
    new = generate_keypair()
    doc = json.loads(Keyset.build([new.public], version=2, threshold=1, previous=prev))
    doc["version"] = 3  # claims to follow v1 directly
    with pytest.raises(ManifestError, match="previous"):
        Keyset.parse(json.dumps(doc).encode())
    # and a well-formed v3 record is useless without the v2 record
    raw3 = Keyset.build([new.public], version=3, threshold=1,
                        previous=Keyset.parse(Keyset.build([new.public], version=2)))
    pub.keyset_version = 3
    idx = pub.publish(1, keys=[new])
    m = pub.manager(tmp_path / "store")
    with pytest.raises(TrustError, match="missing keyset transition record keyset-2"):
        m.verify_index(idx, (pub.out / "index.json.minisig").read_bytes(),
                       {3: (raw3, sign_detached(raw3, [*pub.keys, new]))})


@pytest.mark.xfail(strict=True, reason="VC-02: after a key rotation accepted from one source, the "
                   "stored index of another source (older keyset) makes stored_sources() raise, so "
                   "available()/install/info fail for every source")
def test_rotation_in_one_source_does_not_break_other_sources(tmp_path: Path) -> None:
    a = Publisher(tmp_path / "a", source="source-a")
    a.add_solver("solver-a")
    b = Publisher(tmp_path / "b", source="source-b")
    b.keys, b.signing_keys = a.keys, a.keys  # same maintainer key, same trust root
    b.keyset_raw = a.keyset_raw
    b.trust_file.write_bytes(a.keyset_raw)
    b.add_dataset("data-b")
    rawb = b.publish(1)
    m = a.manager(tmp_path / "store")
    _accept(m, rawb, (b.out / "index.json.minisig").read_bytes())
    a.rotate()
    rawa = a.publish(1)
    _accept(m, rawa, (a.out / "index.json.minisig").read_bytes(), a.local_bundle_source())
    ids = {man.id for _, man in m.available()}
    assert "solver-a" in ids


# ---------------------------------------------------------------------------------------
# 5. rollback, freeze, expiry and clock tricks
# ---------------------------------------------------------------------------------------
def test_expiry_follows_the_clock_including_a_clock_set_back(tmp_path: Path) -> None:
    """Expiry uses the local clock: moving the clock back re-opens an expired index.

    This is inherent to a client without a trusted time source (residual risk, documented),
    not a defect; the test pins the behaviour so that a change is noticed.
    """
    pub = Publisher(tmp_path)
    pub.add_solver()
    issued = dt.datetime(2026, 1, 1, tzinfo=dt.UTC)
    raw = pub.publish(1, issued=issued, expires_days=10)
    sig = (pub.out / "index.json.minisig").read_bytes()
    at = {"t": issued + dt.timedelta(days=10)}
    m = pub.manager(tmp_path / "store", now=lambda: at["t"])
    with pytest.raises(ExpiredIndexError):  # expires <= now is refused (boundary included)
        m.verify_index(raw, sig, {})
    at["t"] = issued + dt.timedelta(days=10) - dt.timedelta(seconds=1)
    m.verify_index(raw, sig, {})


def test_installing_needs_a_fresh_index_even_after_it_was_accepted(tmp_path: Path, ca: ThrowawayCA) -> None:
    pub = Publisher(tmp_path)
    pub.add_solver()
    now = dt.datetime.now(dt.UTC)
    pub.publish(1, issued=now - dt.timedelta(days=1), expires_days=2)
    at = {"t": now}
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "store", srv, ca, now=lambda: at["t"])
        m.refresh()
        at["t"] = now + dt.timedelta(days=3)  # freeze: the mirror keeps serving the same index
        with pytest.raises(ExpiredIndexError):
            m.install("fakesolver")
        with pytest.raises(ExpiredIndexError):
            m.refresh()


def test_rollback_state_survives_a_new_manager_and_mirror_equivocation(tmp_path: Path,
                                                                       ca: ThrowawayCA) -> None:
    """Two mirrors of one source: the second serves a different index with the same version."""
    pub = Publisher(tmp_path)
    pub.add_solver()
    pub.publish(3)
    mirror_b = tmp_path / "mirror-b"
    shutil.copytree(pub.out, mirror_b)
    with HttpsServer(pub.out, ca) as sa:
        m = pub.manager(tmp_path / "store", sa, ca)
        m.refresh()
    pub.add_dataset()
    raw_b = pub.publish(3)  # same version, other bytes: equivocation
    (mirror_b / "index.json").write_bytes(raw_b)
    (mirror_b / "index.json.minisig").write_bytes((pub.out / "index.json.minisig").read_bytes())
    with HttpsServer(mirror_b, ca) as sb:
        m2 = pub.manager(tmp_path / "store", None, ca)
        m2.add_source("mirror-b", sb.url + "index.json")
        with pytest.raises(RollbackError, match="equivocation"):
            m2.refresh("mirror-b")
    raw_old = pub.publish(2)
    (mirror_b / "index.json").write_bytes(raw_old)
    (mirror_b / "index.json.minisig").write_bytes((pub.out / "index.json.minisig").read_bytes())
    with HttpsServer(mirror_b, ca) as sb:
        m3 = pub.manager(tmp_path / "store", None, ca)
        m3.add_source("mirror-b", sb.url + "index.json")
        with pytest.raises(RollbackError, match="older"):
            m3.refresh("mirror-b")


# ---------------------------------------------------------------------------------------
# 6. mix-and-match
# ---------------------------------------------------------------------------------------
def test_artifact_of_another_platform_or_signature_of_another_artifact_refused(
        tmp_path: Path, ca: ThrowawayCA) -> None:
    from components_helpers import HOST_PLATFORM, OTHER_PLATFORM

    pub = Publisher(tmp_path)
    man = pub.add_solver(platforms=[HOST_PLATFORM, OTHER_PLATFORM])
    # a second, validly signed artifact with different bytes (another component's build)
    other = pub.add_solver("othersolver", banner="OTHER Version 9", platforms=[OTHER_PLATFORM])
    pub.publish(1)
    host_name = next(a["name"] for a in man["artifacts"] if a["platform"] == HOST_PLATFORM)
    other_name = other["artifacts"][0]["name"]
    assert (pub.out / host_name).read_bytes() != (pub.out / other_name).read_bytes()
    keep = (pub.out / host_name).read_bytes()
    keep_sig = (pub.out / f"{host_name}.minisig").read_bytes()
    # (a) another (validly signed) artifact served at the host artifact's URL, with its signature
    shutil.copyfile(pub.out / other_name, pub.out / host_name)
    shutil.copyfile(pub.out / f"{other_name}.minisig", pub.out / f"{host_name}.minisig")
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "s1", srv, ca)
        m.refresh()
        # refused either as a size mismatch (incomplete download) or a hash mismatch
        with pytest.raises((VerificationError, NetworkError)):
            m.install("fakesolver")
    assert not m.installed()
    # (b) right bytes, but the signature file of the other artifact
    (pub.out / host_name).write_bytes(keep)
    assert (pub.out / f"{host_name}.minisig").read_bytes() != keep_sig
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "s2", srv, ca)
        m.refresh()
        with pytest.raises(SignatureError):
            m.install("fakesolver")
    assert not m.installed()
    (pub.out / f"{host_name}.minisig").write_bytes(keep_sig)


def test_manifest_from_another_source_cannot_be_installed_under_this_one(tmp_path: Path) -> None:
    """A component appears only through a signed index; splicing a manifest breaks the signature."""
    a = Publisher(tmp_path / "a", source="source-a")
    a.add_solver("solver-a")
    raw_a = a.publish(1)
    b = Publisher(tmp_path / "b", source="source-b")
    b.keys, b.signing_keys = a.keys, a.keys
    man_b = b.add_solver("solver-b")
    import json

    doc = json.loads(raw_a)
    doc["components"].append(man_b)
    spliced = json.dumps(doc).encode()
    m = a.manager(tmp_path / "store")
    with pytest.raises(SignatureError):
        m.verify_index(spliced, (a.out / "index.json.minisig").read_bytes(), {})


# ---------------------------------------------------------------------------------------
# 7. rsign2 interoperability, threshold files with rsign
# ---------------------------------------------------------------------------------------
def _rsign() -> str | None:
    p = REPO / ".tools" / "oracles" / "bin" / "rsign"
    return str(p) if p.exists() else shutil.which("rsign")


@pytest.mark.oracle
def test_rsign_verifies_each_block_of_a_threshold_file_and_rejects_tampering(tmp_path: Path) -> None:
    """Design §4.2: every block of a multi-signature file is a standard minisign signature."""
    rsign = _rsign()
    if rsign is None:
        pytest.skip("rsign oracle not built (cargo install rsign2 --locked --root .tools/oracles)")
    msg = tmp_path / "index.json"
    msg.write_bytes(b'{"format": "aeroforge.components.index"}\n')
    keys = [generate_keypair(), generate_keypair()]
    multi = sign_detached(msg.read_bytes(), keys)
    blocks = parse_signatures(multi)
    assert len(blocks) == 2
    for k, b in zip(keys, blocks, strict=True):
        (tmp_path / "k.pub").write_text(k.public.to_text())
        (tmp_path / "one.sig").write_text(b.to_text())
        ok = subprocess.run([rsign, "verify", "-p", tmp_path / "k.pub", "-x", tmp_path / "one.sig", msg],
                            capture_output=True, text=True, stdin=subprocess.DEVNULL)
        assert ok.returncode == 0, ok.stderr
        # trusted comment edited: rsign must refuse too
        t = b.to_text().splitlines()
        t[2] = "trusted comment: forged"
        (tmp_path / "bad.sig").write_text("\n".join(t) + "\n")
        bad = subprocess.run([rsign, "verify", "-p", tmp_path / "k.pub", "-x", tmp_path / "bad.sig", msg],
                             capture_output=True, text=True, stdin=subprocess.DEVNULL)
        assert bad.returncode != 0
    # rsign2 0.7.0 cannot produce legacy (non-prehashed) signatures (no such flag), so the
    # legacy refusal is covered by test_algorithm_confusion_and_trusted_comment_tamper only.
    for f in tmp_path.glob("*.key"):
        f.unlink()
