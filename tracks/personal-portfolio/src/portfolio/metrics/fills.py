"""Fills table: trades with symbol, side, quantity, price, quote value, fee (SPEC-003 section 6). Pure."""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from decimal import Decimal

from portfolio.metrics._ledger import dec, first_non_null, group_legs, group_ts
from portfolio.types import LedgerLeg

TRADE_TYPES = ("trade", "swap")


@dataclass(frozen=True)
class Fill:
    event_group_id: str
    ts_ms: int
    venue: str
    network: str | None
    subtype: str
    symbol: str
    side: str                          # BUY | SELL
    base_asset: str
    quantity: Decimal                  # magnitude of the base leg
    price: Decimal | None              # price_hint, else quote value / quantity
    quote_asset: str | None
    quote_value: Decimal | None        # magnitude; quantity x price for contract fills
    fees: tuple[tuple[str, Decimal], ...]   # (fee asset, magnitude), one entry per asset
    order_id: str | None
    flags: tuple[str, ...]


@dataclass(frozen=True)
class SymbolTotal:
    symbol: str
    quote_asset: str | None
    market: str                        # fill subtype: spot, usdm_fill, convert, ...
    fills: int
    buy_quantity: Decimal
    sell_quantity: Decimal
    quote_value: Decimal
    fee_by_asset: tuple[tuple[str, Decimal], ...]


def _fees(legs: list[LedgerLeg]) -> tuple[tuple[str, Decimal], ...]:
    by: dict[str, Decimal] = defaultdict(Decimal)
    for g in legs:
        if g.leg_role == "fee":
            by[g.asset] += abs(dec(g))
    return tuple(sorted(by.items()))


def build_fills(ledger: Iterable[LedgerLeg], *,
                groups: Mapping[str, list[LedgerLeg]] | None = None) -> list[Fill]:
    """One fill per trade group (dust: one per spent asset). Newest first."""
    out: list[Fill] = []
    for gid, legs in (groups if groups is not None else group_legs(ledger)).items():
        head = legs[0]
        if head.event_type not in TRADE_TYPES and not any(g.event_type in TRADE_TYPES for g in legs):
            continue
        principals = [g for g in legs if g.leg_role == "principal" and dec(g) != 0]
        counters = [g for g in legs if g.leg_role == "counter" and dec(g) != 0]
        if not principals:
            continue
        fees = _fees(legs)
        flags = tuple(sorted({lab for g in legs for lab in g.labels}))
        ts = group_ts(legs)
        order = first_non_null(g.order_id or g.trade_id for g in legs)
        sub = head.event_subtype
        if sub == "dust" or len(principals) > 1:
            # batch conversion: one row per spent asset; the received asset is the quote side
            recv = next((g for g in legs if dec(g) > 0 and g.leg_role != "fee"), None)
            for p in principals:
                q = dec(p)
                out.append(Fill(gid, ts, p.venue, p.network, sub, f"{p.asset}/{recv.asset}" if recv else p.asset,
                                "BUY" if q > 0 else "SELL", p.asset, abs(q), None,
                                recv.asset if recv else None, None, fees if p is principals[0] else (),
                                order, flags))
            continue
        p = principals[0]
        q = dec(p)
        c = counters[0] if counters else None
        qty = abs(q)
        hint = None if p.price_hint is None else Decimal(repr(p.price_hint))
        quote_value: Decimal | None = abs(dec(c)) if c is not None else None
        price = hint
        if price is None and quote_value is not None and qty != 0:
            price = quote_value / qty
        if quote_value is None and price is not None:
            quote_value = qty * price
        quote_asset = c.asset if c is not None else (
            p.symbol[len(p.asset):] if p.symbol and p.symbol.startswith(p.asset) and len(p.symbol) > len(p.asset)
            else ("USDT" if quote_value is not None else None))
        symbol = p.symbol or (f"{p.asset}/{c.asset}" if c is not None else p.asset)
        out.append(Fill(gid, ts, p.venue, first_non_null(g.network for g in legs), sub, symbol,
                        "BUY" if q > 0 else "SELL", p.asset, qty, price, quote_asset, quote_value,
                        fees, order, flags))
    out.sort(key=lambda f: (-f.ts_ms, f.event_group_id, f.base_asset))
    return out


def totals_by_symbol(fills: Iterable[Fill]) -> list[SymbolTotal]:
    acc: dict[tuple[str, str | None, str], dict] = {}
    for f in fills:
        a = acc.setdefault((f.symbol, f.quote_asset, f.subtype), {
            "n": 0, "buy": Decimal(0), "sell": Decimal(0), "qv": Decimal(0), "fee": defaultdict(Decimal)})
        a["n"] += 1
        a["buy" if f.side == "BUY" else "sell"] += f.quantity
        a["qv"] += f.quote_value or Decimal(0)
        for asset, amount in f.fees:
            a["fee"][asset] += amount
    return [SymbolTotal(s, q, m, a["n"], a["buy"], a["sell"], a["qv"], tuple(sorted(a["fee"].items())))
            for (s, q, m), a in sorted(acc.items(), key=lambda kv: (-kv[1]["qv"], kv[0][0], kv[0][1] or "", kv[0][2]))]
