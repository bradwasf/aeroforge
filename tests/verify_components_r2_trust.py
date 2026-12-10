"""Round-2 independent verification (T23, PR #38 at ec0a095): thresholds, rotation, rollback, freeze.

Every key is a throwaway generated at run time (in memory, or by the rsign2 oracle in a pytest
temporary directory that is deleted afterwards); no key is printed or committed. Strict xfails
name the round-2 defect IDs (R2-…) of ``validation/reports/components-verification.md``.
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
    VerificationError,
)
from aeroforge.components.keysets import Keyset, verify_threshold
from aeroforge.components.manager import IndexSource
from aeroforge.components.publish import sign_detached
from aeroforge.components.signing import PublicKey, generate_keypair, sign
from components_helpers import HttpsServer, Publisher, ThrowawayCA

REPO = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def ca(tmp_path_factory: pytest.TempPathFactory) -> ThrowawayCA:
    return ThrowawayCA(tmp_path_factory.mktemp("ca"))


def _accept(m, raw: bytes, sig: bytes, tr: dict | None = None, **kw) -> None:  # type: ignore[no-untyped-def]
    tr = tr or {}
    with m.store.locked():
        idx, ks, chain = m.verify_index(raw, sig, tr, **kw)
        m._accept_index(IndexSource(idx, ks), raw, sig, tr, chain, {"kind": "test"})


def _sig(pub: Publisher) -> bytes:
    return (pub.out / "index.json.minisig").read_bytes()


def _twin(a: Publisher, root: Path, source: str) -> Publisher:
    """A second source published by the same maintainer keys (same trust root)."""
    b = Publisher(root, source=source)
    b.keys, b.signing_keys, b.keyset_raw = a.keys, list(a.signing_keys), a.keyset_raw
    b.trust_file.write_bytes(a.keyset_raw)
    return b


# ---------------------------------------------------------------------------------------
# thresholds count distinct keys
# ---------------------------------------------------------------------------------------
def test_threshold_counts_distinct_public_keys_not_blocks() -> None:
    a, b, c = (generate_keypair() for _ in range(3))
    ks = Keyset.parse(Keyset.build([a.public, b.public, c.public], threshold=2))
    data = b"index"
    twice_a = sign_detached(data, [a, a])
    with pytest.raises(SignatureError, match="1 valid signature"):
        verify_threshold(data, twice_a, ks, "index")
    assert len(verify_threshold(data, sign_detached(data, [a, c]), ks, "index")) == 2


def test_same_public_key_under_two_ids_or_comments_is_refused() -> None:
    a = generate_keypair()
    relabelled = PublicKey(b"\x01" * 8, a.public.raw, "other id")  # same key, another key id
    with pytest.raises(ManifestError, match="same public key"):
        Keyset.parse(Keyset.build([a.public, relabelled], threshold=2))
    other_comment = PublicKey(a.public.key_id, a.public.raw, "second comment")
    with pytest.raises(ManifestError):
        Keyset.parse(Keyset.build([a.public, other_comment], threshold=2))


def test_signature_relabelled_with_another_keys_id_does_not_count() -> None:
    """A block by key A carrying key B's id must not count for B (or for A)."""
    a, b = generate_keypair(), generate_keypair()
    ks = Keyset.parse(Keyset.build([a.public, b.public], threshold=2))
    data = b"index"
    blk_a = sign(data, a, "t")
    forged = blk_a.to_text().encode()
    # rewrite the key id inside the base64 signature line
    import base64

    lines = forged.decode().splitlines()
    raw_sig = base64.b64decode(lines[1])
    lines[1] = base64.b64encode(raw_sig[:2] + b.public.key_id + raw_sig[10:]).decode()
    relabelled = ("\n".join(lines) + "\n").encode()
    with pytest.raises(SignatureError):
        verify_threshold(data, sign(data, a, "t").to_text().encode() + relabelled, ks, "index")


