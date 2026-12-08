"""Invoice and line-item schemas (legacy Pydantic v1 patterns)."""
from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import List
from pydantic import BaseModel, root_validator, validator


class InvoiceLineSchema(BaseModel):
    sku: str
    description: str
    quantity: int
    unit_price: Decimal

    @validator("quantity")
    def positive_qty(cls, v: int) -> int:
        if v <= 0:
            raise ValueError("quantity must be positive")
        return v

    @validator("unit_price")
    def non_negative_price(cls, v: Decimal) -> Decimal:
        if v < 0:
            raise ValueError("unit_price cannot be negative")
        return v


class InvoiceSchema(BaseModel):
    invoice_id: str
    customer_id: str
    issue_date: date
    due_date: date
    currency: str = "INR"
    lines: List[InvoiceLineSchema]
    subtotal: Decimal = Decimal("0.00")

    @root_validator
    def check_dates_and_subtotal(cls, values: dict) -> dict:
        issue = values.get("issue_date")
        due = values.get("due_date")
        if issue and due and due < issue:
            raise ValueError("due_date cannot precede issue_date")
        lines = values.get("lines") or []
        if not lines:
            raise ValueError("invoice must contain at least one line item")
        computed = sum((ln.unit_price * ln.quantity for ln in lines), Decimal("0.00"))
        values["subtotal"] = computed
        return values

    class Config:
        orm_mode = True
