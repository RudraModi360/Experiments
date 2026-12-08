"""CLI demo entrypoint for ShopCore."""
from __future__ import annotations

from decimal import Decimal

from shopcore import Customer, OrderItem, OrderService


def run_demo() -> str:
    svc = OrderService()
    cust = Customer(customer_id="C-101", name="Riya Patel", email="riya@example.in", tier="gold")
    svc.place_order(
        "ORD-5001",
        cust,
        [
            OrderItem(sku="KB-01", title="Mechanical Keyboard", quantity=1, unit_price=Decimal("4500.00")),
            OrderItem(sku="MS-02", title="Wireless Mouse", quantity=2, unit_price=Decimal("1250.00")),
        ],
    )
    return svc.sent_messages[-1]


if __name__ == "__main__":
    print(run_demo())
