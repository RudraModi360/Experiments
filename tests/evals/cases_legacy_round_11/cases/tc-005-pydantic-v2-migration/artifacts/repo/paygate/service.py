"""Serialization helpers still calling legacy Pydantic v1 methods."""
from __future__ import annotations

from typing import Any
from .schemas import CustomerSchema, InvoiceSchema, PaymentAttemptSchema, WebhookEventSchema


def serialize_customer(customer: CustomerSchema) -> dict[str, Any]:
    return customer.dict()


def serialize_invoice_json(invoice: InvoiceSchema) -> str:
    return invoice.json()


def parse_payment(raw: dict[str, Any]) -> PaymentAttemptSchema:
    return PaymentAttemptSchema.parse_obj(raw)


def load_webhook_from_orm(obj: Any) -> WebhookEventSchema:
    return WebhookEventSchema.from_orm(obj)
