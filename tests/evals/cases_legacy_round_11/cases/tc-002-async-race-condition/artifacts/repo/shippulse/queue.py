"""Asyncio fulfillment queue with shared inventory and deduplication state.

WARNING: Under concurrent workers, this module currently suffers from shared-state
race conditions across claiming, inventory reservation, label generation, and metrics.
"""
from __future__ import annotations

import asyncio
from collections import deque

from .metrics import QueueMetrics
from .models import FulfillmentOrder, OrderStatus


class FulfillmentQueue:
    def __init__(self, inventory: dict[str, int]) -> None:
        self._pending: deque[FulfillmentOrder] = deque()
        self._in_flight: dict[str, FulfillmentOrder] = {}
        self._completed: dict[str, FulfillmentOrder] = {}
        self._inventory: dict[str, int] = dict(inventory)
        self._label_seq: int = 0
        self.metrics = QueueMetrics()
        self.processed_log: list[str] = []

    async def enqueue(self, order: FulfillmentOrder) -> bool:
        """Add an order if its order_id has not been seen before."""
        if (
            order.order_id in self._in_flight
            or order.order_id in self._completed
            or any(o.order_id == order.order_id for o in self._pending)
        ):
            return False
        await asyncio.sleep(0)
        self._pending.append(order)
        return True

    async def claim_next(self) -> FulfillmentOrder | None:
        """Claim the next pending order for a worker."""
        if not self._pending:
            return None
        # BUG: yields between inspecting _pending[0] and popping / marking in_flight!
        candidate = self._pending[0]
        await asyncio.sleep(0)
        if candidate.order_id in self._in_flight:
            self.metrics.duplicate_claims += 1
        if self._pending:
            order = self._pending.popleft()
        else:
            return None
        order.status = OrderStatus.IN_FLIGHT
        self._in_flight[order.order_id] = order
        await self.metrics.record_claim()
        return order

    async def reserve_and_ship(self, order: FulfillmentOrder) -> FulfillmentOrder:
        """Reserve SKU inventory and issue a unique shipping label."""
        available = self._inventory.get(order.sku, 0)
        # BUG: check-then-act across await allows negative inventory overselling!
        await asyncio.sleep(0)
        if available < order.quantity:
            order.status = OrderStatus.OUT_OF_STOCK
            self._in_flight.pop(order.order_id, None)
            self._completed[order.order_id] = order
            await self.metrics.record_out_of_stock()
            return order

        self._inventory[order.sku] = available - order.quantity

        # BUG: non-atomic label sequence increment produces duplicate label IDs!
        next_seq = self._label_seq + 1
        await asyncio.sleep(0)
        self._label_seq = next_seq
        order.label_id = f"LBL-{next_seq:06d}"
        order.status = OrderStatus.SHIPPED

        self._in_flight.pop(order.order_id, None)
        self._completed[order.order_id] = order
        self.processed_log.append(order.order_id)
        await self.metrics.record_shipped()
        return order

    def remaining_inventory(self, sku: str) -> int:
        return self._inventory.get(sku, 0)

    def pending_count(self) -> int:
        return len(self._pending)

    def completed_orders(self) -> dict[str, FulfillmentOrder]:
        return dict(self._completed)
