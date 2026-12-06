"""Price book and holding valuation (SPEC-002 section 5.8).

Prices come only from Binance tickers/klines via an explicit `price_symbol`. No inverse markets,
no cross rates, no pool prices, no symbol similarity.
"""
from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from portfolio.timeutil import day_start_ms
from portfolio.types import (
    AssetClass, Label, PriceQuote, PriceSource, PricingConfig,
)

# A row carrying any of these is never priced, even if its symbol equals a Binance asset (AC7).
UNPRICEABLE_LABELS = frozenset({Label.UNKNOWN_TOKEN, Label.SPAM, Label.TOKENIZED_STOCK,
                                Label.DISCOVERED})


@dataclass(frozen=True)
class PricedValue:
    price_usd: float | None
    source: str                    # PriceSource value
    labels: tuple[str, ...]


def unpriced() -> PricedValue:
    return PricedValue(None, PriceSource.NONE.value, (Label.UNPRICED.value,))


def _valid(p: float | None) -> bool:
    return p is not None and math.isfinite(p) and p > 0


class PriceBook:
    def __init__(self, ticker: dict[str, float], klines: dict[tuple[str, int], float],
                 cfg: PricingConfig) -> None:
        self._ticker = ticker
        self._klines = klines
        self._cfg = cfg
        self._usdt = self._compute_usdt_usd()

    def _compute_usdt_usd(self) -> PricedValue:
        for sym in self._cfg.usdt_usd_symbols:
            p = self._ticker.get(sym.upper())
            if _valid(p):
                return PricedValue(p, PriceSource.BINANCE_TICKER.value, ())
        return PricedValue(1.0, PriceSource.USDT_PAR_ASSUMED.value, (Label.USDT_USD_ASSUMED.value,))

    def usdt_usd(self) -> PricedValue:
        return self._usdt

    def has_ticker(self) -> bool:
        return bool(self._ticker)

    def price(self, price_symbol: str) -> PricedValue:
        """Rules 2-5 of section 5.8 (rule 1 lives in `price_holding`)."""
        sym = (price_symbol or "").strip().upper()
        if not sym:
            return unpriced()
        if sym == "USDT":
            return self._usdt
        p = self._ticker.get(f"{sym}USDT")
        if not _valid(p):
            return unpriced()
        assert p is not None and self._usdt.price_usd is not None
        return PricedValue(p * self._usdt.price_usd, PriceSource.BINANCE_TICKER.value, self._usdt.labels)

    def kline_close_usd(self, price_symbol: str, day_start_ms_: int) -> PricedValue:
        sym = (price_symbol or "").strip().upper()
        if not sym:
            return unpriced()
        if sym == "USDT":
            return self._usdt
        p = self._klines.get((f"{sym}USDT", day_start_ms(day_start_ms_)))
        if not _valid(p):
            return unpriced()
        assert p is not None and self._usdt.price_usd is not None
        return PricedValue(p * self._usdt.price_usd, PriceSource.BINANCE_KLINE_1D.value,
                           self._usdt.labels)


def build_price_book(quotes: Iterable[PriceQuote], cfg: PricingConfig, run_id: str) -> PriceBook:
    """Ticker quotes: only this run_id. Kline quotes: all runs, latest run wins per symbol/day."""
    ticker: dict[str, float] = {}
    kline_run: dict[tuple[str, int], str] = {}
    klines: dict[tuple[str, int], float] = {}
    for q in quotes:
        if q.price_source == PriceSource.BINANCE_TICKER.value:
            if q.run_id == run_id:
                ticker[q.symbol.upper()] = q.price
        elif q.price_source == PriceSource.BINANCE_KLINE_1D.value:
            key = (q.symbol.upper(), day_start_ms(q.ts_price))
            if key not in kline_run or q.run_id >= kline_run[key]:
                kline_run[key] = q.run_id
                klines[key] = q.price
    return PriceBook(ticker, klines, cfg)


def price_holding(book: PriceBook, price_symbol: str | None,
                  labels: Sequence[str]) -> PricedValue:
    """Full rule set of section 5.8 for a holding/balance row."""
    if price_symbol is None or any(l in UNPRICEABLE_LABELS for l in labels):
        return unpriced()
    return book.price(price_symbol)


def asset_class(price_symbol: str | None, priced: bool, cfg: PricingConfig) -> str:
    if not priced:
        return AssetClass.UNPRICED.value
    if price_symbol is not None and price_symbol.upper() in cfg.stablecoins:
        return AssetClass.STABLECOIN.value
    return AssetClass.VOLATILE.value
