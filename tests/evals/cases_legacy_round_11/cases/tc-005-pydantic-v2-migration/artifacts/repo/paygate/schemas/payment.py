"""Payment attempt and refund schemas (legacy Pydantic v1 patterns)."""
from __future__ import annotations

from decimal import Decimal
from typing import Optional
from pydantic import BaseModel, root_validator, validator


class PaymentAttemptSchema(BaseModel):
    payment_id: str
    invoice_id: str
    amount: Decimal
    method: str
    card_last4: Optional[str] = None
    upi_vpa: Optional[str] = None

    @validator("amount")
    def positive_amount(cls, v: Decimal) -> Decimal:
        if v <= 0:
            raise ValueError("amount must be greater than zero")
        return v

    @root_validator
    def check_method_details(cls, values: dict) -> dict:
        method = values.get("method")
        if method == "card" and not values.get("card_last4"):
            raise ValueError("card_last4 is required for card payments")
        if method == "upi" and not values.get("upi_vpa"):
            raise ValueError("upi_vpa is required for UPI payments")
        if method not in {"card", "upi", "bank_transfer"}:
            raise ValueError(f"unsupported payment method: {method}")
        return values

    class Config:
        extra = "forbid"


class RefundRequestSchema(BaseModel):
    refund_id: str
    payment_id: str
    amount: Decimal
    reason: str

    @validator("reason")
    def non_empty_reason(cls, v: str) -> str:
        v = v.strip()
        if len(v) < 5:
            raise ValueError("refund reason must be at least 5 characters")
        return v
