"""Test harness for the component manager: throwaway keys, a publisher, a local HTTPS server.

Every key is generated at run time in memory or in a pytest temporary directory and is never
committed (design §4.5). The HTTPS server uses a throwaway CA created per test session; the
client trusts it through an injected ``ssl.SSLContext`` only.
"""

from __future__ import annotations

import base64
import datetime as _dt
import hashlib
import http.server
import ipaddress
import json
import os
import shutil
import ssl
import threading
import zipfile
from pathlib import Path
from typing import Any

from _fake_exe import exe_name, write_fake
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from aeroforge.components.keysets import Keyset
from aeroforge.components.manager import ComponentManager, RuntimeInfo
from aeroforge.components.platforms import host_platform
from aeroforge.components.publish import (
    artifact_entry,
    build_index,
    make_tar_xz,
    make_wheelset_tar,
    sign_detached,
)
from aeroforge.components.signing import KeyPair, generate_keypair

POLICY_SHA = "0" * 64
HOST = host_platform()
HOST_PLATFORM = {"os": HOST.os, "arch": HOST.arch}
OTHER_PLATFORM = {"os": "windows" if HOST.os != "windows" else "linux", "arch": "x86_64"}


def fake_solver_source(banner: str) -> str:
    """The Python source of a fake solver: it prints ``banner`` and reads its input to the end
    (as ``echo BANNER; cat > /dev/null`` would)."""
    return f"import sys\nprint({banner!r}, flush=True)\nsys.stdin.read()\n"


# ---------------------------------------------------------------------------------------
# Throwaway TLS
# ---------------------------------------------------------------------------------------
class ThrowawayCA:
    """A throwaway CA and a localhost server certificate (pytest temporary directory)."""

    def __init__(self, d: Path) -> None:
        d.mkdir(parents=True, exist_ok=True)
        now = _dt.datetime.now(_dt.UTC)
        ca_key = ec.generate_private_key(ec.SECP256R1())
        ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "AeroForge throwaway test CA")])
        ca = (x509.CertificateBuilder().subject_name(ca_name).issuer_name(ca_name)
              .public_key(ca_key.public_key()).serial_number(x509.random_serial_number())
              .not_valid_before(now - _dt.timedelta(minutes=5))
              .not_valid_after(now + _dt.timedelta(days=1))
              .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
              .add_extension(x509.KeyUsage(digital_signature=True, key_cert_sign=True, crl_sign=True,
                                           content_commitment=False, key_encipherment=False,
                                           data_encipherment=False, key_agreement=False,
                                           encipher_only=False, decipher_only=False), critical=True)
              .add_extension(x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()), critical=False)
              .sign(ca_key, hashes.SHA256()))
        key = ec.generate_private_key(ec.SECP256R1())
        cert = (x509.CertificateBuilder()
                .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")]))
                .issuer_name(ca_name).public_key(key.public_key())
                .serial_number(x509.random_serial_number())
                .not_valid_before(now - _dt.timedelta(minutes=5))
                .not_valid_after(now + _dt.timedelta(days=1))
                .add_extension(x509.SubjectAlternativeName([
                    x509.DNSName("localhost"), x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]),
                    critical=False)
                .add_extension(x509.ExtendedKeyUsage([x509.oid.ExtendedKeyUsageOID.SERVER_AUTH]),
                               critical=False)
                .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()),
                               critical=False)
                .sign(ca_key, hashes.SHA256()))
        self.ca_pem = d / "ca.pem"
        self.ca_pem.write_bytes(ca.public_bytes(serialization.Encoding.PEM))
        self.cert_pem = d / "server.pem"
        self.cert_pem.write_bytes(cert.public_bytes(serialization.Encoding.PEM) + key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption()))

    def client_context(self) -> ssl.SSLContext:
        return ssl.create_default_context(cafile=str(self.ca_pem))


class _Handler(http.server.BaseHTTPRequestHandler):
    server: HttpsServer

    def log_message(self, *args: Any) -> None:
        pass

    def do_GET(self) -> None:
        srv = self.server
        srv.requests.append({"path": self.path, "headers": dict(self.headers.items())})
        path = self.path.split("?", 1)[0].lstrip("/")
        if path in srv.redirects:
            self.send_response(302)
            self.send_header("Location", srv.redirects[path])
            self.end_headers()
            return
        f = srv.root / path
        if not f.is_file() or ".." in path:
            self.send_error(404)
            return
        data = f.read_bytes()
        if path in srv.oversize:
            data = data + b"X" * srv.oversize[path]
        start = 0
        rng = self.headers.get("Range")
        if rng and rng.startswith("bytes=") and srv.support_range:
            start = int(rng[6:].split("-")[0])
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{len(data) - 1}/{len(data)}")
        else:
            self.send_response(200)
        body = data[start:]
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        cut = srv.truncate.pop(path, None)
        if cut is not None:
            self.wfile.write(body[:cut])
            self.wfile.flush()
            self.close_connection = True
            try:
                self.connection.shutdown(2)
            except OSError:
                pass
            return
        self.wfile.write(body)


