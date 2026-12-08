"""Existing unit tests for LedgerFlow invoice pagination."""
from pathlib import Path
import pytest

from ledgerflow.api import list_invoices
from ledgerflow.cursor import InvalidCursorError
from ledgerflow.store import InvoiceStore

SEED_PATH = Path(__file__).resolve().parents[1] / "data" / "seed_invoices.json"


@pytest.fixture
def store() -> InvoiceStore:
    return InvoiceStore.from_json_file(SEED_PATH)


def test_full_walk_no_duplicates_or_skips(store: InvoiceStore) -> None:
    seen_ids: list[str] = []
    cursor = None
    pages = 0
    while True:
        resp = list_invoices(store, limit=25, cursor=cursor)
        pages += 1
        assert pages <= 20, "Pagination did not terminate"
        seen_ids.extend(row["id"] for row in resp["data"])
        if not resp["has_more"]:
            assert resp["next_cursor"] is None
            break
        assert resp["next_cursor"] is not None
        cursor = resp["next_cursor"]

    assert len(seen_ids) == 120
    assert len(set(seen_ids)) == 120


def test_exact_multiple_of_limit_terminates_cleanly(store: InvoiceStore) -> None:
    # 120 is an exact multiple of 30 -> 4 pages, page 4 must have has_more=False
    cursor = None
    page_sizes = []
    for _ in range(10):
        resp = list_invoices(store, limit=30, cursor=cursor)
        page_sizes.append(len(resp["data"]))
        if not resp["has_more"]:
            assert resp["next_cursor"] is None
            break
        cursor = resp["next_cursor"]
    assert page_sizes == [30, 30, 30, 30]


def test_filtered_customer_walk(store: InvoiceStore) -> None:
    seen = []
    cursor = None
    while True:
        resp = list_invoices(store, limit=10, cursor=cursor, customer_id="cus_acme_01")
        seen.extend(r["id"] for r in resp["data"])
        if not resp["has_more"]:
            break
        cursor = resp["next_cursor"]
    assert len(seen) == 24
    assert len(set(seen)) == 24


def test_invalid_cursor_raises(store: InvoiceStore) -> None:
    with pytest.raises(InvalidCursorError):
        list_invoices(store, limit=10, cursor="not-valid-base64!!!")


def test_invalid_limit_raises(store: InvoiceStore) -> None:
    with pytest.raises(ValueError):
        list_invoices(store, limit=0)
    with pytest.raises(ValueError):
        list_invoices(store, limit=101)
