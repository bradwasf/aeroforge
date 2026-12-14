"""Checkpoints for long analysis nodes (ARCHITECTURE §8): save progress to the
result store and resume deterministically.

A node receives ``ctx.checkpoint`` (a :class:`Checkpoint`, or ``None`` for an uncacheable
node, whose key is unique to one computation and so could never be resumed). The engine:

* loads ``refs/ckpt.<key>.json`` from the result store before the node starts, where
  ``<key>`` is the node's cache key: the checkpoint can only be resumed by exactly the same
  computation (node type, version, implementation digest, solver identity, settings, model
  slices, upstream keys, seed). A checkpoint that fails its checks (schema, key, SHA-256 of
  its state) is ignored with a warning and the node starts from the beginning;
* writes each :meth:`Checkpoint.save` atomically (temporary file, ``fsync``, rename), from
  the engine's process: a ``process`` node sends it over its result pipe, so it survives the
  node process being killed, and a ``kill -9`` of the engine's process loses at most the
  progress since the last save;
* deletes the checkpoint once the node's result is stored; it keeps it when the node fails,
  is cancelled, times out or is killed, so the next run resumes.

**Determinism.** A resumed run gives bit-identical outputs to an uninterrupted one when
(1) the work after a checkpoint depends only on the saved state and the node's inputs, and
(2) the state round-trips exactly. (2) is guaranteed by the encoding: every float is stored
as its IEEE 754 bit pattern (16 hex digits, big-endian), NumPy arrays and scalars as their
raw little-endian bytes with dtype and shape, so NaN payloads, signed zeros and subnormals
survive (``float.hex`` would lose NaN payloads). (1) is the
node's contract; the helpers make it easy: :meth:`Checkpoint.map` evaluates ``fn(i)`` for
``i = 0..n-1`` (each item must depend on ``i`` and the inputs only, e.g. a Monte Carlo
sample drawn from ``numpy.random.default_rng([ctx.seed, i])``), and :meth:`Checkpoint.fold`
folds items into an accumulator in index order, saving every ``every`` items. Both give
the same sequence of floating-point operations whether or not the run was interrupted.

Encoded values: ``None``, ``bool``, ``int``, ``str``, ``float``, ``list``, ``tuple``,
``dict`` with ``str`` keys (stored as ``[key, value]`` pairs, so a resumed dict iterates in
the order it was built: the result store writes JSON objects with sorted keys),
``numpy.ndarray`` (numeric or bool dtypes) and NumPy scalars, each as that exact type.
Anything else, subclasses included (an ``IntEnum`` member, a named tuple, an ``OrderedDict``,
a masked array), raises ``TypeError`` at :meth:`Checkpoint.save`. A checkpoint in the earlier
``aeroforge.checkpoint/1`` encoding (dicts as JSON objects) is ignored with a warning.
"""

from __future__ import annotations

import base64
import hashlib
import math
import re
import struct
from collections.abc import Callable
from typing import Any

from aeroforge.model.canonical import canonical_json

__all__ = ["SCHEMA", "Checkpoint", "CheckpointError", "make_doc", "pack", "ref_name", "unpack",
           "verify_doc"]

SCHEMA = "aeroforge.checkpoint/2"
#: earlier encoding: dicts as JSON objects, whose key order the result store does not keep
#: (it writes sorted keys); such a checkpoint is ignored with a warning (they are transient)
_OLD_SCHEMAS = frozenset({"aeroforge.checkpoint/1"})


class CheckpointError(ValueError):
    """A stored checkpoint that cannot be used (wrong schema, key or digest, bad encoding)."""


def ref_name(key: str) -> str:
    """Result-store ref holding the checkpoint of cache key ``key``."""
    return f"ckpt.{key}"


