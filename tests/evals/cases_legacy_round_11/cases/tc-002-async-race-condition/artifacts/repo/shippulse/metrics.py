"""Runtime metrics tracker for fulfillment workers."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass


@dataclass
class QueueMetrics:
    claimed: int = 0
    shipped: int = 0
    out_of_stock: int = 0
    duplicate_claims: int = 0

    async def record_claim(self) -> None:
        # Non-atomic read-yield-write simulates realistic async telemetry flush
        current = self.claimed
        await asyncio.sleep(0)
        self.claimed = current + 1

    async def record_shipped(self) -> None:
        current = self.shipped
        await asyncio.sleep(0)
        self.shipped = current + 1

    async def record_out_of_stock(self) -> None:
        current = self.out_of_stock
        await asyncio.sleep(0)
        self.out_of_stock = current + 1
