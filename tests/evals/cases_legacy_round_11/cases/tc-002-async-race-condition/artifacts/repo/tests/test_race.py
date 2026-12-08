"""Concurrency stress tests reproducing ShipPulse race conditions."""
from __future__ import annotations

import asyncio
import pytest

from shippulse.models import FulfillmentOrder, OrderStatus
from shippulse.queue import FulfillmentQueue
from shippulse.worker import drain_queue


async def _run_single_stress_round(num_orders: int = 200, num_workers: int = 32) -> None:
    # SKU-A has enough for 60 orders of qty 2 (= 120 units); 100 orders request it
    # SKU-B has enough for 100 orders of qty 1 (= 100 units); 100 orders request it
    queue = FulfillmentQueue(inventory={"SKU-A": 120, "SKU-B": 100})

    # Concurrent enqueueing including intentional duplicate submissions
    orders = []
    for i in range(num_orders):
        sku = "SKU-A" if i % 2 == 0 else "SKU-B"
        qty = 2 if sku == "SKU-A" else 1
        orders.append(FulfillmentOrder(order_id=f"ORD-{i:04d}", sku=sku, quantity=qty))
    # Add 20 duplicate order_ids submitted concurrently
    duplicates = [
        FulfillmentOrder(order_id=f"ORD-{i:04d}", sku="SKU-A", quantity=2)
        for i in range(0, 40, 2)
    ]

    results = await asyncio.gather(*(queue.enqueue(o) for o in (orders + duplicates)))
    assert sum(1 for r in results if r) == num_orders

    await drain_queue(queue, num_workers=num_workers)

    completed = queue.completed_orders()
    assert queue.pending_count() == 0
    assert len(completed) == num_orders
    assert queue.metrics.duplicate_claims == 0
    assert queue.metrics.claimed == num_orders

    shipped = [o for o in completed.values() if o.status == OrderStatus.SHIPPED]
    oos = [o for o in completed.values() if o.status == OrderStatus.OUT_OF_STOCK]

    # Exact inventory accounting: never negative, exact expected counts
    assert queue.remaining_inventory("SKU-A") == 0
    assert queue.remaining_inventory("SKU-B") == 0
    assert len(shipped) == 160  # 60 SKU-A + 100 SKU-B
    assert len(oos) == 40       # 40 SKU-A out of stock
    assert queue.metrics.shipped == 160
    assert queue.metrics.out_of_stock == 40

    # Every shipped order must have a unique label ID
    labels = [o.label_id for o in shipped]
    assert all(lbl is not None for lbl in labels)
    assert len(set(labels)) == len(labels)
    assert len(queue.processed_log) == len(set(queue.processed_log)) == 160


def test_concurrent_fulfillment_no_races() -> None:
    for _ in range(5):
        asyncio.run(_run_single_stress_round())
