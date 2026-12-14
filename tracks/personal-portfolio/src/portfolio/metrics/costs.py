"""Costs table: trading fees, withdrawal fees and gas by month x venue x asset, and the share of
traded value (SPEC-003 section 6, SPEC-001 section 6.11). Pure. Unpriced fees keep their quantity
and are excluded from USD totals and counted, never valued by guess."""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from decimal import Decimal

from portfolio.metrics._ledger import ANALYTICS_BASIS, PriceFn, dec, group_legs, month_of, quote_price
from portfolio.metrics.fills import Fill
from portfolio.types import LedgerLeg

CATEGORIES = ("trading_fee", "withdrawal_fee", "gas", "other_fee")


@dataclass(frozen=True)
class CostRow:
    month: str
    venue: str
    asset: str
    category: str
    amount: Decimal                 # magnitude paid, in `asset`
    usd: Decimal | None             # priced part only; None when no leg of the bucket could be priced
    count: int
    unpriced_count: int


@dataclass(frozen=True)
class CostShare:
    month: str
    venue: str
    trading_fees_usd: Decimal       # priced trading fees
    traded_usd: Decimal             # priced traded value (quote side of fills)
    share: Decimal | None           # trading_fees_usd / traded_usd; None when nothing priced traded
    unpriced_fees: int
    unpriced_trades: int


@dataclass(frozen=True)
class CostsResult:
    rows: tuple[CostRow, ...]
    shares: tuple[CostShare, ...]
    basis: str = ANALYTICS_BASIS


def classify(leg: LedgerLeg, group_types: set[str]) -> str:
    sub = leg.event_subtype.lower()
    if "gas" in sub:
        return "gas"
    if "withdraw" in sub or "withdrawal" in group_types:
        return "withdrawal_fee"
    if "commission" in sub or "trade" in group_types or "swap" in group_types:
        return "trading_fee"
    if leg.venue == "web3":
        return "gas"
    return "other_fee"


def build_costs(ledger: Iterable[LedgerLeg], fills: Iterable[Fill], price_fn: PriceFn, *,
                groups: Mapping[str, list[LedgerLeg]] | None = None) -> CostsResult:
    month = month_of

    acc: dict[tuple[str, str, str, str], list] = {}      # key -> [amount, usd, priced_n, n, unpriced_n]
    fee_usd: dict[tuple[str, str], Decimal] = defaultdict(Decimal)
    fee_unpriced: dict[tuple[str, str], int] = defaultdict(int)
    for gid, legs in (groups if groups is not None else group_legs(ledger)).items():
        types = {g.event_type for g in legs}
        for g in legs:
            if g.leg_role != "fee" and g.event_type != "fee":
                continue
            q = abs(dec(g))
            if q == 0:
                continue
            cat = classify(g, types)
            m = month(g.ts_event)
            a = acc.setdefault((m, g.venue, g.asset, cat), [Decimal(0), Decimal(0), 0, 0, 0])
            a[0] += q
            a[3] += 1
            px = quote_price(price_fn, g.asset, g.ts_event)
            if px is None:
                a[4] += 1
                if cat == "trading_fee":
                    fee_unpriced[(m, g.venue)] += 1
            else:
                a[1] += q * px
                a[2] += 1
                if cat == "trading_fee":
                    fee_usd[(m, g.venue)] += q * px
    rows = tuple(CostRow(m, v, asset, cat, a[0], a[1] if a[2] else None, a[3], a[4])
                 for (m, v, asset, cat), a in sorted(acc.items()))
    traded: dict[tuple[str, str], Decimal] = defaultdict(Decimal)
    trade_unpriced: dict[tuple[str, str], int] = defaultdict(int)
    for f in fills:
        key = (month(f.ts_ms), f.venue)
        px = quote_price(price_fn, f.quote_asset, f.ts_ms) if f.quote_asset else None
        if f.quote_value is None or px is None:
            trade_unpriced[key] += 1
        else:
            traded[key] += f.quote_value * px
    keys = sorted(set(fee_usd) | set(fee_unpriced) | set(traded) | set(trade_unpriced)
                  | {(m, v) for (m, v, _a, c) in acc if c == "trading_fee"})
    shares = tuple(CostShare(m, v, fee_usd.get((m, v), Decimal(0)), traded.get((m, v), Decimal(0)),
                             fee_usd.get((m, v), Decimal(0)) / traded[(m, v)] if traded.get((m, v)) else None,
                             fee_unpriced.get((m, v), 0), trade_unpriced.get((m, v), 0))
                   for m, v in keys)
    return CostsResult(rows, shares)