# --- exact encoding ----------------------------------------------------------------------
def pack(obj: Any) -> Any:
    """Encode ``obj`` as JSON-safe data that :func:`unpack` restores bit for bit.

    Types are matched exactly: a subclass (an ``IntEnum`` member, a named tuple, an
    ``OrderedDict`` or ``defaultdict``, a masked array, ``numpy.matrix``) would come back as
    its base type, without its class or extra state (a masked array without its mask), so a
    resumed run could compute something else; it raises ``TypeError`` like any other
    unsupported value."""
    import numpy as np

    t = type(obj)
    if obj is None or t is bool or t is str:
        return obj
    if t is int:
        return obj if -(2**53) <= obj <= 2**53 else {"$i": str(obj)}
    if t is float:
        return {"$f": struct.pack(">d", obj).hex()}
    if t is np.ndarray:
        if obj.dtype.kind not in "biufc":
            raise TypeError(f"checkpoint: array dtype {obj.dtype} is not supported")
        le = obj.dtype.newbyteorder("<")
        a = np.ascontiguousarray(obj, dtype=le)
        return {"$a": {"dtype": le.str, "shape": list(obj.shape),
                       "b64": base64.b64encode(a.tobytes()).decode("ascii")}}
    if isinstance(obj, np.generic) and t is obj.dtype.type:
        if obj.dtype.kind not in "biufc":
            raise TypeError(f"checkpoint: NumPy scalar {obj.dtype} is not supported")
        le = obj.dtype.newbyteorder("<")
        return {"$s": {"dtype": le.str,
                       "b64": base64.b64encode(np.asarray(obj, dtype=le).tobytes()).decode("ascii")}}
    if t is tuple:
        return {"$t": [pack(v) for v in obj]}
    if t is list:
        return [pack(v) for v in obj]
    if t is dict:
        if not all(type(k) is str for k in obj):
            raise TypeError("checkpoint: dict keys must be str")
        # a list of [key, value] pairs, not a JSON object: JSON writers (the result store
        # writes sorted keys) need not keep an object's key order, and a resumed node must
        # iterate its dict in the order it built it
        return {"$d": [[k, pack(v)] for k, v in obj.items()]}
    raise TypeError(f"checkpoint: cannot encode {t.__module__}.{t.__qualname__} (only the "
                    "exact types listed in aeroforge.graph.checkpoint are encoded)")


_HEX16 = re.compile(r"[0-9a-f]{16}")
_BIG_INT = re.compile(r"-?[1-9][0-9]*")
_SAFE_INT = 2**53


def _np_dtype(spec: Any) -> Any:
    """The dtype a ``$a``/``$s`` value names, only in the form :func:`pack` writes: a
    numeric or bool dtype (kinds ``b i u f c``) spelt as its little-endian ``str``
    (``<f8``, ``|u1``, ``|b1``); never a string, void, object, date or subarray dtype
    (issue #90: ``<U1`` and ``|V8`` were accepted)."""
    import numpy as np

    if not isinstance(spec, str):
        raise ValueError("a dtype must be a string")
    dt = np.dtype(spec)
    if dt.kind not in "biufc" or dt.subdtype is not None or dt.newbyteorder("<").str != spec:
        raise ValueError(f"dtype {spec!r} is not one pack writes")
    return dt


def _np_bytes(v: Any, keys: frozenset[str], dt: Any, count: int | None) -> bytes:
    """The raw bytes of a ``$a``/``$s`` value: exactly ``keys``, canonical base64 (what
    ``base64.b64encode`` writes), and ``count`` items of ``dt``."""
    if not (isinstance(v, dict) and set(v) == keys):
        raise ValueError(f"must be an object with exactly the keys {sorted(keys)}")
    b64 = v["b64"]
    if not isinstance(b64, str):
        raise ValueError("b64 must be a string")
    raw = base64.b64decode(b64, validate=True)
    if base64.b64encode(raw).decode("ascii") != b64:
        raise ValueError("b64 is not canonical base64")
    if count is not None and len(raw) != count * dt.itemsize:
        raise ValueError(f"{len(raw)} bytes do not hold {count} items of {dt.str}")
    return raw


def _shape(v: Any) -> tuple[int, ...]:
    shape = v.get("shape") if isinstance(v, dict) else None
    if not (isinstance(shape, list)
            and all(isinstance(n, int) and not isinstance(n, bool) and n >= 0 for n in shape)):
        raise ValueError("shape must be a list of non-negative ints")
    return tuple(shape)


