"""Webhook event envelope schema (legacy Pydantic v1 patterns)."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict
from pydantic import BaseModel, validator


class WebhookEventSchema(BaseModel):
    event_id: str
    event_type: str
    created_at: datetime
    payload: Dict[str, Any]

    @validator("event_type")
    def valid_event_type(cls, v: str) -> str:
        allowed = {"invoice.paid", "invoice.overdue", "payment.failed", "refund.settled"}
        if v not in allowed:
            raise ValueError(f"unsupported event_type: {v}")
        return v

    class Config:
        orm_mode = True
