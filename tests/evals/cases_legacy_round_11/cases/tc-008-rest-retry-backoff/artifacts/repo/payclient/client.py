"""REST client stub for PayClient payment gateway.

TODO (Turn 1):
- Implement exponential backoff with jitter on transient HTTP statuses (429, 502, 503, 504)
- Respect HTTP Retry-After header when present on 429/503 responses
- Cap sleep delay at `max_delay`
- Do NOT retry non-retryable 4xx client errors (400, 401, 403, 404, 422)
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable


@dataclass
class HTTPResponse:
    status_code: int
    headers: dict[str, str]
    body: str

    def json(self) -> dict[str, Any]:
        return json.loads(self.body) if self.body else {}


class PaymentClientError(RuntimeError):
    def __init__(self, message: str, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


TransportFn = Callable[[str, str, dict[str, str], str | None, float], HTTPResponse]


def default_transport(
    method: str,
    url: str,
    headers: dict[str, str],
    body: str | None,
    timeout: float,
) -> HTTPResponse:
    data = body.encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, headers=headers, method=method.upper())
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return HTTPResponse(
                status_code=resp.status,
                headers={k.lower(): v for k, v in resp.headers.items()},
                body=resp.read().decode("utf-8"),
            )
    except urllib.error.HTTPError as exc:
        return HTTPResponse(
            status_code=exc.code,
            headers={k.lower(): v for k, v in (exc.headers.items() if exc.headers else [])},
            body=exc.read().decode("utf-8", errors="replace"),
        )


class PaymentClient:
    def __init__(
        self,
        base_url: str,
        *,
        max_retries: int = 3,
        base_delay: float = 0.05,
        max_delay: float = 1.0,
        timeout: float = 5.0,
        transport: TransportFn | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.max_retries = max_retries
        self.base_delay = base_delay
        self.max_delay = max_delay
        self.timeout = timeout
        self.transport = transport or default_transport

    def request(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        url = f"{self.base_url}/{path.lstrip('/')}"
        req_headers = {"Accept": "application/json"}
        if headers:
            req_headers.update(headers)
        body_str = None
        if json_body is not None:
            body_str = json.dumps(json_body)
            req_headers["Content-Type"] = "application/json"

        resp = self.transport(method.upper(), url, req_headers, body_str, self.timeout)
        if 200 <= resp.status_code < 300:
            return resp.json()
        raise PaymentClientError(f"HTTP {resp.status_code}: {resp.body}", status_code=resp.status_code)

    def get_charge(self, charge_id: str) -> dict[str, Any]:
        return self.request("GET", f"/charges/{charge_id}")

    def create_charge(
        self,
        amount_minor: int,
        currency: str,
        customer_id: str,
        *,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        hdrs = {}
        if idempotency_key:
            hdrs["Idempotency-Key"] = idempotency_key
        return self.request(
            "POST",
            "/charges",
            json_body={
                "amount_minor": amount_minor,
                "currency": currency,
                "customer_id": customer_id,
            },
            headers=hdrs,
        )