def unpack(doc: Any) -> Any:
    """Inverse of :func:`pack` (``CheckpointError`` on malformed data).

    Only the shapes :func:`pack` writes are accepted (issue #90): a JSON int within
    ``+-2**53`` (``$i`` holds the canonical decimal of one outside it), ``$f`` as 16
    lowercase hex digits, ``$t`` and ``$d`` as lists, ``$a``/``$s`` with a dtype in pack's
    spelling, exactly their keys, a matching byte count and canonical base64. Anything else
    (``{"$t": "abc"}``, ``{"$i": " 12_3 "}``, ``{"$i": 1.5}``, a ``<U1`` or ``|V8`` array)
    is refused, so for every accepted document ``pack(unpack(doc)) == doc``."""
    import numpy as np

    if doc is None or isinstance(doc, bool | str):
        return doc
    if isinstance(doc, int):
        if not -_SAFE_INT <= doc <= _SAFE_INT:
            raise CheckpointError("checkpoint: an int outside +-2**53 must be stored as $i")
        return doc
    if isinstance(doc, list):
        return [unpack(v) for v in doc]
    if not isinstance(doc, dict) or len(doc) != 1:
        raise CheckpointError(f"checkpoint: malformed value {type(doc).__name__}")
    (tag, v), = doc.items()
    try:
        if tag == "$f":
            if not (isinstance(v, str) and _HEX16.fullmatch(v)):
                raise ValueError("a float must be 16 lowercase hex digits")
            return struct.unpack(">d", bytes.fromhex(v))[0]
        if tag == "$i":
            if not (isinstance(v, str) and _BIG_INT.fullmatch(v)):
                raise ValueError("an int must be its canonical decimal string")
            n = int(v)
            if -_SAFE_INT <= n <= _SAFE_INT:
                raise ValueError("an int within +-2**53 is stored as a JSON int")
            return n
        if tag == "$t":
            if not isinstance(v, list):
                raise ValueError("a tuple must be a list")
            return tuple(unpack(x) for x in v)
        if tag == "$d":
            if not isinstance(v, list):
                raise ValueError("a dict must be a list of [key, value] pairs")
            out: dict[str, Any] = {}
            for pair in v:
                if not (isinstance(pair, list) and len(pair) == 2 and isinstance(pair[0], str)):
                    raise ValueError("a dict item must be a [str, value] pair")
                if pair[0] in out:
                    raise ValueError(f"duplicate dict key {pair[0]!r}")
                out[pair[0]] = unpack(pair[1])
            return out
        if tag == "$a":
            dt = _np_dtype(v.get("dtype") if isinstance(v, dict) else None)
            shape = _shape(v)
            raw = _np_bytes(v, frozenset({"dtype", "shape", "b64"}), dt, math.prod(shape))
            arr = np.frombuffer(raw, dtype=dt).reshape(shape)
            return arr.astype(dt.newbyteorder("="), copy=True)
        if tag == "$s":
            dt = _np_dtype(v.get("dtype") if isinstance(v, dict) else None)
            raw = _np_bytes(v, frozenset({"dtype", "b64"}), dt, 1)
            if dt.kind == "b" and raw not in (b"\x00", b"\x01"):
                # a NumPy bool scalar is True or False, which pack writes as byte 1 or 0;
                # any other byte would unpack to True and repack as 1 (PR #109 review:
                # pack(unpack(doc)) == doc for every accepted doc). An array keeps its raw
                # bytes both ways, so "$a" needs no such check.
                raise ValueError("a bool scalar must be byte 0 or 1")
            return np.frombuffer(raw, dtype=dt).astype(dt.newbyteorder("="))[0]
    except (ValueError, TypeError, KeyError, AttributeError) as e:
        raise CheckpointError(f"checkpoint: malformed {tag} value: {e}") from e
    raise CheckpointError(f"checkpoint: unknown tag {tag!r}")


def _digest(packed: Any) -> str:
    return hashlib.sha256(canonical_json(packed).encode("utf-8")).hexdigest()


def make_doc(key: str, seq: int, state: Any) -> dict[str, Any]:
    """Stored form of checkpoint number ``seq`` of cache key ``key``."""
    packed = pack(state)
    return {"schema": SCHEMA, "key": key, "seq": seq, "state": packed, "sha256": _digest(packed)}


