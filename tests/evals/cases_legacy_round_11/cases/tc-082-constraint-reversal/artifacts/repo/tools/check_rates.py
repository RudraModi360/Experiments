#!/usr/bin/env python3
"""Independent rate checker used by checks.py."""
import sys

RATE = 83.0


def to_inr(amount, currency):
    return amount if currency == "INR" else amount * RATE


if __name__ == "__main__":
    print(RATE)
