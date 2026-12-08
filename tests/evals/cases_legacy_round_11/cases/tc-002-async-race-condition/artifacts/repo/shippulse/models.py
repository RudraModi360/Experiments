"""Domain models for ShipPulse fulfillment orders."""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class OrderStatus(str, Enum):
    PENDING = "pending"
    IN_FLIGHT = "in_flight"
    SHIPPED = "shipped"
    OUT_OF_STOCK = "out_of_stock"
    FAILED = "failed"


@dataclass
class FulfillmentOrder:
    order_id: str
    sku: str
    quantity: int
    priority: int = 1
    status: OrderStatus = OrderStatus.PENDING
    label_id: str | None = None
