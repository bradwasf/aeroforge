"""minisign signatures, keysets, rotation, rollback/freeze protection (design §4).

Keys are generated at run time and never written to the repository.
"""

from __future__ import annotations

import datetime as dt
import shutil
import subprocess
from pathlib import Path

import pytest
from aeroforge.components.errors import (
    ExpiredIndexError,
    ManifestError,
    RollbackError,
    SignatureError,
    TrustError,
)
from aeroforge.components.keysets import Keyset, load_packaged_keyset
from aeroforge.components.publish import sign_detached
from aeroforge.components.signing import (
    PublicKey,
    generate_keypair,
    parse_signatures,
    sign,
    verify,
)

from tests.components_helpers import Publisher

REPO = Path(__file__).resolve().parent.parent


# ---------------------------------------------------------------------------------------
# signature format
# ---------------------------------------------------------------------------------------
def test_sign_verify_roundtrip_and_tamper() -> None:
    k = generate_keypair()
    sig = sign(b"payload", k, "trusted").to_text()
    assert list(verify(b"payload", sig, [k.public])) == [k.public.key_id_hex]
    with pytest.raises(SignatureError):
        verify(b"payloaD", sig, [k.public])
    # trusted comment is authenticated by the global signature
    forged = sig.replace("trusted comment: trusted", "trusted comment: forged")
    with pytest.raises(SignatureError):
        verify(b"payload", forged, [k.public])


def test_wrong_key_counts_as_unsigned() -> None:
    k, other = generate_keypair(), generate_keypair()
    sig = sign(b"x", k).to_text()
    assert verify(b"x", sig, [other.public]) == {}


def test_legacy_signature_refused() -> None:
    k = generate_keypair()
    sig = sign(b"x", k, prehashed=False).to_text()
    with pytest.raises(SignatureError, match="legacy"):
        verify(b"x", sig, [k.public])


@pytest.mark.parametrize("text", ["", "garbage", "untrusted comment: a\nAAAA\ntrusted comment: b\nAAAA\n",
                                  "untrusted comment: a\n!!!\ntrusted comment: b\nAAAA\n"])
def test_malformed_signature_files(text: str) -> None:
    with pytest.raises(SignatureError):
        parse_signatures(text)


def test_public_key_text_roundtrip() -> None:
    k = generate_keypair("AeroForge components key 2026")
    pk = PublicKey.from_text(k.public.to_text())
    assert pk == k.public and not pk.is_test_key
    assert generate_keypair().public.is_test_key
    with pytest.raises(SignatureError):
        PublicKey.from_text("untrusted comment: x\nU0w4wmZ44Y/JshCYlpZCM92lff28OPbKUNm2iBm7sejPrf0FS1FjJ0op\n")


def _rsign() -> Path | None:
    p = REPO / ".tools" / "oracles" / "bin" / "rsign"
    return p if p.is_file() else (Path(shutil.which("rsign")) if shutil.which("rsign") else None)


@pytest.mark.oracle
def test_interop_with_rsign_oracle(tmp_path: Path) -> None:
    """Independent oracle: rsign2 (minisign author's Rust implementation, MIT).

    Built locally with ``cargo install rsign2 --locked --root .tools/oracles`` (git-ignored).
    """
    rsign = _rsign()
    if rsign is None:
        pytest.skip("rsign oracle not built (cargo install rsign2 --locked --root .tools/oracles)")
    msg = tmp_path / "m.txt"
    msg.write_bytes(b"AeroForge interop\n")
    # rsign -> AeroForge
    subprocess.run([rsign, "generate", "-E", "-W", "-p", tmp_path / "k.pub", "-s", tmp_path / "k.key",
                    "-c", "oracle key"], check=True, capture_output=True, stdin=subprocess.DEVNULL)
    subprocess.run([rsign, "sign", "-W", "-s", tmp_path / "k.key", "-x", tmp_path / "m.sig",
                    "-t", "oracle trusted comment", msg], check=True, capture_output=True,
                   stdin=subprocess.DEVNULL)
    pk = PublicKey.from_text((tmp_path / "k.pub").read_text())
    assert pk.key_id_hex in (tmp_path / "k.pub").read_text()
    blocks = parse_signatures((tmp_path / "m.sig").read_text())
    assert blocks[0].trusted_comment == "oracle trusted comment"
    assert list(verify(msg.read_bytes(), blocks, [pk])) == [pk.key_id_hex]
    # AeroForge -> rsign
    k = generate_keypair()
    (tmp_path / "a.pub").write_text(k.public.to_text())
    (tmp_path / "a.sig").write_text(sign(msg.read_bytes(), k, "aeroforge").to_text())
    ok = subprocess.run([rsign, "verify", "-p", tmp_path / "a.pub", "-x", tmp_path / "a.sig", msg],
                        capture_output=True, text=True)
    assert ok.returncode == 0, ok.stderr
    msg.write_bytes(b"tampered\n")
    bad = subprocess.run([rsign, "verify", "-p", tmp_path / "a.pub", "-x", tmp_path / "a.sig", msg],
                         capture_output=True, text=True)
    assert bad.returncode != 0


