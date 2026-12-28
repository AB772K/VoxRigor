from __future__ import annotations

import io
import urllib.error
from types import SimpleNamespace
from typing import Any

import pytest

from voxrigor.protocol.client import ScopedHttpClient
from voxrigor.protocol.errors import ProtocolError
from voxrigor.protocol.scope import ProtocolScope


class StubResponse:
    def __init__(self, body: bytes, status: int = 200, *, read_error: Exception | None = None):
        self.body = body
        self.status = status
        self.read_error = read_error
        self.closed = False

    def read(self, _size: int = -1) -> bytes:
        if self.read_error is not None:
            raise self.read_error
        return self.body

    def close(self) -> None:
        self.closed = True


class StubOpener:
    def __init__(self, result: Any = None, error: Exception | None = None):
        self.result = result
        self.error = error
        self.calls = 0

    def open(self, _request: Any, *, timeout: float) -> Any:
        assert timeout > 0
        self.calls += 1
        if self.error is not None:
            raise self.error
        return self.result


def make_client(budget: int = 8) -> ScopedHttpClient:
    scope = ProtocolScope(
        target_url="http://127.0.0.1:8765",
        target_label="unit-test",
        authorized=True,
        request_budget=budget,
        timeout_seconds=1.0,
        max_test_wait_seconds=1.0,
    )
    return ScopedHttpClient(scope)


@pytest.mark.parametrize(
    ("method", "route", "message"),
    [
        ("DELETE", "/health", "Only GET and POST"),
        ("GET", "/not-allowlisted", "allowlist"),
    ],
)
def test_client_rejects_method_and_route_before_network(
    method: str, route: str, message: str
) -> None:
    client = make_client()
    opener = StubOpener(StubResponse(b"{}"))
    client._opener = opener  # type: ignore[attr-defined]

    with pytest.raises(ProtocolError, match=message):
        client.request(method, route)

    assert opener.calls == 0
    assert client.requests_made == 0


@pytest.mark.parametrize(
    "payload",
    [
        {"not_json": object()},
        {"not_finite": float("nan")},
    ],
)
def test_client_rejects_non_json_request_payload(payload: dict[str, object]) -> None:
    client = make_client()
    with pytest.raises(ProtocolError, match="not valid JSON"):
        client.request("POST", "/v1/challenges", payload=payload)
    assert client.requests_made == 1


def test_client_rejects_request_body_over_limit() -> None:
    client = make_client()
    with pytest.raises(ProtocolError, match="16 KiB"):
        client.request("POST", "/v1/challenges", payload={"data": "x" * 20_000})


@pytest.mark.parametrize(
    "token",
    [
        "",
        "x" * 513,
        "token\rvalue",
        "token\nvalue",
    ],
)
def test_client_rejects_invalid_bearer_tokens(token: str) -> None:
    client = make_client()
    with pytest.raises(ProtocolError, match="Invalid in-memory bearer token"):
        client.request("GET", "/v1/me", bearer_token=token)


@pytest.mark.parametrize(
    "error",
    [
        urllib.error.URLError("offline"),
        TimeoutError("timeout"),
        OSError("socket failure"),
    ],
)
def test_client_wraps_network_failures_without_exposing_details(error: Exception) -> None:
    client = make_client()
    client._opener = StubOpener(error=error)  # type: ignore[attr-defined]

    with pytest.raises(ProtocolError, match="bounded HTTP response") as captured:
        client.request("GET", "/health")

    assert "offline" not in str(captured.value)
    assert "timeout" not in str(captured.value)
    assert "socket failure" not in str(captured.value)


def test_client_returns_http_error_body_as_a_bounded_result() -> None:
    client = make_client()
    error = urllib.error.HTTPError(
        "http://127.0.0.1:8765/health",
        401,
        "Unauthorized",
        {},
        io.BytesIO(b'{"error":"unauthorized"}'),
    )
    client._opener = StubOpener(error=error)  # type: ignore[attr-defined]

    result = client.request("GET", "/health")

    assert result.status_code == 401
    assert result.payload == {"error": "unauthorized"}


def test_client_closes_response_when_read_fails() -> None:
    client = make_client()
    response = StubResponse(b"", read_error=OSError("read failed"))
    client._opener = StubOpener(response)  # type: ignore[attr-defined]

    with pytest.raises(ProtocolError, match="Could not read"):
        client.request("GET", "/health")

    assert response.closed


@pytest.mark.parametrize(
    ("body", "message"),
    [
        (b"x" * (32 * 1024 + 1), "exceeded the 32 KiB"),
        (b"\xff", "non-JSON response"),
        (b"{invalid", "non-JSON response"),
        (b"[]", "must be a JSON object"),
    ],
)
def test_client_rejects_unbounded_or_malformed_responses(body: bytes, message: str) -> None:
    client = make_client()
    response = StubResponse(body)
    client._opener = StubOpener(response)  # type: ignore[attr-defined]

    with pytest.raises(ProtocolError, match=message):
        client.request("GET", "/health")

    assert response.closed


def test_client_accepts_empty_http_response_as_empty_object() -> None:
    client = make_client()
    response = StubResponse(b"", status=204)
    client._opener = StubOpener(response)  # type: ignore[attr-defined]

    result = client.request("GET", "/health")

    assert result.status_code == 204
    assert result.payload == {}
    assert result.response_bytes == 0
    assert response.closed