# ---------------------------------------------------------------------------------------
# key rotation across sources
# ---------------------------------------------------------------------------------------
def test_rotation_from_one_source_marks_an_old_only_source_stale_and_keeps_the_rest(
    tmp_path: Path, ca: ThrowawayCA
) -> None:
    a = Publisher(tmp_path / "a", source="source-a")
    a.add_solver("solver-a")
    a.publish(1)
    b = _twin(a, tmp_path / "b", "source-b")
    b.add_solver("solver-b")
    b.publish(1)
    with HttpsServer(a.out, ca) as sa, HttpsServer(b.out, ca) as sb:
        m = a.manager(tmp_path / "s", sa, ca)
        m.add_source("source-b", sb.url + "index.json")
        m.refresh()
        assert {x.id for _, x in m.available()} == {"solver-a", "solver-b"}
        a.rotate()  # keyset v2: one new key, the old key retired
        a.publish(2)
        m.refresh("source-a")
        ids = {x.id for _, x in m.available()}
        assert ids == {"solver-a"} and "source-b" in m.stale_sources
        m.install("solver-a")  # other sources keep working
        # source-b re-signs with the new keyset (no transition files needed: already trusted)
        b.signing_keys, b.keyset_version = list(a.signing_keys), 2
        b.publish(2)
        m.refresh("source-b")
        assert {x.id for _, x in m.available()} == {"solver-a", "solver-b"}
        m.install("solver-b")
        # source-b can never go back to keyset v1, even with a newer index version
        b.signing_keys, b.keyset_version = list(a.keys), 1
        b.publish(3)
        with pytest.raises(TrustError, match="older than trusted"):
            m.refresh("source-b")


def test_stored_old_keyset_index_counts_only_keys_still_trusted(tmp_path: Path) -> None:
    """VC-02 rule: an older-keyset index stays usable only if it meets the *current* threshold."""
    a = Publisher(tmp_path / "a", source="source-a", n_keys=2, threshold=1)
    a.add_solver("solver-a")
    b = _twin(a, tmp_path / "b", "source-b")
    b.add_dataset("data-b")
    b.signing_keys = [a.keys[0]]  # signed by key 0 only
    rawb = b.publish(1)
    c = _twin(a, tmp_path / "c", "source-c")
    c.add_dataset("data-c")
    c.signing_keys = [a.keys[1]]  # signed by key 1 only
    rawc = c.publish(1)
    m = a.manager(tmp_path / "s")
    _accept(m, rawb, _sig(b))
    _accept(m, rawc, _sig(c))
    # rotation to keyset v2 = {key 1, new key}: key 0 is retired
    prev = Keyset.parse(a.keyset_raw)
    new = generate_keypair()
    raw2 = Keyset.build([a.keys[1].public, new.public], version=2, threshold=1, previous=prev)
    (a.out / "keyset-2.json").write_bytes(raw2)
    (a.out / "keyset-2.json.minisig").write_bytes(sign_detached(raw2, [a.keys[0], new]))
    a.keyset_version, a._current_raw, a.signing_keys = 2, raw2, [new]  # type: ignore[attr-defined]
    rawa = a.publish(1)
    _accept(m, rawa, _sig(a), a.local_bundle_source())
    ids = {x.id for _, x in m.available()}
    assert ids == {"solver-a", "data-c"}, ids  # b (retired key only) is stale, c still counts
    assert set(m.stale_sources) == {"source-b"}


def test_mixed_old_and_new_keyset_signatures_do_not_combine(tmp_path: Path) -> None:
    a = Publisher(tmp_path, n_keys=2, threshold=2)
    a.add_solver()
    old = list(a.keys)
    new = a.rotate(n_new=2, threshold=2)
    raw = a.publish(1, keys=[old[0], new[0]])  # one old + one new signature, v2 needs 2 new
    m = a.manager(tmp_path / "s")
    with pytest.raises(SignatureError, match="1 valid signature"):
        m.verify_index(raw, _sig(a), a.local_bundle_source())
    m.verify_index(a.publish(1, keys=new), _sig(a), a.local_bundle_source())


def test_transition_signed_by_new_keys_only_or_old_keys_only_is_refused(tmp_path: Path) -> None:
    for sign_old, sign_new in ((False, True), (True, False)):
        a = Publisher(tmp_path / f"{sign_old}{sign_new}")
        a.add_solver()
        a.rotate(sign_old=sign_old, sign_new=sign_new)
        raw = a.publish(1)
        m = a.manager(tmp_path / f"s{sign_old}{sign_new}")
        with pytest.raises(TrustError):
            m.verify_index(raw, _sig(a), a.local_bundle_source())


