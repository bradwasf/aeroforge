"""HTTPS-only downloads with resume, a hard size cap and hash verification (design §9.3).

Requests carry exactly ``User-Agent: aeroforge-components/1`` and ``Accept: */*`` (plus
``Range`` when resuming): no query strings, cookies, tokens, versions, platforms or identifiers.
Redirects must stay on ``https`` (at most 5). Nothing here is trusted until the caller has
verified the signature and hash.
"""

from __future__ import annotations

import hashlib
import os
import ssl
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from aeroforge.components.errors import NetworkError, VerificationError

__all__ = ["USER_AGENT", "default_ssl_context", "download", "fetch_bytes", "require_https"]

USER_AGENT = "aeroforge-components/1"
_CHUNK = 256 * 1024
#: Socket timeouts (connect and each read): small documents / artifact downloads.
CONNECT_TIMEOUT_S = 15.0
READ_TIMEOUT_S = 60.0


def require_https(url: str) -> str:
    if not isinstance(url, str) or not url.lower().startswith("https://"):
        raise NetworkError(f"only https:// sources are allowed, got {url!r}")
    if "@" in url.split("/", 3)[2]:
        raise NetworkError("credentials in URLs are not allowed")
    return url


def default_ssl_context() -> ssl.SSLContext:
    """System trust store; falls back to ``certifi`` when OpenSSL's default paths are empty
    (relocated runtimes such as python-build-standalone may have no default CA file)."""
    ctx = ssl.create_default_context()
    if ctx.cert_store_stats().get("x509_ca", 0) == 0:
        try:
            import certifi  # type: ignore[import-not-found]

            ctx.load_verify_locations(certifi.where())
        except ImportError:
            pass
    return ctx


class _HttpsOnlyRedirect(urllib.request.HTTPRedirectHandler):
    max_redirections = 5

    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any,
                         newurl: str) -> Any:
        if not newurl.lower().startswith("https://"):
            raise NetworkError(f"refused redirect to non-HTTPS URL {newurl!r}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _opener(ctx: ssl.SSLContext | None) -> urllib.request.OpenerDirector:
    return urllib.request.build_opener(
        urllib.request.HTTPSHandler(context=ctx or default_ssl_context()), _HttpsOnlyRedirect()
    )


def _request(url: str, extra: dict[str, str] | None = None) -> urllib.request.Request:
    headers = {"User-Agent": USER_AGENT, "Accept": "*/*"}
    headers.update(extra or {})
    return urllib.request.Request(require_https(url), headers=headers, method="GET")


def fetch_bytes(url: str, *, max_bytes: int, ssl_context: ssl.SSLContext | None = None) -> bytes:
    """GET a small document (index, signature, keyset), refusing more than ``max_bytes``."""
    try:
        with _opener(ssl_context).open(_request(url), timeout=CONNECT_TIMEOUT_S) as r:
            data = r.read(max_bytes + 1)
    except NetworkError:
        raise
    except urllib.error.HTTPError as e:
        raise NetworkError(f"cannot fetch {url}: {e}", status=e.code) from e
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise NetworkError(f"cannot fetch {url}: {e}") from e
    if len(data) > max_bytes:
        raise NetworkError(f"{url}: response larger than {max_bytes} bytes")
    return data


def download(url: str, dest: Path, *, size: int, sha256: str,
             ssl_context: ssl.SSLContext | None = None) -> Path:
    """Download ``url`` to ``dest`` (resuming ``dest.part``), verify size and SHA-256.

    The download never writes more than ``size`` bytes; a server sending more is refused.
    A partial file is kept for the next attempt only when it is a strict prefix length; a file
    whose hash does not match is deleted.
    """
    dest = Path(dest)
    part = dest.with_name(dest.name + ".part")
    have = part.stat().st_size if part.exists() else 0
    if have > size:
        part.unlink()
        have = 0
    if have < size:
        headers = {"Range": f"bytes={have}-"} if have else {}
        try:
            resp = _opener(ssl_context).open(_request(url, headers), timeout=READ_TIMEOUT_S)
        except NetworkError:
            raise
        except urllib.error.HTTPError as e:
            if e.code == 416 and have:
                part.unlink()  # server cannot resume: start over next time
            raise NetworkError(f"download of {url} failed: HTTP {e.code}") from e
        except (urllib.error.URLError, OSError, ValueError) as e:
            raise NetworkError(f"download of {url} failed: {e}") from e
        with resp:
            status = getattr(resp, "status", 200)
            if have and status == 206:
                cr = resp.headers.get("Content-Range", "")
                if not cr.startswith(f"bytes {have}-"):
                    raise NetworkError(f"{url}: unexpected Content-Range {cr!r}")
                mode = "ab"
            else:
                have, mode = 0, "wb"  # server ignored Range: restart
            with open(part, mode) as out:
                while True:
                    try:
                        chunk = resp.read(min(_CHUNK, size - have + 1))
                    except (OSError, ValueError) as e:
                        raise NetworkError(f"download of {url} interrupted: {e}") from e
                    if not chunk:
                        break
                    have += len(chunk)
                    if have > size:
                        out.close()
                        part.unlink()
                        raise NetworkError(f"{url}: more data than the signed size ({size} bytes)")
                    out.write(chunk)
    if have != size:
        raise NetworkError(f"{url}: incomplete download ({have} of {size} bytes); retry resumes")
    got = _sha256(part)
    if got != sha256:
        part.unlink()
        raise VerificationError(f"{url}: SHA-256 mismatch (got {got}, signed {sha256})")
    os.replace(part, dest)
    return dest


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()
