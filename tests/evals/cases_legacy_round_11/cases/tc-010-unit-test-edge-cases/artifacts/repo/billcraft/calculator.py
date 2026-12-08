"""Tax, tiered bulk discount, coupon, and rounding calculator for BillCraft."""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP

TWO_DP = Decimal("0.01")
FREE_SHIPPING_THRESHOLD = Decimal("2500.00")
FLAT_SHIPPING_FEE = Decimal("150.00")


def _q(amount: Decimal) -> Decimal:
    return amount.quantize(TWO_DP, rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class LineItem:
    sku: str
    quantity: int
    unit_price: Decimal
    tax_rate: Decimal = Decimal("0.18")


def bulk_discount_rate(subtotal: Decimal) -> Decimal:
    if subtotal >= Decimal("50000"):
        return Decimal("0.12")
    if subtotal >= Decimal("20000"):
        return Decimal("0.07")
    if subtotal >= Decimal("5000"):
        return Decimal("0.03")
    return Decimal("0.00")


def calculate_invoice_total(
    items: list[LineItem],
    *,
    coupon_amount: Decimal = Decimal("0.00"),
) -> dict[str, Decimal]:
    if not items:
        raise ValueError("Invoice must contain at least one line item")
    if coupon_amount < Decimal("0"):
        raise ValueError("coupon_amount cannot be negative")

    line_totals: list[tuple[Decimal, Decimal]] = []
    raw_subtotal = Decimal("0.00")

    for item in items:
        if not isinstance(item.quantity, int) or isinstance(item.quantity, bool) or item.quantity <= 0:
            raise ValueError(f"Invalid quantity for {item.sku}: {item.quantity}")
        if item.unit_price < Decimal("0"):
            raise ValueError(f"Negative unit_price for {item.sku}: {item.unit_price}")
        if item.tax_rate < Decimal("0") or item.tax_rate > Decimal("0.28"):
            raise ValueError(f"Invalid tax_rate for {item.sku}: {item.tax_rate}")
        lt = item.unit_price * item.quantity
        line_totals.append((lt, item.tax_rate))
        raw_subtotal += lt

    subtotal = _q(raw_subtotal)
    rate = bulk_discount_rate(subtotal)
    bulk_discount = _q(subtotal * rate)
    after_bulk = subtotal - bulk_discount

    applied_coupon = min(_q(coupon_amount), after_bulk)
    discounted_subtotal = _q(after_bulk - applied_coupon)

    if raw_subtotal == Decimal("0") or discounted_subtotal == Decimal("0"):
        total_tax = Decimal("0.00")
    else:
        ratio = discounted_subtotal / raw_subtotal
        raw_tax = Decimal("0.00")
        for lt, tax_rate in line_totals:
            taxable = lt * ratio
            raw_tax += taxable * tax_rate
        total_tax = _q(raw_tax)

    if discounted_subtotal == Decimal("0") or discounted_subtotal >= FREE_SHIPPING_THRESHOLD:
        shipping = Decimal("0.00")
    else:
        shipping = FLAT_SHIPPING_FEE

    grand_total = _q(discounted_subtotal + total_tax + shipping)
    return {
        "subtotal": subtotal,
        "bulk_discount": bulk_discount,
        "coupon_discount": applied_coupon,
        "discounted_subtotal": discounted_subtotal,
        "tax": total_tax,
        "shipping": shipping,
        "grand_total": grand_total,
    }
