"""Opaque base64 cursor encoding/decoding for keyset pagination."""
from __future__ import annotations

import base64
import json
from dataclasses import dataclass


@dataclass(frozen=True)
class PageCursor:
    created_at: str
    invoice_id: str


class InvalidCursorError(ValueError):
    """Raised when a client supplies a malformed cursor token."""


def encode_cursor(created_at: str, invoice_id: str) -> str:
    payload = json.dumps({"t": created_at, "id": invoice_id}, separators=(",", ":"))
    return base64.urlsafe_b64encode(payload.encode("utf-8")).decode("ascii")


def decode_cursor(token: str) -> PageCursor:
    if not token or not isinstance(token, str):
        raise InvalidCursorError("Cursor token must be a non-empty string")
    try:
        raw = base64.urlsafe_b64decode(token.encode("ascii"))
        data = json.loads(raw.decode("utf-8"))
        created_at = data["t"]
        invoice_id = data["id"]
    except Exception as exc:
        raise InvalidCursorError(f"Malformed cursor: {token!r}") from exc
    if not isinstance(created_at, str) or not isinstance(invoice_id, str):
        raise InvalidCursorError("Cursor fields must be strings")
    return PageCursor(created_at=created_at, invoice_id=invoice_id)
