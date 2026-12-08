"""Order creation and loyalty business logic."""
from __future__ import annotations

from decimal import Decimal

from .models import Customer, Order, OrderItem
from .notifications import format_order_confirmation

TIER_MULTIPLIERS = {"standard": 1, "silver": 2, "gold": 3}


def calculate_loyalty_points(subtotal: Decimal, tier: str = "standard") -> int:
    mult = TIER_MULTIPLIERS.get(tier.lower(), 1)
    return int(subtotal // Decimal("100")) * mult


class OrderService:
    def __init__(self) -> None:
        self._orders: dict[str, Order] = {}
        self.sent_messages: list[str] = []

    def place_order(self, order_id: str, customer: Customer, items: list[OrderItem]) -> Order:
        if not items:
            raise ValueError("Order must contain at least one item")
        order = Order(order_id=order_id, customer=customer, items=list(items), status="confirmed")
        self._orders[order_id] = order
        self.sent_messages.append(format_order_confirmation(order))
        return order

    def get_order(self, order_id: str) -> Order | None:
        return self._orders.get(order_id)


def create_order(order_id: str, customer: Customer, items: list[OrderItem]) -> Order:
    return OrderService().place_order(order_id, customer, items)
