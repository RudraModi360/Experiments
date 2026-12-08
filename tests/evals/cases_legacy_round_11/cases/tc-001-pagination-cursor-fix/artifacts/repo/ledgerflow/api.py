"""Public pagination endpoint for LedgerFlow invoices."""
from __future__ import annotations

from typing import Any

from .cursor import InvalidCursorError, decode_cursor, encode_cursor
from .store import InvoiceStore

MAX_LIMIT = 100
DEFAULT_LIMIT = 25


def list_invoices(
    store: InvoiceStore,
    *,
    limit: int = DEFAULT_LIMIT,
    cursor: str | None = None,
    customer_id: str | None = None,
    status: str | None = None,
) -> dict[str, Any]:
    """Return a paginated slice of invoices with keyset `next_cursor` and `has_more`.

    Contract:
    - `limit` must be between 1 and MAX_LIMIT (inclusive); raise ValueError otherwise.
    - Every item across consecutive pages must appear exactly once in canonical
      `(created_at, id)` order, with no duplicates and no skipped rows.
    - `has_more` is True iff at least one more matching record exists after this page.
    - `next_cursor` is None when `has_more` is False (including when total count is an
      exact multiple of `limit` or when the result set is empty).
    """
    if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1 or limit > MAX_LIMIT:
        raise ValueError(f"limit must be an integer between 1 and {MAX_LIMIT}, got {limit!r}")

    after = decode_cursor(cursor) if cursor is not None else None

    # BUG: fetches only `limit` rows and assumes `len(items) == limit` means `has_more=True`,
    # which causes an extra empty page / infinite loop when total % limit == 0!
    items = store.fetch_page(
        limit=limit,
        after=after,
        customer_id=customer_id,
        status=status,
    )

    has_more = len(items) == limit
    next_cursor = None
    if has_more and items:
        # BUG: off-by-one — encodes the second-to-last item when limit > 1, or last item
        # combined with `>=` in store.py causes boundary duplication.
        pivot = items[-1]
        next_cursor = encode_cursor(pivot["created_at"], pivot["id"])

    return {
        "data": items,
        "has_more": has_more,
        "next_cursor": next_cursor,
        "count": len(items),
    }
