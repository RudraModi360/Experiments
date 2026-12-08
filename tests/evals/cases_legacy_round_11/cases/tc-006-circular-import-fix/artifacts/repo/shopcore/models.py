"""Domain models for ShopCore."""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal

from .services import calculate_loyalty_points


@dataclass
class Customer:
    customer_id: str
    name: str
    email: str
    tier: str = "standard"


@dataclass
class OrderItem:
    sku: str
    title: str
    quantity: int
    unit_price: Decimal

    @property
    def line_total(self) -> Decimal:
        return self.unit_price * self.quantity


@dataclass
class Order:
    order_id: str
    customer: Customer
    items: list[OrderItem] = field(default_factory=list)
    status: str = "created"

    @property
    def subtotal(self) -> Decimal:
        return sum((item.line_total for item in self.items), Decimal("0.00"))

    def estimated_points(self) -> int:
        return calculate_loyalty_points(self.subtotal, self.customer.tier)
