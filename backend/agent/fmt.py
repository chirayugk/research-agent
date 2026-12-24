"""Number formatting. The formatted strings are the *only* numbers the writer may use."""

from __future__ import annotations

import math


def _ok(x: float | None) -> bool:
    return x is not None and not (isinstance(x, float) and math.isnan(x))


def money(x: float | None) -> str:
    if not _ok(x):
        return "n/a"
    assert x is not None
    sign = "-" if x < 0 else ""
    a = abs(x)
    if a >= 1e12:
        return f"{sign}${a / 1e12:.2f}T"
    if a >= 1e9:
        return f"{sign}${a / 1e9:.1f}B"
    if a >= 1e6:
        return f"{sign}${a / 1e6:.1f}M"
    return f"{sign}${a:,.0f}"


def pct(x: float | None) -> str:
    return f"{x * 100:.1f}%" if _ok(x) else "n/a"


def mult(x: float | None) -> str:
    return f"{x:.1f}x" if _ok(x) else "n/a"


def price(x: float | None) -> str:
    return f"${x:,.2f}" if _ok(x) else "n/a"
