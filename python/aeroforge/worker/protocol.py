"""Wire format of the AeroForge remote worker (``aeroforge.worker/1``).

Transport: one JSON object per line over the worker's stdin/stdout (UTF-8, exact JSON from
:func:`aeroforge.model.canonical.exact_json`, which never emits a raw newline). The worker
opens no network socket: a local worker is a child process; a remote one is the same command
run through SSH (``ssh -T host aeroforge-worker serve-stdio``), which authenticates the
machine and user and encrypts the channel. See ``docs/execution/worker.md``.

Content addressing: a job spec is named by ``spec_id`` and a result by ``result_id``, the
SHA-256 of their exact JSON text (:func:`content_id`); key order and ``-0.0`` are part of
the text, so any edit changes the id. A spec also carries the analysis graph's cache key
and the key document it is the hash of, so the worker checks that what it is asked to
compute is what the key describes.

Authentication and integrity use the service token scheme: a per-worker token
(:func:`aeroforge.server.security.new_token`, 256 random bits) in an owner-only file,
presented in the ``hello`` message and compared with :func:`hmac.compare_digest`; each
result carries ``mac = HMAC-SHA256(token, result_id)`` (:mod:`hmac`), which the client
checks before it uses the result. No custom cryptography.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import math
from typing import Any

from aeroforge.model.canonical import exact_json

__all__ = [
    "JOB_SCHEMA",
    "MAX_LINE_BYTES",
    "PROTOCOL",
    "RESULT_SCHEMA",
    "content_id",
    "decode_line",
    "encode_line",
    "result_mac",
    "verify_mac",
]

PROTOCOL = "aeroforge.worker/1"
JOB_SCHEMA = "aeroforge.worker.job/1"
RESULT_SCHEMA = "aeroforge.worker.result/1"
#: Largest message accepted on either side [bytes]; larger lines are refused, not buffered.
MAX_LINE_BYTES = 256 * 1024 * 1024


def _refuse_constant(token: str) -> Any:
    raise ValueError(f"non-finite number {token} is not allowed")


def _finite_float(text: str) -> float:
    v = float(text)
    if not math.isfinite(v):  # a literal such as 1e999 overflows to infinity
        raise ValueError(f"number {text[:40]} is out of range")
    return v


def content_id(doc: Any) -> str:
    """SHA-256 (hex) of the exact JSON text of ``doc``."""
    return hashlib.sha256(exact_json(doc).encode("utf-8")).hexdigest()


def result_mac(token: str, result_id: str) -> str:
    """``HMAC-SHA256(token, result_id)`` (hex)."""
    return hmac.new(token.encode("utf-8"), result_id.encode("ascii"), hashlib.sha256).hexdigest()


def verify_mac(token: str, result_id: str, mac: Any) -> bool:
    return isinstance(mac, str) and hmac.compare_digest(result_mac(token, result_id), mac)


def encode_line(msg: dict[str, Any]) -> bytes:
    return exact_json(msg).encode("utf-8") + b"\n"


def decode_line(line: bytes) -> dict[str, Any]:
    """Parse one message (``ValueError`` if it is not a JSON object or holds a non-finite
    number: ``NaN``, ``Infinity`` or a literal that overflows, such as ``1e999``)."""
    if len(line) > MAX_LINE_BYTES:
        raise ValueError("message too large")
    try:
        msg = json.loads(line.decode("utf-8"), parse_constant=_refuse_constant,
                         parse_float=_finite_float)
    except RecursionError:  # deeper than the parser can follow: refused, never a crash
        raise ValueError("message nested too deeply") from None
    if not isinstance(msg, dict):
        raise ValueError("a message must be a JSON object")
    return msg