# ---------------------------------------------------------------------------------------
# rollback, equivocation, freeze, expiry
# ---------------------------------------------------------------------------------------
def test_replayed_older_index_is_refused_online_and_from_a_bundle(
    tmp_path: Path, ca: ThrowawayCA
) -> None:
    from aeroforge.components.bundle import export_bundle, import_bundle

    pub = Publisher(tmp_path)
    pub.add_solver()
    pub.publish(1)
    with HttpsServer(pub.out, ca) as srv:
        old_store = pub.manager(tmp_path / "old", srv, ca)
        old_store.refresh()
        export_bundle(old_store, tmp_path / "v1.afbundle", ["fakesolver"])
        old_raw, old_sig = (pub.out / "index.json").read_bytes(), _sig(pub)
        pub.publish(2)
        m = pub.manager(tmp_path / "s", srv, ca)
        m.refresh()
        # the mirror replays v1
        (pub.out / "index.json").write_bytes(old_raw)
        (pub.out / "index.json.minisig").write_bytes(old_sig)
        with pytest.raises(RollbackError):
            m.refresh()
        m.remove_source(pub.source)  # forgetting the source keeps the state
        m.add_source(pub.source, srv.url + "index.json")
        with pytest.raises(RollbackError):
            m.refresh()
    with pytest.raises(RollbackError):
        import_bundle(m, tmp_path / "v1.afbundle")


def test_equivocation_same_version_other_bytes_is_refused(tmp_path: Path, ca: ThrowawayCA) -> None:
    pub = Publisher(tmp_path)
    pub.add_solver()
    pub.publish(5)
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "s", srv, ca)
        m.refresh()
        pub.add_dataset()
        pub.publish(5)
        with pytest.raises(RollbackError, match="equivocation"):
            m.refresh()


def test_expired_index_refused_for_refresh_and_install_freeze_bounded(
    tmp_path: Path, ca: ThrowawayCA
) -> None:
    pub = Publisher(tmp_path)
    pub.add_solver()
    issued = dt.datetime.now(dt.UTC) - dt.timedelta(days=1)
    pub.publish(1, issued=issued, expires_days=2)  # valid for one more day
    clock = {"t": dt.datetime.now(dt.UTC)}
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "s", srv, ca, now=lambda: clock["t"])
        m.refresh()
        clock["t"] += dt.timedelta(days=2)  # the mirror freezes: same index, now expired
        with pytest.raises(ExpiredIndexError):
            m.refresh()
        with pytest.raises(ExpiredIndexError):
            m.install("fakesolver")
        assert {x.id for _, x in m.available()} == {"fakesolver"}  # listing still works


def test_artifact_signed_only_by_a_retired_key_is_refused(tmp_path: Path, ca: ThrowawayCA) -> None:
    pub = Publisher(tmp_path)
    pub.add_solver()
    old = list(pub.keys)
    pub.rotate()
    pub.publish(1)
    # artifacts re-signed by the retired key only (index by the new key)
    for f in pub.out.glob("*.tar.xz"):
        Path(f"{f}.minisig").write_bytes(sign_detached(f.read_bytes(), old))
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "s", srv, ca)
        m.refresh()
        with pytest.raises((SignatureError, VerificationError)):
            m.install("fakesolver")
    assert not m.installed()


# ---------------------------------------------------------------------------------------
# R2-T1: unbounded transition fetches before any verification
# ---------------------------------------------------------------------------------------
@pytest.mark.xfail(
    strict=True,
    reason="R2-T1: refresh() fetches every keyset transition named by "
    "the unverified index (keyset_version) before verifying the first one; a hostile "
    "mirror controls the number of requests",
)
def test_refresh_does_not_fetch_an_unbounded_transition_chain(
    tmp_path: Path, ca: ThrowawayCA
) -> None:
    pub = Publisher(tmp_path)
    pub.add_solver()
    pub.keyset_version = 200  # claimed in the (unsigned-by-trusted) index
    pub.publish(1, keys=[generate_keypair()])  # signed by a stranger
    for v in range(2, 201):  # the hostile mirror answers every request
        (pub.out / f"keyset-{v}.json").write_bytes(b"{}")
        (pub.out / f"keyset-{v}.json.minisig").write_bytes(b"x")
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "s", srv, ca)
        with pytest.raises((TrustError, ManifestError, SignatureError)):
            m.refresh()
        n = sum(1 for r in srv.requests if "keyset-" in r["path"])
    # verifying link by link would stop at the first invalid record (2 requests)
    assert n <= 4, f"{n} transition requests before the first verification failure"


