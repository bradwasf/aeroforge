#!/usr/bin/env python3
"""Verify a release directory before anyone trusts it (docs/release/process.md).

Independent of the Tauri CLI and of the signing step. Checks:

* every ``*.sig`` is a valid minisign signature (Ed25519; ``ED`` = BLAKE2b-512 pre-hashed) of its
  file **by the updater public key** (``desktop/updater/pubkey.txt`` or ``--pubkey``), including
  the global signature over the trusted comment, and the trusted comment's ``version:`` field
  *equals* ``--version`` (exact);
* ``latest.json``: version equals ``--version``; every platform's ``signature`` equals the
  ``.sig`` of the file its ``url`` names; every URL is https and under ``--base-url``; each
  platform key names the file built for it (``darwin-aarch64`` →
  ``AeroForge_<version>_aarch64.app.tar.gz``, ``linux-x86_64-deb`` → ``…_x86_64.deb``);
* ``SHA256SUMS`` matches every file it lists, and lists every other file in the directory
  (except its own minisign signature ``SHA256SUMS.minisig``, from ``scripts/release.sh``);
* with ``--sums-pubkey FILE`` (the release minisign public key, a ``minisign -G`` ``.pub`` file):
  ``SHA256SUMS.minisig`` exists, is a valid minisign signature of ``SHA256SUMS`` by that key
  (the same verifier as the ``.sig`` files), and its trusted comment is the one
  ``scripts/release.sh`` writes for this version, ``aeroforge v<version> commit <sha> file
  SHA256SUMS`` (the version compared exactly). Without it the signature is not checked, and the
  tool says so when one is present (issue #83).

Used by ``scripts/release/sign_release.py`` before it uploads anything, by the maintainer on a
freshly downloaded draft before publishing, and by ``promote_beta.py``. Needs ``cryptography`` (in uv.lock): ``uv run python desktop/scripts/...``.

    verify_release.py --dir dist --version 0.2.0 [--base-url URL] [--pubkey FILE]
                      [--sums-pubkey aeroforge-sums.pub]
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import sys
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

REPO = Path(__file__).resolve().parents[2]
DEFAULT_BASE = "https://github.com/bradwasf/aeroforge/releases/download/"


def _lines(b64_text: str) -> list[str]:
    return base64.b64decode(b64_text.strip()).decode().splitlines()


def load_pubkey(b64_text: str) -> tuple[bytes, Ed25519PublicKey]:
    raw = base64.b64decode(_lines(b64_text)[1])
    if len(raw) != 42 or raw[:2] != b"Ed":
        raise ValueError("not a minisign Ed25519 public key")
    return raw[2:10], Ed25519PublicKey.from_public_bytes(raw[10:])


def verify_sig(data: bytes, sig_b64: str, key_id: bytes, pk: Ed25519PublicKey) -> str:
    """Verify a minisign signature; return the trusted comment. Raises ValueError."""
    lines = _lines(sig_b64)
    if len(lines) < 4 or not lines[2].startswith("trusted comment: "):
        raise ValueError("malformed minisign signature")
    raw = base64.b64decode(lines[1])
    if len(raw) != 74:
        raise ValueError("malformed signature block")
    alg, kid, sig = raw[:2], raw[2:10], raw[10:]
    if kid != key_id:
        raise ValueError(f"signed by key {kid[::-1].hex().upper()}, expected {key_id[::-1].hex().upper()}")
    msg = hashlib.blake2b(data, digest_size=64).digest() if alg == b"ED" else data if alg == b"Ed" else None
    if msg is None:
        raise ValueError(f"unknown signature algorithm {alg!r}")
    trusted = lines[2][len("trusted comment: "):]
    try:
        pk.verify(sig, msg)
        pk.verify(base64.b64decode(lines[3]), sig + trusted.encode())
    except InvalidSignature:
        raise ValueError("signature does not verify") from None
    return trusted


def signed_version(trusted: str) -> str | None:
    """The ``version:`` field of a trusted comment (``timestamp:…\tfile:…\tversion:…``).

    The comment is split into its tab-separated fields and the version compared exactly: the
    ``file:`` field also contains a version (``AeroForge_0.2.0_…``) and ``0.1.0`` is a prefix of
    ``0.1.0-beta.1``, so a substring test would accept an artifact signed for another version.
    Returns ``None`` when the field is missing or appears more than once.
    """
    found = [f[len("version:"):] for f in trusted.split("\t") if f.startswith("version:")]
    return found[0] if len(found) == 1 else None


#: Update-artifact suffix per OS (package_updates.py names them ``AeroForge_<v>_<arch><suffix>``).
#: Linux has no two-part key: its update artifacts are the ``.deb`` and ``.rpm`` packages
#: (``linux-<arch>-deb`` / ``-rpm``); there is no AppImage (docs/release/third-party.md).
_SUFFIX = {"darwin": ".app.tar.gz", "windows": "-setup.exe"}


def platform_mismatch(key: str, name: str, version: str) -> str | None:
    """Why ``name`` is not the update artifact for platform ``key`` (``None`` if it is)."""
    parts = key.split("-")
    if (len(parts) not in (2, 3) or parts[1] not in {"x86_64", "aarch64"}
            or (len(parts) == 2 and parts[0] not in _SUFFIX)
            or (len(parts) == 3 and (parts[0] != "linux" or parts[2] not in {"deb", "rpm"}))):
        return f"unknown platform key {key!r}"
    osname, arch = parts[0], parts[1]
    suffix = f".{parts[2]}" if len(parts) == 3 else _SUFFIX[osname]
    if name != f"AeroForge_{version}_{arch}{suffix}":
        return f"{key} names {name}, not AeroForge_{version}_{arch}{suffix}"
    return None


SUMS_SIG = "SHA256SUMS.minisig"


def sums_signature_errors(d: Path, version: str, sums_pub_text: str) -> list[str]:
    """Why ``SHA256SUMS.minisig`` in ``d`` is not a signature of ``SHA256SUMS`` for ``version`` by
    the minisign public key ``sums_pub_text`` (the ``.pub`` file's text). Empty if it is.

    ``scripts/release.sh`` signs with the trusted comment ``aeroforge <tag> commit <sha> file
    SHA256SUMS`` and the tag is ``v<version>`` (``release_tools.py versions``): the comment's
    whitespace-separated fields are compared exactly, so a signature made for another release
    (or for another file) is refused even though the key is right."""
    sig, sums = d / SUMS_SIG, d / "SHA256SUMS"
    if not sig.is_file():
        return [f"{SUMS_SIG} is missing (--sums-pubkey was given)"]
    if not sums.is_file():
        return []  # reported by verify_dir
    try:
        key_id, pk = load_pubkey(base64.b64encode(sums_pub_text.encode()).decode())
        trusted = verify_sig(sums.read_bytes(), base64.b64encode(sig.read_bytes()).decode(), key_id, pk)
    except (OSError, ValueError, IndexError, UnicodeDecodeError) as e:
        return [f"{SUMS_SIG}: {e}"]
    f = trusted.split()
    if len(f) != 6 or f[0] != "aeroforge" or f[1] != f"v{version}" or f[2] != "commit" or f[4:] != ["file", "SHA256SUMS"]:
        return [f"{SUMS_SIG}: trusted comment is not 'aeroforge v{version} commit <sha> file SHA256SUMS': {trusted!r}"]
    return []


def verify_dir(d: Path, version: str, base_url: str, pubkey_text: str,
               sums_pub_text: str | None = None) -> list[str]:
    errors: list[str] = []
    key_id, pk = load_pubkey(pubkey_text)
    sigs = {}
    for s in sorted(d.glob("*.sig")):
        target = d / s.name[: -len(".sig")]
        try:
            trusted = verify_sig(target.read_bytes(), s.read_text(), key_id, pk)
            if signed_version(trusted) != version:  # exact, never a substring
                errors.append(f"{s.name}: trusted comment does not name version {version}: {trusted!r}")
            sigs[target.name] = s.read_text().strip()
        except (OSError, ValueError) as e:
            errors.append(f"{s.name}: {e}")
    if not sigs:
        errors.append("no signed update artifacts")
    missing = [n for n in ("latest.json", "SHA256SUMS") if not (d / n).is_file()]
    if missing:
        return [*errors, f"missing {', '.join(missing)}"]
    m = json.loads((d / "latest.json").read_text())
    if m.get("version") != version:
        errors.append(f"latest.json version {m.get('version')!r} != {version}")
    for plat, entry in m.get("platforms", {}).items():
        url = entry.get("url", "")
        name = url.rsplit("/", 1)[-1]
        if not url.startswith("https://") or not url.startswith(base_url):
            errors.append(f"latest.json {plat}: URL {url} is not under {base_url}")
        if (why := platform_mismatch(plat, name, version)) is not None:
            errors.append(f"latest.json {plat}: {why}")
        if sigs.get(name) != entry.get("signature", "").strip():
            errors.append(f"latest.json {plat}: signature differs from {name}.sig")
    listed = set()
    for line in (d / "SHA256SUMS").read_text().splitlines():
        digest, name = line.split(maxsplit=1)
        name = name.lstrip("*")
        listed.add(name)
        f = d / name
        if not f.is_file() or hashlib.sha256(f.read_bytes()).hexdigest() != digest:
            errors.append(f"SHA256SUMS: {name} missing or different")
    # artifacts-<target>.json is build metadata for the sign job, not a release asset
    unlisted = {f.name for f in d.iterdir() if f.is_file() and not f.name.startswith("artifacts-")}
    # SHA256SUMS.minisig (scripts/release.sh) signs SHA256SUMS and so cannot be listed in it;
    # it is checked with the release minisign public key (release_tools.py verify-minisig)
    unlisted -= listed | {"SHA256SUMS", "SHA256SUMS.minisig"}
    if unlisted:
        errors.append(f"SHA256SUMS does not cover: {sorted(unlisted)}")
    if sums_pub_text is not None:
        errors += sums_signature_errors(d, version, sums_pub_text)
    return errors


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dir", type=Path, required=True)
    ap.add_argument("--version", required=True)
    ap.add_argument("--base-url", help=f"expected URL prefix (default {DEFAULT_BASE}v<version>/)")
    ap.add_argument("--pubkey", type=Path, default=REPO / "desktop" / "updater" / "pubkey.txt")
    ap.add_argument("--sums-pubkey", type=Path, default=None,
                    help="the release minisign public key (.pub): also verify SHA256SUMS.minisig")
    args = ap.parse_args(argv)
    base = args.base_url or f"{DEFAULT_BASE}v{args.version}/"
    sums_pub = args.sums_pubkey.read_text() if args.sums_pubkey is not None else None
    errors = verify_dir(args.dir, args.version, base, args.pubkey.read_text(), sums_pub)
    for e in errors:
        print(f"FAIL {e}", file=sys.stderr)
    if not errors:
        print(f"OK: {args.dir} verifies for {args.version} against {args.pubkey}"
              + (f" and {SUMS_SIG} against {args.sums_pubkey}" if sums_pub is not None else ""))
        if sums_pub is None and (args.dir / SUMS_SIG).exists():
            print(f"NOTE: {SUMS_SIG} was NOT checked; pass --sums-pubkey FILE to verify it")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
