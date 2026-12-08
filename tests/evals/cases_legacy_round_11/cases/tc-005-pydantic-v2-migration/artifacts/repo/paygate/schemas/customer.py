"""Customer & address schemas (legacy Pydantic v1 patterns)."""
from __future__ import annotations

from typing import Optional
from pydantic import BaseModel, validator


class AddressSchema(BaseModel):
    line1: str
    city: str
    state: str
    postal_code: str
    country: str = "IN"

    @validator("country")
    def uppercase_country(cls, v: str) -> str:
        v = v.strip().upper()
        if len(v) != 2:
            raise ValueError("country must be a 2-letter ISO code")
        return v

    class Config:
        anystr_strip_whitespace = True
        orm_mode = True


class CustomerSchema(BaseModel):
    customer_id: str
    email: str
    company_name: str
    gstin: Optional[str] = None
    billing_address: AddressSchema

    @validator("email")
    def normalize_email(cls, v: str) -> str:
        v = v.strip().lower()
        if "@" not in v or "." not in v.split("@")[-1]:
            raise ValueError("invalid email address")
        return v

    @validator("gstin")
    def validate_gstin(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        v = v.strip().upper()
        if len(v) != 15:
            raise ValueError("GSTIN must be 15 characters")
        return v

    class Config:
        orm_mode = True
        allow_mutation = False
