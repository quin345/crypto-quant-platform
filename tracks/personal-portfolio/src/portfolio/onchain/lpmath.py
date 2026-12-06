"""Uniswap-V3-style liquidity math in real numbers (SPEC-002 section 5.13.3).

All Decimal, local context precision 80. On-chain integer rounding differs by <= 1 raw unit,
irrelevant for display.
"""
from __future__ import annotations

from decimal import Decimal, localcontext

PRECISION = 80
Q96 = 2 ** 96


def sqrt_ratio_at_tick(tick: int) -> Decimal:
    with localcontext() as ctx:
        ctx.prec = PRECISION
        return Decimal("1.0001") ** (Decimal(tick) / 2)


def amounts_for_liquidity(liquidity: int, sqrt_price_x96: int, tick_lower: int,
                          tick_upper: int) -> tuple[Decimal, Decimal]:
    """Raw token units (not divided by decimals): (amount0, amount1)."""
    with localcontext() as ctx:
        ctx.prec = PRECISION
        lq = Decimal(liquidity)
        p = Decimal(sqrt_price_x96) / Decimal(Q96)
        a = sqrt_ratio_at_tick(tick_lower)
        b = sqrt_ratio_at_tick(tick_upper)
        if p <= a:
            return lq * (b - a) / (a * b), Decimal(0)
        if p >= b:
            return Decimal(0), lq * (b - a)
        return lq * (b - p) / (p * b), lq * (p - a)


def price_at_tick(tick: int, dec0: int, dec1: int) -> Decimal:
    """token1 per token0, human units."""
    with localcontext() as ctx:
        ctx.prec = PRECISION
        return Decimal("1.0001") ** tick * Decimal(10) ** (dec0 - dec1)


def price_from_sqrt_x96(sqrt_price_x96: int, dec0: int, dec1: int) -> Decimal:
    with localcontext() as ctx:
        ctx.prec = PRECISION
        p = Decimal(sqrt_price_x96) / Decimal(Q96)
        return p * p * Decimal(10) ** (dec0 - dec1)


def in_range(tick_current: int, tick_lower: int, tick_upper: int) -> bool:
    return tick_lower <= tick_current < tick_upper
