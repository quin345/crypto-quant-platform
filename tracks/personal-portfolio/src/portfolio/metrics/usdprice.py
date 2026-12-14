"""USD price function over the existing PriceBook (pure). Unpriced assets return None."""
from __future__ import annotations

from collections.abc import Iterable
from decimal import Decimal

from portfolio.metrics._ledger import PriceFn
from portfolio.pricing import PriceBook


def book_price_fn(book: PriceBook, stablecoins: Iterable[str] = ("USDT",)) -> PriceFn:
    """Daily close of the event day, else the run's ticker (as-of); stablecoins at the USDT/USD rate.

    Used only for analytics-basis valuation; an asset with no market is None, never guessed.
    """
    stable = {s.upper() for s in stablecoins} | {"USDT"}
    usdt = book.usdt_usd().price_usd
    cache: dict[tuple[str, int], Decimal | None] = {}

    def fn(asset: str, ts: int) -> Decimal | None:
        a = asset.upper()
        key = (a, ts // 86_400_000)
        if key in cache:
            return cache[key]
        if a in stable:
            p = usdt
        else:
            pv = book.kline_close_usd(a, ts)
            p = pv.price_usd if pv.price_usd is not None else book.price(a).price_usd
        out = None if p is None or p <= 0 else Decimal(repr(p))
        cache[key] = out
        return out

    return fn
