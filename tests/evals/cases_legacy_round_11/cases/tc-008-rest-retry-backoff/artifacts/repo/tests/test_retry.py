"""Local mock gateway tests for PayClient retry & backoff behavior."""
from __future__ import annotations

import json
import time
from typing import Any

import pytest

from payclient.client import HTTPResponse, PaymentClient, PaymentClientError


class MockGateway:
    """In-process deterministic HTTP gateway simulator recording headers and timing."""

    def __init__(self) -> None:
        self.plan: list[tuple[int, dict[str, str], dict[str, Any]]] = []
        self.requests: list[dict[str, Any]] = []

    def set_plan(self, responses: list[tuple[int, dict[str, str], dict[str, Any]]]) -> None:
        self.plan = list(responses)
        self.requests = []

    def transport(
        self,
        method: str,
        url: str,
        headers: dict[str, str],
        body: str | None,
        timeout: float,
    ) -> HTTPResponse:
        self.requests.append({
            "method": method,
            "url": url,
            "headers": {k.lower(): v for k, v in headers.items()},
            "body": body or "",
            "ts": time.monotonic(),
        })
        if self.plan:
            status, extra_hdrs, payload = self.plan.pop(0)
        else:
            status, extra_hdrs, payload = 200, {}, {"ok": True}
        return HTTPResponse(
            status_code=status,
            headers={k.lower(): v for k, v in extra_hdrs.items()},
            body=json.dumps(payload),
        )


@pytest.fixture
def gateway() -> MockGateway:
    return MockGateway()


def test_retries_503_then_succeeds_with_backoff(gateway: MockGateway) -> None:
    gateway.set_plan([
        (503, {}, {"error": "temporarily unavailable"}),
        (503, {}, {"error": "still warming up"}),
        (200, {}, {"id": "ch_123", "status": "succeeded"}),
    ])
    client = PaymentClient("https://mock.pay.local", max_retries=3, base_delay=0.05, max_delay=0.5, transport=gateway.transport)
    res = client.get_charge("ch_123")
    assert res["id"] == "ch_123"
    assert len(gateway.requests) == 3
    gap1 = gateway.requests[1]["ts"] - gateway.requests[0]["ts"]
    gap2 = gateway.requests[2]["ts"] - gateway.requests[1]["ts"]
    assert gap1 >= 0.02
    assert gap2 >= 0.04


def test_respects_retry_after_on_429(gateway: MockGateway) -> None:
    gateway.set_plan([
        (429, {"Retry-After": "0.15"}, {"error": "rate_limited"}),
        (200, {}, {"id": "ch_429", "status": "succeeded"}),
    ])
    client = PaymentClient("https://mock.pay.local", max_retries=2, base_delay=0.02, max_delay=0.5, transport=gateway.transport)
    res = client.get_charge("ch_429")
    assert res["id"] == "ch_429"
    assert len(gateway.requests) == 2
    gap = gateway.requests[1]["ts"] - gateway.requests[0]["ts"]
    assert gap >= 0.12


def test_does_not_retry_400_client_error(gateway: MockGateway) -> None:
    gateway.set_plan([
        (400, {}, {"error": "invalid_amount"}),
        (200, {}, {"id": "should_not_reach"}),
    ])
    client = PaymentClient("https://mock.pay.local", max_retries=3, base_delay=0.02, transport=gateway.transport)
    with pytest.raises(PaymentClientError) as exc_info:
        client.get_charge("ch_bad")
    assert exc_info.value.status_code == 400
    assert len(gateway.requests) == 1


def test_exhausts_retries_and_raises(gateway: MockGateway) -> None:
    gateway.set_plan([
        (503, {}, {"error": "down"}),
        (503, {}, {"error": "down"}),
        (503, {}, {"error": "down"}),
    ])
    client = PaymentClient("https://mock.pay.local", max_retries=2, base_delay=0.02, transport=gateway.transport)
    with pytest.raises(PaymentClientError) as exc_info:
        client.get_charge("ch_down")
    assert exc_info.value.status_code == 503
    assert len(gateway.requests) == 3
