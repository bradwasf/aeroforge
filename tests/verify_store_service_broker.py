"""Confirmation broker of the human-tier component routes
(``aeroforge.components.service_api.ConfirmationBroker``): one-time, request-bound,
expiring confirmations. Checked against its documented contract (class docstring,
docs/modules/components.md), with an injected clock.

C1 one use; C2 expiry is exclusive; C3 a token for another request is refused and burned;
C4 a declined prompt grants nothing; C5 a second prompt is refused at once while one is open;
C6 non-string tokens are a PermissionError; C7 concurrent consumers: exactly one wins;
C8 tokens are distinct 256-bit URL-safe strings.
"""

from __future__ import annotations

import re
import sys
import threading
import time

import pytest

from aeroforge.components.service_api import ConfirmationBroker, ConfirmationBusy

TERMS = {"comp-a": "ab" * 32}


class Clock:
    def __init__(self, t: float = 1000.0) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t


def _summary(digest: str) -> dict:
    return {"action": "install", "arguments": {"id": "comp-a"}, "digest": digest}


def test_c1_one_use():
    b = ConfirmationBroker(lambda s: True)
    tok = b.request(_summary("d1"), TERMS)
    assert b.consume(tok, "d1") == TERMS
    with pytest.raises(PermissionError):
        b.consume(tok, "d1")


def test_c2_expiry_is_exclusive():
    clock = Clock()
    b = ConfirmationBroker(lambda s: True, ttl_s=300.0, clock=clock)
    t1 = b.request(_summary("d"), TERMS)
    clock.t += 300.0 - 1e-6
    assert b.consume(t1, "d") == TERMS
    t2 = b.request(_summary("d"), TERMS)
    clock.t += 300.0
    with pytest.raises(PermissionError):
        b.consume(t2, "d")


def test_c3_token_for_another_request_is_refused_and_burned():
    b = ConfirmationBroker(lambda s: True)
    tok = b.request(_summary("A"), TERMS)
    with pytest.raises(PermissionError):
        b.consume(tok, "B")
    with pytest.raises(PermissionError):
        b.consume(tok, "A")


def test_c4_declined_prompt_grants_nothing():
    b = ConfirmationBroker(lambda s: False)
    with pytest.raises(PermissionError):
        b.request(_summary("d"), TERMS)
    assert b._grants == {}


def test_c5_second_prompt_refused_while_one_is_open():
    opened, release = threading.Event(), threading.Event()

    def prompt(s):
        opened.set()
        release.wait(30)
        return True

    b = ConfirmationBroker(prompt)
    out = {}
    t = threading.Thread(target=lambda: out.setdefault("tok", b.request(_summary("d1"), TERMS)))
    t.start()
    assert opened.wait(10)
    t0 = time.monotonic()
    with pytest.raises(ConfirmationBusy):
        b.request(_summary("d2"), TERMS)
    assert time.monotonic() - t0 < 1.0
    release.set()
    t.join(10)
    assert b.consume(out["tok"], "d1") == TERMS


@pytest.mark.parametrize("token", [None, b"x", 1, [], "", {"t": 1}])
def test_c6_non_string_tokens_are_permission_errors(token):
    b = ConfirmationBroker(lambda s: True)
    b.request(_summary("d"), TERMS)
    with pytest.raises(PermissionError):
        b.consume(token, "d")


def test_c7_concurrent_consumers_exactly_one_wins():
    b = ConfirmationBroker(lambda s: True)
    tok = b.request(_summary("d"), TERMS)
    n = 16
    barrier = threading.Barrier(n)
    wins, losses = [], []

    def go():
        barrier.wait()
        try:
            b.consume(tok, "d")
            wins.append(1)
        except PermissionError:
            losses.append(1)

    ts = [threading.Thread(target=go) for _ in range(n)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(10)
    assert (len(wins), len(losses)) == (1, n - 1)


def test_c7b_concurrent_consumers_exactly_one_wins_repeated_with_fine_switching():
    """C7 repeated 200 times with the interpreter switching threads every microsecond, so a
    check-then-remove window in ``consume_grant`` would be hit."""
    b = ConfirmationBroker(lambda s: True)
    n, reps = 16, 200
    bad = []
    old = sys.getswitchinterval()
    sys.setswitchinterval(1e-6)
    try:
        for rep in range(reps):
            tok = b.request(_summary("d"), TERMS)
            barrier = threading.Barrier(n)
            wins: list[int] = []

            def go(tok: str = tok, barrier: threading.Barrier = barrier,
                   wins: list[int] = wins) -> None:
                barrier.wait()
                try:
                    b.consume(tok, "d")
                    wins.append(1)
                except PermissionError:
                    pass

            ts = [threading.Thread(target=go) for _ in range(n)]
            for t in ts:
                t.start()
            for t in ts:
                t.join(10)
            if len(wins) != 1:
                bad.append((rep, len(wins)))
    finally:
        sys.setswitchinterval(old)
    print(f"C7b: {reps} repetitions x {n} threads, repetitions without exactly one winner: "
          f"{len(bad)}")
    assert bad == []


def test_c8_tokens_are_distinct_256_bit_urlsafe():
    b = ConfirmationBroker(lambda s: True)
    toks = [b.request(_summary(f"d{i}"), TERMS) for i in range(1000)]
    assert len(set(toks)) == 1000
    assert all(re.fullmatch(r"[A-Za-z0-9_-]{43,}", t) for t in toks)
