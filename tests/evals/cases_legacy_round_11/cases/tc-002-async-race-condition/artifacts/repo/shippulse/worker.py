"""Worker pool runner for draining a FulfillmentQueue concurrently."""
from __future__ import annotations

import asyncio

from .queue import FulfillmentQueue


async def _worker_loop(queue: FulfillmentQueue) -> None:
    while True:
        order = await queue.claim_next()
        if order is None:
            return
        await queue.reserve_and_ship(order)


async def drain_queue(queue: FulfillmentQueue, num_workers: int = 20) -> None:
    workers = [asyncio.create_task(_worker_loop(queue)) for _ in range(num_workers)]
    await asyncio.gather(*workers)
