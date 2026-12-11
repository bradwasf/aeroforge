"""Test helper: a TestClient that talks to the app like a legitimate local client.

Since the D1–D3 fixes the API serves only its loopback ``Host`` (here the default port 47610)
and requires the per-start token (``Authorization: Bearer …``) on every non-public endpoint.
``api_client`` sets both; attack tests build requests without them explicitly.
"""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

BASE_URL = "http://127.0.0.1:47610"


def auth_headers(app: Any) -> dict[str, str]:
    return {"Authorization": f"Bearer {app.state.api_token}"}


class LocalClient(TestClient):
    """``TestClient`` whose WebSocket URLs use ``base_url`` (Starlette hard-codes
    ``ws://testserver``, which the Host allow-list rightly refuses)."""

    def websocket_connect(self, url: str, *a: Any, **kw: Any) -> Any:
        if "://" not in url:
            url = "ws" + str(self.base_url).removeprefix("http").rstrip("/") + url
        return super().websocket_connect(url, *a, **kw)


def api_client(app: Any, **kw: Any) -> TestClient:
    kw.setdefault("base_url", BASE_URL)
    headers = {**auth_headers(app), **kw.pop("headers", {})}
    return LocalClient(app, headers=headers, **kw)
