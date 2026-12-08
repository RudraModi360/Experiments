"""Notification formatting for ShopCore orders."""
from __future__ import annotations

from .models import Order


def format_order_confirmation(order: Order) -> str:
    return (
        f"[ShopCore] Hi {order.customer.name}, order {order.order_id} "
        f"for INR {order.subtotal:.2f} is {order.status} "
        f"(+{order.estimated_points()} pts)."
    )
