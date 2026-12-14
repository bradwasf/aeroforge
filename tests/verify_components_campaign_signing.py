"""Signatures of the component manager against published standards (design §4.1, §4.2).

References:
- RFC 8032 (EdDSA), section 7.1 test vectors (``tests/data/components_campaign/``) and the
  algorithm of section 5.1, from which the oracle below is written. The oracle is test-only
  arithmetic used to produce and check reference values; the product uses pyca/cryptography.
- RFC 7693 Appendix A: BLAKE2b-512("abc").
- minisign file format, https://jedisct1.github.io/minisign/ ("Signature format", "Public key
  format"): ``base64(alg || key_id || sig)``, ``alg`` ``ED`` = ed25519(BLAKE2b-512(data)),
  ``global_signature`` = ed25519(sig || trusted_comment).

Every comparison is exact: signatures and digests are deterministic byte strings.
"""

from __future__ import annotations

import base64
import hashlib
import json
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from aeroforge.components import publish, signing
from aeroforge.components.errors import SignatureError

DATA = json.loads((Path(__file__).parent / "data" / "components_campaign"
                   / "rfc8032_ed25519_vectors.json").read_text(encoding="utf-8"))
VECTORS = DATA["vectors"]
IDS = [v["name"] for v in VECTORS]

# --------------------------------------------------------------------------------------------
# Independent Ed25519 oracle, written from RFC 8032 section 5.1 (extended coordinates).
P = 2**255 - 19
L = 2**252 + 27742317777372353535851937790883648493
D = (-121665 * pow(121666, P - 2, P)) % P
SQRT_M1 = pow(2, (P - 1) // 4, P)


def _recover_x(y: int, sign: int) -> int | None:
    if y >= P:
        return None
    x2 = (y * y - 1) * pow(D * y * y + 1, P - 2, P)
    if x2 == 0:
        return None if sign else 0
    x = pow(x2, (P + 3) // 8, P)
    if (x * x - x2) % P:
        x = x * SQRT_M1 % P
    if (x * x - x2) % P:
        return None
    if (x & 1) != sign:
        x = P - x
    return x


_BY = 4 * pow(5, P - 2, P) % P
_BX = _recover_x(_BY, 0)
B = (_BX, _BY, 1, _BX * _BY % P)
IDENT = (0, 1, 1, 0)


def _add(p, q):
    a = (p[1] - p[0]) * (q[1] - q[0]) % P
    b = (p[1] + p[0]) * (q[1] + q[0]) % P
    c = 2 * p[3] * q[3] * D % P
    d = 2 * p[2] * q[2] % P
    e, f, g, h = b - a, d - c, d + c, b + a
    return (e * f % P, g * h % P, f * g % P, e * h % P)


def _mul(s: int, p):
    q = IDENT
    while s:
        if s & 1:
            q = _add(q, p)
        p = _add(p, p)
        s >>= 1
    return q


def _eq(p, q) -> bool:
    return (p[0] * q[2] - q[0] * p[2]) % P == 0 and (p[1] * q[2] - q[1] * p[2]) % P == 0


def _enc(p) -> bytes:
    zi = pow(p[2], P - 2, P)
    x, y = p[0] * zi % P, p[1] * zi % P
    return int.to_bytes(y | ((x & 1) << 255), 32, "little")


def _dec(b: bytes):
    if len(b) != 32:
        return None
    y = int.from_bytes(b, "little")
    sign = y >> 255
    y &= (1 << 255) - 1
    x = _recover_x(y, sign)
    return None if x is None else (x, y, 1, x * y % P)


def _h(*parts: bytes) -> int:
    return int.from_bytes(hashlib.sha512(b"".join(parts)).digest(), "little")


def _expand(seed: bytes) -> tuple[int, bytes]:
    h = hashlib.sha512(seed).digest()
    a = int.from_bytes(h[:32], "little")
    a &= (1 << 254) - 8
    a |= 1 << 254
    return a, h[32:]


def oracle_public(seed: bytes) -> bytes:
    return _enc(_mul(_expand(seed)[0], B))


def oracle_sign(seed: bytes, msg: bytes) -> bytes:
    a, prefix = _expand(seed)
    pk = _enc(_mul(a, B))
    r = _h(prefix, msg) % L
    rb = _enc(_mul(r, B))
    k = _h(rb, pk, msg) % L
    return rb + int.to_bytes((r + k * a) % L, 32, "little")


def oracle_verify(pk: bytes, msg: bytes, sig: bytes) -> bool:
    if len(sig) != 64:
        return False
    a, r = _dec(pk), _dec(sig[:32])
    s = int.from_bytes(sig[32:], "little")
    if a is None or r is None or s >= L:
        return False
    k = _h(sig[:32], pk, msg) % L
    return _eq(_mul(8, _mul(s, B)), _mul(8, _add(r, _mul(k, a))))


# --------------------------------------------------------------------------------------------
# Independent minisign writer/reader written from the format specification.
def spec_pubkey_line(key_id: bytes, pk: bytes) -> str:
    return base64.b64encode(b"Ed" + key_id + pk).decode()


def spec_sign(seed: bytes, key_id: bytes, data: bytes, trusted: str, *, alg: bytes = b"ED") -> str:
    msg = hashlib.blake2b(data, digest_size=64).digest() if alg == b"ED" else data
    sig = oracle_sign(seed, msg)
    gsig = oracle_sign(seed, sig + trusted.encode())
    return (f"untrusted comment: spec oracle\n{base64.b64encode(alg + key_id + sig).decode()}\n"
            f"trusted comment: {trusted}\n{base64.b64encode(gsig).decode()}\n")


def spec_verify(pk: bytes, key_id: bytes, data: bytes, text: str) -> int:
    """Number of valid ``ED`` blocks by (key_id, pk) in ``text``; raises on a malformed file."""
    lines = [ln for ln in text.split("\n") if ln.strip()]
    assert len(lines) % 4 == 0
    good = 0
    for i in range(0, len(lines), 4):
        unt, sl, tl, gl = lines[i:i + 4]
        assert unt.startswith("untrusted comment: ") and tl.startswith("trusted comment: ")
        blob, gsig = base64.b64decode(sl, validate=True), base64.b64decode(gl, validate=True)
        assert len(blob) == 74 and len(gsig) == 64
        alg, kid, sig = blob[:2], blob[2:10], blob[10:]
        if kid != key_id or alg != b"ED":
            continue
        tc = tl[len("trusted comment: "):].encode()
        if (oracle_verify(pk, hashlib.blake2b(data, digest_size=64).digest(), sig)
                and oracle_verify(pk, sig + tc, gsig)):
            good += 1
    return good


def _key(v: dict) -> tuple[bytes, bytes]:
    return bytes.fromhex(v["secret_key"]), bytes.fromhex(v["public_key"])


def _product_keypair(seed: bytes, key_id: bytes) -> signing.KeyPair:
    sk = Ed25519PrivateKey.from_private_bytes(seed)
    return signing.KeyPair(signing.PublicKey(key_id, oracle_public(seed), "campaign key"), sk)


KID = bytes.fromhex("0123456789abcdef")


# ---------------------------------------------------------------------------------- B2, B1, B3
@pytest.mark.parametrize("v", VECTORS, ids=IDS)
def test_b2_oracle_reproduces_rfc8032_vectors(v):
    seed, pk = _key(v)
    msg, sig = bytes.fromhex(v["message"]), bytes.fromhex(v["signature"])
    assert oracle_public(seed) == pk
    assert oracle_sign(seed, msg) == sig
    assert oracle_verify(pk, msg, sig)


@pytest.mark.parametrize("v", VECTORS, ids=IDS)
def test_b1_product_primitive_agrees_with_rfc8032(v):
    """The Ed25519 primitive behind ``signing`` (pyca/cryptography, as the manager loads it)
    derives the RFC public key, produces the RFC signature and verifies it; any 1-bit flip in
    signature, message or key is refused."""
    seed, pk = _key(v)
    msg, sig = bytes.fromhex(v["message"]), bytes.fromhex(v["signature"])
    kp = _product_keypair(seed, KID)
    assert kp.private.sign(msg) == sig
    pub = signing.PublicKey(KID, pk)
    pub._ed().verify(sig, msg)  # raises on failure
    from cryptography.exceptions import InvalidSignature
    for bad_sig, bad_msg in ((sig[:5] + bytes([sig[5] ^ 1]) + sig[6:], msg),
                             (sig, msg + b"\x00"),
                             (sig[:40] + bytes([sig[40] ^ 0x80]) + sig[41:], msg)):
        with pytest.raises(InvalidSignature):
            pub._ed().verify(bad_sig, bad_msg)
    bad_pk = bytes([pk[0] ^ 1]) + pk[1:]
    try:
        signing.PublicKey(KID, bad_pk)._ed().verify(sig, msg)
    except (InvalidSignature, ValueError):
        pass
    else:
        pytest.fail("signature verified under a different public key")


def test_b3_blake2b_512_prehash_matches_rfc7693():
    ref = DATA["BLAKE2B_512_ABC"]
    assert signing._message(b"ED", b"abc").hex() == ref["digest"]
    assert signing._message(b"Ed", b"abc") == b"abc"


# ------------------------------------------------------------------------------------- B4, B6
@pytest.mark.parametrize("v", VECTORS, ids=IDS)
def test_b4_b6_product_minisign_blocks_follow_the_spec(v):
    """``signing.sign`` writes exactly the bytes the spec oracle writes (deterministic Ed25519)
    and the spec verifier accepts them; key id and algorithm sit where the spec puts them."""
    seed, pk = _key(v)
    data = bytes.fromhex(v["message"]) + b"component index"
    kp = _product_keypair(seed, KID)
    block = signing.sign(data, kp, "timestamp:1765700000\tfile:index.json")
    text = block.to_text()
    lines = text.splitlines()
    blob = base64.b64decode(lines[1])
    assert blob[:2] == b"ED" and blob[2:10] == KID and len(blob) == 74
    oracle_text = spec_sign(seed, KID, data, "timestamp:1765700000\tfile:index.json")
    assert lines[1:] == oracle_text.splitlines()[1:]  # untrusted comment is free text
    assert spec_verify(pk, KID, data, text) == 1
    # the public-key line is the spec's "Ed" || key_id || pk
    assert kp.public.to_base64() == spec_pubkey_line(KID, pk)
    assert kp.public.to_base64().startswith("RW")
    # the minisign CLI prints the key id as a little-endian 64-bit integer
    assert kp.public.key_id_hex == f"{int.from_bytes(KID, 'little'):016X}"


def test_b4_publish_threshold_file_is_one_standard_block_per_key():
    vs = VECTORS[:3]
    kps = [_product_keypair(_key(v)[0], bytes([i + 1]) * 8) for i, v in enumerate(vs)]
    data = b'{"format": "aeroforge.components.index"}\n'
    text = publish.sign_detached(data, kps, "campaign").decode()
    for i, v in enumerate(vs):
        assert spec_verify(_key(v)[1], bytes([i + 1]) * 8, data, text) == 1
    assert len([ln for ln in text.splitlines() if ln.strip()]) == 12


# ------------------------------------------------------------------------------------- B5, B7
@pytest.mark.parametrize("v", VECTORS, ids=IDS)
def test_b5_product_accepts_spec_signatures_and_refuses_tampering(v):
    seed, pk = _key(v)
    key = signing.PublicKey(KID, pk)
    data = b"artifact bytes " + bytes.fromhex(v["message"])
    tc = "timestamp:1765700000\tfile:x.tar.xz"
    text = spec_sign(seed, KID, data, tc)
    assert list(signing.verify(data, text, [key])) == [key.key_id_hex]
    # data changed
    with pytest.raises(SignatureError):
        signing.verify(data + b"!", text, [key])
    lines = text.splitlines()
    # signature byte flipped
    blob = bytearray(base64.b64decode(lines[1]))
    blob[20] ^= 1
    t2 = "\n".join([lines[0], base64.b64encode(bytes(blob)).decode(), *lines[2:]]) + "\n"
    with pytest.raises(SignatureError):
        signing.verify(data, t2, [key])
    # trusted comment changed (global signature no longer matches)
    t3 = "\n".join([*lines[:2], "trusted comment: timestamp:1765700001\tfile:x.tar.xz",
                    lines[3]]) + "\n"
    with pytest.raises(SignatureError):
        signing.verify(data, t3, [key])
    # global signature flipped
    g = bytearray(base64.b64decode(lines[3]))
    g[0] ^= 1
    t4 = "\n".join([*lines[:3], base64.b64encode(bytes(g)).decode()]) + "\n"
    with pytest.raises(SignatureError):
        signing.verify(data, t4, [key])
    # unknown key id: no signature at all (counts as none, design §4.2)
    other = signing.PublicKey(bytes(8), pk)
    assert signing.verify(data, text, [other]) == {}
    # legacy "Ed" by a trusted key is refused (spec: not by default)
    with pytest.raises(SignatureError):
        signing.verify(data, spec_sign(seed, KID, data, tc, alg=b"Ed"), [key])


def test_b5_other_minisign_algorithms_are_refused():
    """minisign's SLH-DSA blocks (``SL``) are not Ed25519: the parser refuses them."""
    seed, _ = _key(VECTORS[0])
    text = spec_sign(seed, KID, b"x", "t").splitlines()
    blob = bytearray(base64.b64decode(text[1]))
    blob[:2] = b"SL"
    bad = "\n".join([text[0], base64.b64encode(bytes(blob)).decode(), *text[2:]]) + "\n"
    with pytest.raises(SignatureError):
        signing.parse_signatures(bad)


@pytest.mark.parametrize("v", VECTORS, ids=IDS)
def test_b7_non_canonical_s_is_refused(v):
    """RFC 8032 §5.1.7: S >= L is invalid. S + L still fits 32 bytes; refused by the oracle and
    by ``signing.verify`` (signature malleability)."""
    seed, pk = _key(v)
    data = b"payload"
    tc = "t"
    text = spec_sign(seed, KID, data, tc).splitlines()
    blob = base64.b64decode(text[1])
    sig = blob[10:]
    s = int.from_bytes(sig[32:], "little") + L
    assert s < 2**256
    mall = sig[:32] + s.to_bytes(32, "little")
    msg = hashlib.blake2b(data, digest_size=64).digest()
    assert not oracle_verify(pk, msg, mall)
    gsig = oracle_sign(seed, mall + tc.encode())  # a valid global signature over the new bytes
    bad = (f"{text[0]}\n{base64.b64encode(blob[:10] + mall).decode()}\ntrusted comment: {tc}\n"
           f"{base64.b64encode(gsig).decode()}\n")
    with pytest.raises(SignatureError):
        signing.verify(data, bad, [signing.PublicKey(KID, pk)])