# ---------------------------------------------------------------------------------------
# keysets and trust roots
# ---------------------------------------------------------------------------------------
def test_keyset_validation() -> None:
    k = generate_keypair()
    ks = Keyset.parse(Keyset.build([k.public]))
    assert ks.version == 1 and ks.threshold == 1
    with pytest.raises(ManifestError, match="threshold"):
        Keyset.parse(Keyset.build([k.public], threshold=2))
    with pytest.raises(ManifestError, match="duplicate"):
        Keyset.parse(Keyset.build([k.public, k.public]))
    with pytest.raises(ManifestError):
        Keyset.parse(b'{"format": "something-else"}')


def test_release_trust_root_refuses_test_and_placeholder_keys() -> None:
    test_ks = Keyset.parse(Keyset.build([generate_keypair().public]))
    with pytest.raises(TrustError, match="throwaway test key"):
        test_ks.check_release()
    real = generate_keypair("AeroForge components key")
    ph = Keyset.parse(Keyset.build([real.public], comment="REPLACE with the real key"))
    with pytest.raises(TrustError, match="placeholder"):
        ph.check_release()
    Keyset.parse(Keyset.build([real.public])).check_release()


def test_packaged_keyset_absent_on_this_branch() -> None:
    """The maintainer commits the production keyset; until then the official source is unusable."""
    assert not (REPO / "python/aeroforge/components/trust/keyset.json").exists()
    with pytest.raises(TrustError, match="no production keyset"):
        load_packaged_keyset()


# ---------------------------------------------------------------------------------------
# index verification
# ---------------------------------------------------------------------------------------
def _idx(pub: Publisher) -> tuple[bytes, bytes]:
    return (pub.out / "index.json").read_bytes(), (pub.out / "index.json.minisig").read_bytes()


def test_index_unsigned_tampered_wrong_key(tmp_path: Path) -> None:
    pub = Publisher(tmp_path)
    pub.add_solver()
    raw = pub.publish(1)
    m = pub.manager(tmp_path / "store")
    _, sig = _idx(pub)
    with pytest.raises(SignatureError):
        m.verify_index(raw, b"", {})
    with pytest.raises(SignatureError):
        m.verify_index(raw.replace(b'"1.2.0"', b'"1.2.1"'), sig, {})
    with pytest.raises(SignatureError, match="threshold"):
        m.verify_index(raw, sign_detached(raw, [generate_keypair()]), {})
    idx, _, _ = m.verify_index(raw, sig, {})
    assert idx.version == 1


def test_threshold_two_of_three(tmp_path: Path) -> None:
    pub = Publisher(tmp_path, n_keys=3, threshold=2)
    pub.add_solver()
    raw = pub.publish(1, keys=pub.keys[:1])
    m = pub.manager(tmp_path / "store")
    with pytest.raises(SignatureError, match="1 valid signature"):
        m.verify_index(raw, (pub.out / "index.json.minisig").read_bytes(), {})
    raw = pub.publish(1, keys=pub.keys[1:])
    m.verify_index(raw, (pub.out / "index.json.minisig").read_bytes(), {})


