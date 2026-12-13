"""The component confirmation prompt: one at a time, and an unanswered prompt is declined.

No network and no real terminal: a stand-in prompt for the broker and the API, and a
pseudo-terminal for :func:`tty_prompt`."""

from __future__ import annotations

import os
import select
import sys
import threading

import pytest
from api_client import api_client

from aeroforge.components.service_api import ConfirmationBroker, ConfirmationBusy, tty_prompt
from aeroforge.server.app import create_app
from aeroforge.service import AeroForgeService


def _summary(action: str = "remove") -> dict:
    return {"action": action, "arguments": {"id": "xfoil"}, "digest": "d" * 64}


def test_only_one_prompt_is_open_and_a_second_request_is_refused_not_queued():
    opened, release, calls = threading.Event(), threading.Event(), []

    def prompt(summary):
        calls.append(summary)
        opened.set()
        release.wait(10)
        return True

    broker = ConfirmationBroker(prompt)
    tokens: list[str] = []
    first = threading.Thread(target=lambda: tokens.append(broker.request(_summary(), {})))
    first.start()
    assert opened.wait(10)
    with pytest.raises(ConfirmationBusy):
        broker.request(_summary("install"), {"xfoil": "a" * 64})
    release.set()
    first.join(10)
    assert len(calls) == 1 and len(tokens) == 1
    # the prompt is free again afterwards, and the grant is for the first request only
    assert broker.consume(tokens[0], "d" * 64) == {}
    assert broker.request(_summary(), {}) and len(calls) == 2


def test_a_prompt_that_fails_still_frees_the_prompt():
    def prompt(summary):
        raise OSError("terminal went away")

    broker = ConfirmationBroker(prompt)
    for _ in range(2):  # not stuck "busy" after the failure
        with pytest.raises(OSError):
            broker.request(_summary(), {})


@pytest.fixture
def svc(tmp_path):
    return AeroForgeService(tmp_path / "home", state_dir=tmp_path / "state",
                            components_dir=tmp_path / "components")


def test_concurrent_confirm_requests_open_one_prompt_and_the_other_gets_409(svc):
    opened, release, calls = threading.Event(), threading.Event(), []

    def prompt(summary):
        calls.append(summary)
        opened.set()
        release.wait(10)
        return True

    me = svc.local_session()
    app = create_app(svc, session=me, component_confirmations=ConfirmationBroker(prompt))
    c1, c2 = api_client(app), api_client(app)
    answers: list = []
    body = {"action": "remove", "arguments": {"id": "xfoil"}}
    t = threading.Thread(target=lambda: answers.append(c1.post("/api/components/confirm",
                                                                json=body)))
    t.start()
    assert opened.wait(10)
    r = c2.post("/api/components/confirm",
                json={"action": "install", "arguments": {"id": "xfoil", "accept_licence": True}})
    assert r.status_code == 409, r.text
    assert "another confirmation prompt is open" in r.json()["error"]["message"]
    release.set()
    t.join(10)
    assert answers[0].status_code == 200 and answers[0].json()["confirmation"]
    assert len(calls) == 1 and calls[0]["action"] == "remove"


def test_a_declined_prompt_gives_no_grant_over_the_api(svc):
    me = svc.local_session()
    c = api_client(create_app(svc, session=me,
                              component_confirmations=ConfirmationBroker(lambda s: False)))
    r = c.post("/api/components/confirm", json={"action": "remove", "arguments": {"id": "xfoil"}})
    assert r.status_code == 403 and "declined" in r.json()["error"]["message"]


@pytest.mark.skipif(sys.platform == "win32", reason="pseudo-terminals are POSIX only")
class TestTtyPrompt:
    @pytest.fixture
    def pty(self):
        master, slave = os.openpty()
        yield master, os.ttyname(slave)
        os.close(master)
        os.close(slave)

    @staticmethod
    def _output(master: int) -> str:
        out = b""
        while select.select([master], [], [], 0.2)[0]:
            try:
                chunk = os.read(master, 65536)
            except OSError:
                break
            if not chunk:
                break
            out += chunk
        return out.decode("utf-8", "replace")

    def test_the_typed_action_word_confirms(self, pty):
        master, device = pty
        os.write(master, b"remove\n")
        assert tty_prompt(_summary(), timeout_s=5, device=device) is True

    def test_anything_else_declines(self, pty):
        master, device = pty
        os.write(master, b"yes\n")
        assert tty_prompt(_summary(), timeout_s=5, device=device) is False

    def test_no_answer_within_the_deadline_is_declined(self, pty):
        master, device = pty
        assert tty_prompt(_summary(), timeout_s=0.3, device=device) is False
        assert "no answer in time; request declined" in self._output(master)

    def test_a_timed_out_prompt_grants_nothing(self, pty):
        master, device = pty
        broker = ConfirmationBroker(lambda s: tty_prompt(s, timeout_s=0.3, device=device))
        with pytest.raises(PermissionError, match="declined"):
            broker.request(_summary(), {})
        assert not broker._grants
        # and the next request may prompt again
        os.write(master, b"remove\n")
        assert broker.request(_summary(), {})
