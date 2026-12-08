"""In-memory invoice store loaded from JSON seed data."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .cursor import PageCursor


class InvoiceStore:
    def __init__(self, records: list[dict[str, Any]]) -> None:
        # Canonical ascending order: (created_at, id)
        self._records = sorted(
            [dict(r) for r in records],
            key=lambda r: (r["created_at"], r["id"]),
        )

    @classmethod
    def from_json_file(cls, path: str | Path) -> "InvoiceStore":
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls(data)

    def count(self, customer_id: str | None = None, status: str | None = None) -> int:
        return len(self._filtered(customer_id=customer_id, status=status))

    def _filtered(
        self,
        customer_id: str | None = None,
        status: str | None = None,
    ) -> list[dict[str, Any]]:
        rows = self._records
        if customer_id is not None:
            rows = [r for r in rows if r["customer_id"] == customer_id]
        if status is not None:
            rows = [r for r in rows if r["status"] == status]
        return rows

    def fetch_page(
        self,
        *,
        limit: int,
        after: PageCursor | None = None,
        customer_id: str | None = None,
        status: str | None = None,
    ) -> list[dict[str, Any]]:
        """Fetch records strictly after `after` cursor, up to `limit` rows.

        BUGS planted:
        1. Uses `>=` instead of `>` on keyset comparison, duplicating the boundary record!
        2. Slices `[:limit]` instead of allowing caller to detect `has_more` cleanly.
        """
        rows = self._filtered(customer_id=customer_id, status=status)
        if after is not None:
            anchor = (after.created_at, after.invoice_id)
            rows = [r for r in rows if (r["created_at"], r["id"]) >= anchor]
        return rows[:limit]
