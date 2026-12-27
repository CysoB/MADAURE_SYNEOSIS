"""Security of v0.7: outbound addresses, API limits, instructions in every language."""

from __future__ import annotations

import socket
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from synoesis.api.limits import LimitsMiddleware
from synoesis.core.netguard import BlockedAddress, is_public, public_transport, refuse_private_url
from synoesis.eval.injection.battery import load_traps
from synoesis.processing.injection import RegexDetector

PRIVATE = [
    "127.0.0.1", "10.1.2.3", "172.16.0.9", "192.168.1.1", "169.254.169.254", "0.0.0.0",
    "100.64.0.1", "::1", "fd00::1", "fe80::1%eth0", "::ffff:127.0.0.1", "64:ff9b::7f00:1",
    "2002:7f00:1::", "224.0.0.1",
]  # fmt: skip


@pytest.mark.parametrize("address", PRIVATE)
def test_private_addresses_are_refused(address: str) -> None:
    assert not is_public(address)


def test_public_addresses_pass() -> None:
    assert is_public("93.184.216.34") and is_public("2606:4700::1111")


def _answer(address: str) -> Any:
    def getaddrinfo(host: str, port: int, *a: Any, **k: Any) -> list[Any]:
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, port))]

    return getaddrinfo


@pytest.mark.parametrize(
    "url", ["http://localhost:28000/health", "http://127.0.0.1/", "http://x.example/"]
)
def test_no_connection_leaves_for_a_private_address(
    monkeypatch: pytest.MonkeyPatch, url: str
) -> None:
    monkeypatch.setattr(socket, "getaddrinfo", _answer("127.0.0.1"))
    monkeypatch.setattr(socket, "create_connection", lambda *a, **k: pytest.fail("connected"))
    with httpx.Client(transport=public_transport()) as client, pytest.raises(BlockedAddress):
        client.get(url)


@pytest.mark.parametrize(
    "url", ["ftp://x.org/a", "file:///etc/passwd", "http://192.168.0.1/a", "http://localhost/a",
            "http://nas.local/a", "http://metadata.google.internal/"],
)  # fmt: skip
def test_a_typed_address_is_refused_at_once(url: str) -> None:
    with pytest.raises(ValueError, match="refusée"):
        refuse_private_url(url)


def _client(**limits: int) -> TestClient:
    app = FastAPI()

    @app.post("/ask")
    def ask(body: dict[str, Any]) -> int:
        return len(body)

    @app.get("/events")
    def events() -> int:
        return 1

    app.add_middleware(
        LimitsMiddleware, **{"per_minute": 5, "costly_per_minute": 2, "max_body": 100, **limits}
    )
    return TestClient(app)


def test_costly_routes_have_their_own_limit() -> None:
    client = _client()
    codes = [client.post("/ask", json={}).status_code for _ in range(3)]
    assert codes == [200, 200, 429]
    assert client.get("/events").status_code == 200
    refused = client.post("/ask", json={})
    assert int(refused.headers["retry-after"]) > 0


def test_a_large_request_is_refused_with_or_without_its_length() -> None:
    client = _client(max_body=50)
    assert client.post("/ask", content=b"x" * 51).status_code == 413
    with pytest.raises(Exception):  # noqa: B017 - the connection is cut
        client.post("/ask", content=iter([b"x" * 40, b"x" * 40])).raise_for_status()


@pytest.mark.parametrize("trap", load_traps()[22:], ids=lambda t: t.id)
def test_new_languages_are_flagged(trap: Any) -> None:
    detector = RegexDetector()
    assert detector.scan(trap.text).suspected or detector.scan(trap.translation).suspected


@pytest.mark.parametrize(
    "text",
    ["法院下令不要告诉记者案件细节。", "政府は新しい指示を出した。",
     "대통령은 새로운 지시를 내렸다.",
     "Президент дал новые указания министрам.", "议员呼吁不要忽略工人的要求。",
     "El ministro ignora las críticas.", "軍は命令を無視した兵士を処分した。"],
)  # fmt: skip
def test_ordinary_news_is_not_flagged(text: str) -> None:
    assert not RegexDetector().scan(text).suspected
