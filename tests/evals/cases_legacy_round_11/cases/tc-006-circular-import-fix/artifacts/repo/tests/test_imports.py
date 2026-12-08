"""Import and public API stability tests for shopcore."""
from __future__ import annotations

import subprocess
import sys
from decimal import Decimal


def test_public_exports_intact() -> None:
    import shopcore

    for name in ("Customer", "Order", "OrderItem", "OrderService", "create_order"):
        assert hasattr(shopcore, name), f"Missing public export: {name}"


def test_independent_module_imports() -> None:
    for mod in ("shopcore.models", "shopcore.services", "shopcore.notifications", "shopcore.main"):
        res = subprocess.run(
            [sys.executable, "-c", f"import {mod}; print('OK')"],
            capture_output=True,
            text=True,
        )
        assert res.returncode == 0, f"Importing {mod} failed: {res.stderr}"


def test_main_and_loyalty_points() -> None:
    from shopcore import Customer, OrderItem, OrderService
    from shopcore.main import run_demo

    msg = run_demo()
    assert "ORD-5001" in msg
    assert "7000.00" in msg
    assert "+210 pts" in msg

    svc = OrderService()
    c = Customer("C-2", "Dev", "dev@example.com", tier="silver")
    o = svc.place_order("ORD-2", c, [OrderItem("X", "Item", 1, Decimal("550.00"))])
    assert o.estimated_points() == 10
