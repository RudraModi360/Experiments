"""Pydantic v2 compatibility and zero-deprecation test suite."""
from __future__ import annotations

import json
import warnings
from datetime import date, datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from paygate.schemas import (
    AddressSchema,
    CustomerSchema,
    InvoiceLineSchema,
    InvoiceSchema,
    PaymentAttemptSchema,
    RefundRequestSchema,
    WebhookEventSchema,
)
from paygate.service import (
    load_webhook_from_orm,
    parse_payment,
    serialize_customer,
    serialize_invoice_json,
)


def test_no_pydantic_deprecation_warnings_on_use() -> None:
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        addr = AddressSchema(
            line1="  12 Alkapuri  ",
            city="Vadodara",
            state="GJ",
            postal_code="390007",
            country="in",
        )
        cust = CustomerSchema(
            customer_id="cus_01",
            email="  Billing@Acme.IN ",
            company_name="Acme Corp",
            gstin="24aaaca1234a1z5",
            billing_address=addr,
        )
        assert cust.email == "billing@acme.in"
        assert cust.gstin == "24AAACA1234A1Z5"
        assert cust.billing_address.country == "IN"
        assert cust.billing_address.line1 == "12 Alkapuri"

        d = serialize_customer(cust)
        assert d["customer_id"] == "cus_01"

        inv = InvoiceSchema(
            invoice_id="inv_100",
            customer_id="cus_01",
            issue_date=date(2026, 11, 1),
            due_date=date(2026, 11, 15),
            lines=[
                InvoiceLineSchema(sku="S1", description="Pro Plan", quantity=2, unit_price=Decimal("499.50")),
                InvoiceLineSchema(sku="S2", description="Addon", quantity=1, unit_price=Decimal("100.00")),
            ],
        )
        assert inv.subtotal == Decimal("1099.00")
        inv_json = json.loads(serialize_invoice_json(inv))
        assert inv_json["invoice_id"] == "inv_100"

        pay = parse_payment({
            "payment_id": "pay_1",
            "invoice_id": "inv_100",
            "amount": "1099.00",
            "method": "upi",
            "upi_vpa": "acme@okicici",
        })
        assert pay.upi_vpa == "acme@okicici"

        orm_event = SimpleNamespace(
            event_id="evt_1",
            event_type="invoice.paid",
            created_at=datetime(2026, 11, 2, 10, 0, tzinfo=timezone.utc),
            payload={"invoice_id": "inv_100"},
        )
        evt = load_webhook_from_orm(orm_event)
        assert evt.event_id == "evt_1"

    pydantic_warnings = [w for w in caught if "pydantic" in str(w.category).lower() or "deprecated" in str(w.message).lower()]
    assert not pydantic_warnings, f"Unexpected deprecation warnings: {[str(w.message) for w in pydantic_warnings]}"


def test_customer_is_frozen() -> None:
    cust = CustomerSchema(
        customer_id="cus_02",
        email="ops@nova.io",
        company_name="Nova",
        billing_address=AddressSchema(line1="Main St", city="Pune", state="MH", postal_code="411001"),
    )
    with pytest.raises(ValidationError):
        cust.company_name = "Mutated"  # type: ignore[misc]


def test_invoice_date_and_empty_lines_validation() -> None:
    with pytest.raises(ValidationError):
        InvoiceSchema(
            invoice_id="inv_bad",
            customer_id="cus_01",
            issue_date=date(2026, 11, 20),
            due_date=date(2026, 11, 10),
            lines=[InvoiceLineSchema(sku="S1", description="X", quantity=1, unit_price=Decimal("10"))],
        )
    with pytest.raises(ValidationError):
        InvoiceSchema(
            invoice_id="inv_empty",
            customer_id="cus_01",
            issue_date=date(2026, 11, 1),
            due_date=date(2026, 11, 5),
            lines=[],
        )


def test_payment_validation_and_forbid_extra() -> None:
    with pytest.raises(ValidationError):
        parse_payment({"payment_id": "p1", "invoice_id": "i1", "amount": "50", "method": "card"})
    with pytest.raises(ValidationError):
        parse_payment({"payment_id": "p2", "invoice_id": "i1", "amount": "50", "method": "upi", "upi_vpa": "a@b", "extra_field": 1})


def test_refund_validation() -> None:
    r = RefundRequestSchema(refund_id="rf_1", payment_id="p1", amount=Decimal("25.00"), reason="Duplicate charge")
    assert r.reason == "Duplicate charge"
    with pytest.raises(ValidationError):
        RefundRequestSchema(refund_id="rf_2", payment_id="p1", amount=Decimal("25.00"), reason="no")