# ---------------------------------------------------------------------------------------
# rsign2 oracle: throwaway minisign key files made by the reference implementation
# ---------------------------------------------------------------------------------------
def _rsign() -> Path | None:
    p = REPO / ".tools" / "oracles" / "bin" / "rsign"
    return p if p.is_file() else (Path(shutil.which("rsign")) if shutil.which("rsign") else None)


@pytest.mark.oracle
@pytest.mark.skipif(
    _rsign() is None,
    reason="rsign oracle not built (cargo install rsign2 --locked --root .tools/oracles)",
)
def test_rsign_made_threshold_keyset_and_rotation(tmp_path: Path, ca: ThrowawayCA) -> None:
    """2-of-2 keyset of minisign key files generated by rsign2; index signed by rsign2 only."""
    rs = _rsign()
    assert rs is not None
    kd = tmp_path / "keys"
    kd.mkdir()
    pubs = []
    try:
        for i in range(3):
            subprocess.run(
                [
                    str(rs),
                    "generate",
                    "-E",
                    "-W",
                    "-p",
                    str(kd / f"k{i}.pub"),
                    "-s",
                    str(kd / f"k{i}.key"),
                    "-c",
                    "AEROFORGE THROWAWAY TEST KEY",
                ],
                check=True,
                capture_output=True,
            )
            pubs.append(PublicKey.from_text((kd / f"k{i}.pub").read_text()))
        pub = Publisher(tmp_path / "pub")
        pub.keyset_raw = Keyset.build(pubs[:2], threshold=2)
        pub.trust_file.write_bytes(pub.keyset_raw)
        pub.add_solver()
        raw = pub.publish(1, keys=[])
        idx = pub.out / "index.json"
        sigs = b""
        for i in (0, 1):
            out = kd / f"s{i}"
            subprocess.run(
                [str(rs), "sign", "-W", "-s", str(kd / f"k{i}.key"), "-x", str(out), str(idx)],
                check=True,
                capture_output=True,
            )
            sigs += out.read_bytes()
        m = pub.manager(tmp_path / "s")
        with pytest.raises(SignatureError):  # one rsign signature is below 2-of-2
            m.verify_index(raw, (kd / "s0").read_bytes(), {})
        with pytest.raises(SignatureError):  # the same rsign signature twice still 1
            m.verify_index(raw, (kd / "s0").read_bytes() * 2, {})
        m.verify_index(raw, sigs, {})
        # rotation record signed with rsign: old 2-of-2 and new key 2
        prev = Keyset.parse(pub.keyset_raw)
        raw2 = Keyset.build([pubs[2]], version=2, threshold=1, previous=prev)
        k2 = kd / "keyset-2.json"
        k2.write_bytes(raw2)
        tsig = b""
        for i in (0, 1, 2):
            subprocess.run(
                [
                    str(rs),
                    "sign",
                    "-W",
                    "-s",
                    str(kd / f"k{i}.key"),
                    "-x",
                    str(kd / f"t{i}"),
                    str(k2),
                ],
                check=True,
                capture_output=True,
            )
            tsig += (kd / f"t{i}").read_bytes()
        pub.keyset_version = 2
        raw_v2 = pub.publish(2, keys=[])
        subprocess.run(
            [str(rs), "sign", "-W", "-s", str(kd / "k2.key"), "-x", str(kd / "i2"), str(idx)],
            check=True,
            capture_output=True,
        )
        _accept(m, raw_v2, (kd / "i2").read_bytes(), {2: (raw2, tsig)})
        assert m.trusted_keyset().version == 2
    finally:
        shutil.rmtree(kd, ignore_errors=True)
    assert not kd.exists()