def verify_doc(doc: Any, key: str) -> tuple[int, Any]:
    """``(seq, state)`` of a stored checkpoint for ``key``; ``CheckpointError`` if it does
    not verify."""
    if isinstance(doc, dict) and doc.get("schema") in _OLD_SCHEMAS:
        raise CheckpointError(f"written in the earlier encoding {doc['schema']} (dict order "
                              f"not kept); this version reads {SCHEMA} only")
    if not isinstance(doc, dict) or doc.get("schema") != SCHEMA:
        raise CheckpointError(f"not an {SCHEMA} document")
    if doc.get("key") != key:
        raise CheckpointError("checkpoint belongs to another cache key")
    seq = doc.get("seq")
    if not isinstance(seq, int) or isinstance(seq, bool) or seq < 1:
        raise CheckpointError("checkpoint sequence number is invalid")
    try:
        ok = _digest(doc.get("state")) == doc.get("sha256")
    except (TypeError, ValueError) as e:
        raise CheckpointError(f"checkpoint state is not canonical JSON: {e}") from e
    if not ok:
        raise CheckpointError("checkpoint state failed its SHA-256 check")
    return seq, unpack(doc["state"])


# --- the node-facing object ----------------------------------------------------------------
class Checkpoint:
    """Checkpoint handle of one node execution (``ctx.checkpoint``).

    Parameters
    ----------
    key
        The node's cache key.
    resume
        ``(seq, state)`` of the verified checkpoint to resume from, or ``None``.
    sink
        Called with each stored document (the engine writes it to the result store).
    check
        Called between items by :meth:`map` and :meth:`fold` (cancellation, deadline).
    """

    def __init__(self, key: str, resume: tuple[int, Any] | None,
                 sink: Callable[[dict[str, Any]], None],
                 check: Callable[[], None] | None = None) -> None:
        self.key = key
        self._seq, self._state = resume if resume is not None else (0, None)
        self.resumed_seq = self._seq
        """Sequence number of the checkpoint the run resumed from (0: started fresh)."""
        self._sink = sink
        self._check = check or (lambda: None)

    def load(self) -> Any:
        """State saved by the last :meth:`save` (of this or an interrupted earlier run), or
        ``None``. Each call decodes a fresh copy."""
        if self._state is None:
            return None
        return unpack(pack(self._state))

    def save(self, state: Any) -> None:
        """Persist ``state`` (encoded exactly; see the module doc)."""
        doc = make_doc(self.key, self._seq + 1, state)
        self._sink(doc)
        self._seq += 1
        self._state = unpack(doc["state"])

    def fold(self, n: int, step: Callable[[Any, int], Any], init: Any, *, every: int) -> Any:
        """``acc = step(acc, i)`` for ``i`` in ``0..n-1`` from ``init``, saving
        ``{"done": i + 1, "acc": acc}`` every ``every`` items; resumes after the last save.
        Bit-identical to an uninterrupted fold when ``step`` depends only on ``acc``, ``i``
        and the node's inputs."""
        if n < 0 or every < 1:
            raise ValueError("need n >= 0 and every >= 1")
        st = self.load()
        done, acc = 0, init
        if st is not None:
            if not (isinstance(st, dict) and set(st) == {"done", "acc"}
                    and isinstance(st["done"], int) and 0 <= st["done"] <= n):
                raise CheckpointError("checkpoint state is not a fold state for this n")
            done, acc = st["done"], st["acc"]
        for i in range(done, n):
            self._check()
            acc = step(acc, i)
            if (i + 1) % every == 0 and i + 1 < n:
                self.save({"done": i + 1, "acc": acc})
        return acc

    def map(self, n: int, fn: Callable[[int], Any], *, every: int) -> list[Any]:
        """``[fn(0), ..., fn(n-1)]``, saving the items computed so far every ``every`` items;
        resumes after the last save. Each save stores every item so far (``O(n²)`` bytes
        over a run): for large ``n`` prefer :meth:`fold` with a compact accumulator."""
        def step(acc: list[Any], i: int) -> list[Any]:
            acc.append(fn(i))
            return acc

        return list(self.fold(n, step, [], every=every))