def test_rollback_and_equivocation_refused(tmp_path: Path) -> None:
    pub = Publisher(tmp_path)
    pub.add_solver()
    raw1 = pub.publish(1)
    sig1 = (pub.out / "index.json.minisig").read_bytes()
    raw5 = pub.publish(5)
    sig5 = (pub.out / "index.json.minisig").read_bytes()
    m = pub.manager(tmp_path / "store")
    from aeroforge.components.manager import IndexSource

    with m.store.locked():
        idx, ks, chain = m.verify_index(raw5, sig5, {})
        m._accept_index(IndexSource(idx, ks), raw5, sig5, {}, chain, {"kind": "test"})
    with pytest.raises(RollbackError, match="older"):
        m.verify_index(raw1, sig1, {})
    pub.add_dataset()
    raw5b = pub.publish(5)
    with pytest.raises(RollbackError, match="equivocation"):
        m.verify_index(raw5b, (pub.out / "index.json.minisig").read_bytes(), {})
    m.verify_index(raw5, sig5, {})  # the same document again is fine


def test_expired_index_refused_unless_overridden(tmp_path: Path) -> None:
    pub = Publisher(tmp_path)
    pub.add_solver()
    issued = dt.datetime(2026, 1, 1, tzinfo=dt.UTC)
    raw = pub.publish(1, issued=issued, expires_days=10)
    sig = (pub.out / "index.json.minisig").read_bytes()
    m = pub.manager(tmp_path / "store")
    with pytest.raises(ExpiredIndexError, match="--allow-expired"):
        m.verify_index(raw, sig, {})
    idx, _, _ = m.verify_index(raw, sig, {}, allow_expired=True)
    assert idx.expires < dt.datetime.now(dt.UTC)


def test_key_rotation_chain(tmp_path: Path) -> None:
    pub = Publisher(tmp_path)
    pub.add_solver()
    pub.rotate()
    pub.rotate()
    raw = pub.publish(1)
    sig = (pub.out / "index.json.minisig").read_bytes()
    m = pub.manager(tmp_path / "store")
    with pytest.raises(TrustError, match="missing keyset transition"):
        m.verify_index(raw, sig, {})
    _idx, ks, chain = m.verify_index(raw, sig, pub.local_bundle_source())
    assert ks.version == 3 and [c.version for c in chain] == [2, 3]


def test_rotation_needs_old_and_new_signatures(tmp_path: Path) -> None:
    for kwargs in ({"sign_old": False}, {"sign_new": False}):
        d = tmp_path / str(len(list(tmp_path.iterdir())))
        pub = Publisher(d)
        pub.add_solver()
        pub.rotate(**kwargs)
        raw = pub.publish(1)
        m = pub.manager(d / "store")
        with pytest.raises(TrustError, match="threshold"):
            m.verify_index(raw, (pub.out / "index.json.minisig").read_bytes(),
                           pub.local_bundle_source())


def test_rotation_must_chain_to_trusted_keyset(tmp_path: Path) -> None:
    pub = Publisher(tmp_path)
    pub.add_solver()
    pub.rotate()
    raw = pub.publish(1)
    # a different client trust root: the transition names another predecessor
    other = Publisher(tmp_path / "other")
    m = other.manager(tmp_path / "store")
    with pytest.raises(TrustError):
        m.verify_index(raw, (pub.out / "index.json.minisig").read_bytes(), pub.local_bundle_source())


def test_trusted_keyset_never_moves_back(tmp_path: Path) -> None:
    from aeroforge.components.manager import IndexSource

    pub = Publisher(tmp_path)
    pub.add_solver()
    old_keys = list(pub.signing_keys)
    pub.rotate()
    raw = pub.publish(2)
    sig = (pub.out / "index.json.minisig").read_bytes()
    m = pub.manager(tmp_path / "store")
    tr = pub.local_bundle_source()
    with m.store.locked():
        idx, ks, chain = m.verify_index(raw, sig, tr)
        m._accept_index(IndexSource(idx, ks), raw, sig, tr, chain, {"kind": "test"})
    assert m.trusted_keyset().version == 2
    # an index signed by the retired key (keyset v1) is refused now
    pub.keyset_version = 1
    raw_old = pub.publish(3, keys=old_keys)
    with pytest.raises(TrustError, match="older than trusted"):
        m.verify_index(raw_old, (pub.out / "index.json.minisig").read_bytes(), {})
