from decimal import Decimal

import pytest

from portfolio.onchain import lpmath as lp


def rel(a, b):
    return abs(Decimal(a) - Decimal(b)) / abs(Decimal(b))


def test_lp_v1_symmetric_in_range():
    a0, a1 = lp.amounts_for_liquidity(10 ** 18, 2 ** 96, -6932, 6932)
    exp = Decimal("292899639932783119.3832813")
    assert rel(a0, exp) < Decimal("1e-12") and rel(a1, exp) < Decimal("1e-12")
    assert rel(a0, a1) < Decimal("1e-30")


def test_lp_v2_below_range():
    a0, a1 = lp.amounts_for_liquidity(10 ** 18, 2 ** 96, 6932, 13864)
    assert rel(a0, Decimal("207109440860029119.6478829")) < Decimal("1e-12") and a1 == 0


def test_lp_v3_above_range():
    a0, a1 = lp.amounts_for_liquidity(10 ** 18, 2 ** 96, -13864, -6932)
    assert a0 == 0 and rel(a1, Decimal("207109440860029119.6478829")) < Decimal("1e-12")


def test_lp_v4_weth_usdc():
    sqrt = 3543191142285914205922034
    r0, r1 = lp.amounts_for_liquidity(10 ** 15, sqrt, -207240, -196320)
    assert rel(r0.scaleb(-18), Decimal("4.0450651589881398")) < Decimal("1e-12")
    assert rel(r1.scaleb(-6), Decimal("13093.808056582982")) < Decimal("1e-12")
    assert rel(lp.price_from_sqrt_x96(sqrt, 18, 6), Decimal("1999.99999999999")) < Decimal("1e-12")
    assert rel(lp.price_at_tick(-207240, 18, 6), Decimal("1000.3020134684")) < Decimal("1e-12")
    assert rel(lp.price_at_tick(-196320, 18, 6), Decimal("2980.9658880618")) < Decimal("1e-12")


def test_tick_boundary_constants():
    q = 2 ** 96
    assert rel(lp.sqrt_ratio_at_tick(-887272) * q, 4295128739) < Decimal("1e-9")
    assert rel(lp.sqrt_ratio_at_tick(887272) * q,
               1461446703485210103287273052203988822378723970342) < Decimal("1e-9")


def test_in_range_half_open():
    assert lp.in_range(0, 0, 10) and not lp.in_range(10, 0, 10) and not lp.in_range(-1, 0, 10)


def test_returns_decimal_and_precision():
    a0, _ = lp.amounts_for_liquidity(10 ** 18, 2 ** 96, -6932, 6932)
    assert isinstance(a0, Decimal)
    import decimal
    assert decimal.getcontext().prec == 28        # local context did not leak
