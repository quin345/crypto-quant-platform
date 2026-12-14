"""Spot symbol discovery for /api/v3/myTrades (SPEC-003 sections 2 and 5, WP-D).

myTrades is per symbol, and delisted symbols are absent from exchangeInfo. Candidates are every asset
ever seen (balances, deposits, withdrawals, converts, dust, transfers, earn, dividends, Dual
Investment, fiat) x the configured quote assets:
  * pair listed in exchangeInfo (or the ticker)               -> origin "listed"
  * asset with NO listed pair at all against any quote         -> its pairs are probed, origin
    "delisted_probe" (a probe of a symbol without trades costs one request, so the plan is counted)
  * configured spot_trade_symbols_extra                         -> origin "extra", always first.
Pure planning; the only network call is collect_exchange_info (public, one request).
"""
from __future__ import annotations

import json
import logging
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from portfolio.binance.client import BinanceClient
from portfolio.net.http import RecordEmitter

log = logging.getLogger("portfolio.binance.symbols")

EXCHANGE_INFO = "/api/v3/exchangeInfo"       # VERIFY: public, current symbols only


@dataclass(frozen=True)
class PlannedSymbol:
    symbol: str
    base: str
    quote: str
    origin: str                  # extra | listed | delisted_probe


@dataclass(frozen=True)
class SymbolPlan:
    items: tuple[PlannedSymbol, ...]
    unsplittable: tuple[str, ...]            # extra symbols that cannot be split into base/quote
    assets: int                              # distinct candidate base assets

    def count(self, origin: str) -> int:
        return sum(1 for i in self.items if i.origin == origin)


def parse_exchange_info(text: str | None) -> dict[str, tuple[str, str]]:
    """{symbol: (baseAsset, quoteAsset)} of every symbol the response lists (any status)."""
    try:
        body = json.loads(text or "")
    except ValueError:
        return {}
    rows = body.get("symbols") if isinstance(body, dict) else None
    out: dict[str, tuple[str, str]] = {}
    for r in rows if isinstance(rows, list) else []:
        if isinstance(r, dict) and all(isinstance(r.get(k), str) for k in ("symbol", "baseAsset", "quoteAsset")):
            out[r["symbol"]] = (r["baseAsset"], r["quoteAsset"])
    return out


def collect_exchange_info(client: BinanceClient, pub: RecordEmitter, base_url: str) -> dict[str, tuple[str, str]]:
    """One public request; the symbol map is empty when the call failed (planner falls back to the ticker)."""
    res = client.public_request(base_url, EXCHANGE_INFO, {})
    pub.emit(endpoint=f"GET {EXCHANGE_INFO}", scope="all", kind="meta", params={}, status=res.status,
             http_status=res.http_status, body_text=res.text, error=res.error)
    return parse_exchange_info(res.text) if res.status == "ok" else {}


def plan_spot_symbols(*, assets: Iterable[str], quotes: tuple[str, ...],
                      listed: Mapping[str, tuple[str, str]], ticker: frozenset[str],
                      extra_symbols: tuple[str, ...], split, probe_delisted: bool = True) -> SymbolPlan:
    """split(symbol, quotes) -> (base, quote) | None, as collector.split_symbol."""
    uniq = sorted({a for a in assets if a})
    extras: list[PlannedSymbol] = []
    unsplittable: list[str] = []
    for sym in sorted(set(extra_symbols)):
        sp = listed.get(sym) or split(sym, quotes)
        if sp is None:
            unsplittable.append(sym)
        else:
            extras.append(PlannedSymbol(sym, sp[0], sp[1], "extra"))
    taken = {e.symbol for e in extras}
    listed_items: list[PlannedSymbol] = []
    probes: list[PlannedSymbol] = []
    for a in uniq:
        pairs = [(f"{a}{q}", q) for q in quotes if a != q]
        live = [(s, q) for s, q in pairs if s in listed or s in ticker]
        if live:
            listed_items += [PlannedSymbol(s, a, q, "listed") for s, q in live if s not in taken]
        elif probe_delisted and a not in quotes:      # a quote asset is not a base of its own pairs
            probes += [PlannedSymbol(s, a, q, "delisted_probe") for s, q in pairs if s not in taken]
    plan = SymbolPlan(tuple(extras + listed_items + probes), tuple(unsplittable), len(uniq))
    log.info("spot symbols planned: %d (extra %d, listed %d, delisted probes %d) from %d assets",
             len(plan.items), plan.count("extra"), plan.count("listed"), plan.count("delisted_probe"),
             plan.assets)
    return plan