class HttpsServer(http.server.ThreadingHTTPServer):
    """Serves ``root`` over HTTPS on 127.0.0.1 with Range support and fault injection."""

    daemon_threads = True

    def __init__(self, root: Path, ca: ThrowawayCA) -> None:
        super().__init__(("127.0.0.1", 0), _Handler)
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(str(ca.cert_pem))
        self.socket = ctx.wrap_socket(self.socket, server_side=True)
        self.root = root
        self.requests: list[dict[str, Any]] = []
        self.redirects: dict[str, str] = {}
        self.truncate: dict[str, int] = {}
        self.oversize: dict[str, int] = {}
        self.support_range = True
        self.thread = threading.Thread(target=self.serve_forever, daemon=True)

    @property
    def url(self) -> str:
        return f"https://127.0.0.1:{self.server_address[1]}/"

    def __enter__(self) -> HttpsServer:
        self.thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self.shutdown()
        self.server_close()


# ---------------------------------------------------------------------------------------
# Publisher
# ---------------------------------------------------------------------------------------
def make_wheel(out_dir: Path, name: str, version: str, module_text: str) -> Path:
    """Build a minimal valid pure-Python wheel (METADATA, WHEEL, RECORD with hashes)."""
    pkg = name.replace("-", "_")
    files = {
        f"{pkg}/__init__.py": module_text.encode(),
        f"{pkg}-{version}.dist-info/METADATA": (
            f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\nLicense-Expression: MIT\n").encode(),
        f"{pkg}-{version}.dist-info/WHEEL": b"Wheel-Version: 1.0\nGenerator: aeroforge-tests\n"
                                             b"Root-Is-Purelib: true\nTag: py3-none-any\n",
    }
    record_lines = []
    for p, data in files.items():
        dig = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
        record_lines.append(f"{p},sha256={dig},{len(data)}")
    record_lines.append(f"{pkg}-{version}.dist-info/RECORD,,")
    files[f"{pkg}-{version}.dist-info/RECORD"] = ("\n".join(record_lines) + "\n").encode()
    whl = out_dir / f"{pkg}-{version}-py3-none-any.whl"
    with zipfile.ZipFile(whl, "w", zipfile.ZIP_DEFLATED) as zf:
        for p, data in files.items():
            zf.writestr(p, data)
    return whl


def base_manifest(cid: str, version: str, revision: int, kind: str, **over: Any) -> dict[str, Any]:
    m: dict[str, Any] = {
        "id": cid, "version": version, "revision": revision, "kind": kind,
        "name": f"Test {cid}", "summary": f"test component {cid}",
        "validation_status": "implemented",
        "licence": {"expression": "MIT", "verdict": "pass", "reasons": ["MIT: allowed"],
                    "policy_sha256": POLICY_SHA, "evidence": "test fixture",
                    "redistribution": "redistributable", "requires_acceptance": False},
        "upstream": {"name": cid, "version": version},
        "provenance": {"recipe": {"files": []}, "builder": {"host": "pytest"},
                       "built_at": "2026-12-10T00:00:00Z"},
        "requires": {"disk_bytes": 0},
        "artifacts": [],
    }
    for k, v in over.items():
        if k == "licence":
            m["licence"] = {**m["licence"], **v}
        else:
            m[k] = v
    return m


class Publisher:
    """Builds signed test repositories with the production publishing code."""

    def __init__(self, root: Path, *, source: str = "test-source", n_keys: int = 1,
                 threshold: int = 1) -> None:
        self.root = root
        self.out = root / "pub"
        self.work = root / "work"
        self.out.mkdir(parents=True, exist_ok=True)
        self.work.mkdir(parents=True, exist_ok=True)
        self.source = source
        self.keys: list[KeyPair] = [generate_keypair() for _ in range(n_keys)]
        self.keyset_raw = Keyset.build([k.public for k in self.keys], threshold=threshold)
        self.trust_file = root / "trust-root.json"
        self.trust_file.write_bytes(self.keyset_raw)
        self.keyset_version = 1
        self.manifests: list[dict[str, Any]] = []
        self.signing_keys = list(self.keys)

    # -- components ------------------------------------------------------------------------
    def add_solver(self, cid: str = "fakesolver", version: str = "1.2.0", revision: int = 1, *,
                   banner: str | None = None, platforms: list[dict[str, Any]] | None = None,
                   with_source: bool = False, extra_files: dict[str, bytes] | None = None,
                   toolchain_source: str | None = None, **over: Any) -> dict[str, Any]:
        banner = banner or f"FAKESOLVER Version {version}"
        arts = []
        for plat in platforms or [HOST_PLATFORM]:
            tree = self.work / f"{cid}-{version}-{revision}-{plat['os']}-{plat['arch']}"
            shutil.rmtree(tree, ignore_errors=True)
            (tree / "bin").mkdir(parents=True)
            # prints its banner and reads its input to the end (tests/_fake_exe.py)
            write_fake(tree / "bin" / cid, fake_solver_source(banner))
            (tree / "LICENSE").write_text("MIT test licence\n")
            for rel, data in (extra_files or {}).items():
                (tree / rel).parent.mkdir(parents=True, exist_ok=True)
                (tree / rel).write_bytes(data)
            name = f"{cid}-{version}-r{revision}-{plat['os']}-{plat['arch']}.tar.xz"
            facts = make_tar_xz(tree, self.out / name)
            arts.append(artifact_entry(self.out / name, role="payload", platform=plat,
                                       fmt="tar.xz", installed_size=facts["installed_size"],
                                       tree_sha256=facts["tree_sha256"], files=facts["files"]))
        for plat in (platforms or [HOST_PLATFORM]) if toolchain_source else []:
            # a per-platform toolchain source shared by every component that names it
            tname = f"{toolchain_source}-{plat['os']}-{plat['arch']}.tar.xz"
            (self.out / tname).write_bytes(f"toolchain source {toolchain_source} {plat}\n".encode() * 64)
            e = artifact_entry(self.out / tname, role="source",
                               platform={"os": plat["os"], "arch": plat["arch"]}, fmt="file",
                               installed_size=(self.out / tname).stat().st_size)
            arts.append({**e, "toolchain": True})
        if with_source:
            src = self.work / f"{cid}-{version}-src"
            shutil.rmtree(src, ignore_errors=True)
            src.mkdir(parents=True)
            (src / "README").write_text("corresponding source\n")
            name = f"{cid}-{version}-r{revision}-source.tar.xz"
            facts = make_tar_xz(src, self.out / name)
            arts.append(artifact_entry(self.out / name, role="source", platform="any",
                                       fmt="tar.xz", installed_size=facts["installed_size"],
                                       tree_sha256=facts["tree_sha256"], files=facts["files"]))
        m = base_manifest(cid, version, revision, "solver-binary", artifacts=arts,
                          entry_points={"executables": {cid: f"bin/{exe_name(cid)}"}},
                          detect={"executable": cid, "version_regex": r"FAKESOLVER Version (\S+)",
                                  "stdin": "quit\n", "expected_version": version}, **over)
        self.manifests.append(m)
        return m

    def add_dataset(self, cid: str = "testdata", version: str = "1.0.0", revision: int = 1,
                    files: dict[str, bytes] | None = None, **over: Any) -> dict[str, Any]:
        tree = self.work / f"{cid}-{version}-{revision}"
        shutil.rmtree(tree, ignore_errors=True)
        tree.mkdir(parents=True)
        for rel, data in (files or {"data/cases.json": b'{"cases": [1, 2, 3]}\n'}).items():
            (tree / rel).parent.mkdir(parents=True, exist_ok=True)
            (tree / rel).write_bytes(data)
        name = f"{cid}-{version}-r{revision}.tar.xz"
        facts = make_tar_xz(tree, self.out / name)
        art = artifact_entry(self.out / name, role="payload", platform="any", fmt="tar.xz",
                             installed_size=facts["installed_size"],
                             tree_sha256=facts["tree_sha256"], files=facts["files"])
        m = base_manifest(cid, version, revision, "dataset", artifacts=[art],
                          entry_points={"data_root": "data"}, **over)
        self.manifests.append(m)
        return m

    def add_wheelset(self, cid: str = "pywheels", version: str = "0.1.0", revision: int = 1, *,
                     dists: list[tuple[str, str, str]] | None = None,
                     runtime_provides: dict[str, str] | None = None,
                     python: str | None = None, **over: Any) -> dict[str, Any]:
        wdir = self.work / f"wheels-{cid}-{version}"
        shutil.rmtree(wdir, ignore_errors=True)
        wdir.mkdir(parents=True)
        entries = []
        for name, ver, text in dists or [("afdemo", "0.1.0", "VALUE = 'hello from afdemo'\n")]:
            whl = make_wheel(wdir, name, ver, text)
            entries.append({"file": whl.name, "name": name, "version": ver,
                            "sha256": hashlib.sha256(whl.read_bytes()).hexdigest(),
                            "size": whl.stat().st_size,
                            "upstream": {"url": f"https://example.invalid/{whl.name}",
                                         "sha256": hashlib.sha256(whl.read_bytes()).hexdigest()},
                            "modified": False, "removed": []})
        py = python or f"{HOST_RUNTIME.python}"
        name = f"{cid}-{version}-r{revision}-{HOST.os}-{HOST.arch}.wheelset.tar"
        make_wheelset_tar(entries, wdir, self.out / name, {"implementation": "cpython", "version": py})
        installed = 0
        for e in entries:
            with zipfile.ZipFile(wdir / e["file"]) as zf:
                installed += sum(i.file_size for i in zf.infolist())
        art = artifact_entry(self.out / name, role="payload", platform=HOST_PLATFORM,
                             fmt="wheelset.tar", installed_size=installed + 64 * 1024)
        m = base_manifest(cid, version, revision, "python-wheels", artifacts=[art],
                          requires={"disk_bytes": installed, "python": {
                              "implementation": "cpython", "version": py,
                              "runtime_provides": runtime_provides or {}}},
                          entry_points={"python_paths": ["site-packages"]}, **over)
        self.manifests.append(m)
        return m

    # -- keys ------------------------------------------------------------------------------
    def rotate(self, *, n_new: int = 1, threshold: int = 1, sign_old: bool = True,
               sign_new: bool = True) -> list[KeyPair]:
        """Write ``keyset-<N+1>.json`` (+ .minisig) and switch the index signing keys."""
        prev = Keyset.parse(self.current_keyset_raw())
        new = [generate_keypair() for _ in range(n_new)]
        raw = Keyset.build([k.public for k in new], version=prev.version + 1,
                           threshold=threshold, previous=prev)
        signers = (self.signing_keys if sign_old else []) + (new if sign_new else [])
        (self.out / f"keyset-{prev.version + 1}.json").write_bytes(raw)
        (self.out / f"keyset-{prev.version + 1}.json.minisig").write_bytes(sign_detached(raw, signers))
        self.keyset_version = prev.version + 1
        self._current_raw = raw
        self.signing_keys = new
        return new

    def current_keyset_raw(self) -> bytes:
        return getattr(self, "_current_raw", self.keyset_raw)

    # -- publishing ------------------------------------------------------------------------
    def publish(self, version: int = 1, *, expires_days: float = 30,
                issued: _dt.datetime | None = None, revoked: list[dict[str, Any]] | None = None,
                sign_artifacts: bool = True, keys: list[KeyPair] | None = None) -> bytes:
        keys = keys if keys is not None else self.signing_keys
        raw = build_index(self.manifests, source=self.source, version=version,
                          expires_days=expires_days, keyset_version=self.keyset_version,
                          issued=issued, revoked=revoked)
        (self.out / "index.json").write_bytes(raw)
        (self.out / "index.json.minisig").write_bytes(sign_detached(raw, keys))
        if sign_artifacts:
            for m in self.manifests:
                for a in m["artifacts"]:
                    if a.get("upstream"):
                        continue
                    p = self.out / a["name"]
                    Path(f"{p}.minisig").write_bytes(sign_detached(p.read_bytes(), keys))
        return raw

    def manager(self, store: Path, server: HttpsServer | None = None, ca: ThrowawayCA | None = None,
                **kw: Any) -> ComponentManager:
        m = ComponentManager(store, trust_root=self.trust_file,
                             ssl_context=ca.client_context() if ca else None,
                             runtime=kw.pop("runtime", HOST_RUNTIME), **kw)
        if server is not None:
            m.add_source(self.source, server.url + "index.json")
        return m

    def local_bundle_source(self) -> dict[int, tuple[bytes, bytes]]:
        out = {}
        for f in self.out.glob("keyset-*.json"):
            v = int(f.stem.split("-")[1])
            out[v] = (f.read_bytes(), Path(f"{f}.minisig").read_bytes())
        return out


HOST_RUNTIME = RuntimeInfo.current()


def snapshot(root: Path) -> dict[str, tuple[int, int]]:
    """``{relpath: (size, mtime_ns)}`` of every file under ``root`` (for residue checks)."""
    out = {}
    for dirpath, _, files in os.walk(root):
        for f in files:
            p = Path(dirpath) / f
            try:
                st = p.lstat()
            except FileNotFoundError:
                continue
            out[p.relative_to(root).as_posix()] = (st.st_size, st.st_mtime_ns)
    return out


def read_json(p: Path) -> Any:
    return json.loads(Path(p).read_text())
