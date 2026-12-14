"""Realised result tables (SPEC-003 section 6, SPEC-001 section 6.10). Pure.

Everything here is ANALYTICS_BASIS, not tax. Futures realised PnL and funding come from the
ledger pnl / funding legs. Spot realised result is computed by FIFO lots per asset in USD:
lots are valued from the execution `price_hint` of the trade (principal x quote) or from the
price table. An asset that cannot be priced for every trade leg is excluded and counted; a sale
with no lot behind it (history before the first collected event) is reported as uncovered
quantity, never given a guessed cost. Cash-like assets (stablecoins) carry no lots. Fee legs are costs (see costs.py) and do not move lots.
"""
from __future__ import annotations

from collections import defaultdict, deque
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass
from decimal import Decimal

from portfolio.metrics._ledger import ANALYTICS_BASIS, PriceFn, dec, group_legs, group_ts, month_of, quote_price
from portfolio.types import LedgerLeg

SPOT_TRADE_TYPES = ("trade", "swap")
LOT_INCOME_TYPES = ("reward", "interest")
CATEGORIES = ("futures_realized", "funding", "spot_fifo")
# Cash-like assets carry no lots: their disposals realise nothing against the USD numeraire.
DEFAULT_NUMERAIRE = ("USDT", "USDC", "FDUSD", "DAI", "TUSD", "USDP", "USD1", "USDE", "PYUSD", "BUSD", "USD")


@dataclass(frozen=True)
class RealizedRow:
    month: str
    asset: str                      # futures: settlement asset; spot: the disposed asset
    category: str                   # CATEGORIES
    amount: Decimal                 # futures: in `asset`; spot_fifo: USD
    usd: Decimal | None             # USD value of `amount` (None if the asset is unpriced)
    count: int
    source: str                     # "income" | "fills" | "ledger" | "fifo"
    basis: str = ANALYTICS_BASIS


@dataclass(frozen=True)
class SpotDisposal:
    ts_ms: int
    event_group_id: str
    venue: str
    asset: str
    quantity: Decimal               # quantity matched against lots
    proceeds_usd: Decimal
    cost_usd: Decimal
    result_usd: Decimal
    uncovered_quantity: Decimal     # sold with no lot behind it: excluded from the result


@dataclass(frozen=True)
class RealizedResult:
    rows: tuple[RealizedRow, ...]
    disposals: tuple[SpotDisposal, ...]
    unpriced_assets: tuple[str, ...]            # excluded from the FIFO result
    unpriced_legs: int                          # trade legs belonging to those assets
    uncovered: tuple[tuple[str, Decimal], ...]  # asset -> quantity sold without a lot
    open_lots: tuple[tuple[str, Decimal, Decimal], ...]   # asset, units left, remaining cost USD
    basis: str = ANALYTICS_BASIS

    @property
    def spot_total_usd(self) -> Decimal:
        return sum((d.result_usd for d in self.disposals), Decimal(0))


@dataclass
class _Ev:
    ts: int
    gid: str
    venue: str
    asset: str
    qty: Decimal
    px: Decimal | None


def _leg_prices(legs: list[LedgerLeg], price_fn: PriceFn) -> dict[str, Decimal | None]:
    """USD unit price per leg ledger_id: execution price x quote price when a hint exists, else table."""
    ts = group_ts(legs)
    px: dict[str, Decimal | None] = {}
    principal = [g for g in legs if g.leg_role == "principal"]
    counter = [g for g in legs if g.leg_role == "counter"]
    if len(principal) == 1 and len(counter) == 1:
        p, c = principal[0], counter[0]
        hint = p.price_hint if p.price_hint is not None else c.price_hint
        cp = quote_price(price_fn, c.asset, ts)
        if hint is not None and cp is not None and hint > 0:
            px[p.ledger_id] = Decimal(repr(hint)) * cp
            px[c.ledger_id] = cp
    for g in legs:
        if g.ledger_id not in px:
            px[g.ledger_id] = quote_price(price_fn, g.asset, g.ts_event)
    return px


def _futures_rows(legs_by_group: Mapping[str, list[LedgerLeg]], price_fn: PriceFn) -> list[RealizedRow]:
    # income-sourced PnL is the authority; fill-embedded pnl legs fill only buckets without income
    income: dict[tuple[str, str], list] = {}
    fills: dict[tuple[str, str], list] = {}
    funding: dict[tuple[str, str], list] = {}
    for legs in legs_by_group.values():
        for g in legs:
            q = dec(g)
            if q == 0:
                continue
            m = month_of(g.ts_event)
            if g.leg_role == "funding" or g.event_type == "funding":
                target = funding
            elif g.event_type == "realized_pnl" or (g.leg_role == "pnl" and g.event_subtype.startswith("usdm_income")):
                target = income
            elif g.leg_role == "pnl":
                target = fills
            else:
                continue
            a = target.setdefault((m, g.asset), [Decimal(0), Decimal(0), 0, 0])
            a[0] += q
            a[3] += 1
            px = quote_price(price_fn, g.asset, g.ts_event)
            if px is not None:
                a[1] += q * px
                a[2] += 1
    rows: list[RealizedRow] = []
    for (m, asset), a in sorted(income.items()):
        rows.append(RealizedRow(m, asset, "futures_realized", a[0], a[1] if a[2] else None, a[3], "income"))
    for (m, asset), a in sorted(fills.items()):
        if (m, asset) not in income:
            rows.append(RealizedRow(m, asset, "futures_realized", a[0], a[1] if a[2] else None, a[3], "fills"))
    for (m, asset), a in sorted(funding.items()):
        rows.append(RealizedRow(m, asset, "funding", a[0], a[1] if a[2] else None, a[3], "ledger"))
    return rows


def build_realized(ledger: Iterable[LedgerLeg], price_fn: PriceFn, *,
                   numeraire: Collection[str] = DEFAULT_NUMERAIRE,
                   groups: Mapping[str, list[LedgerLeg]] | None = None) -> RealizedResult:
    cash = {a.upper() for a in numeraire}
    groups = groups if groups is not None else group_legs(ledger)
    rows = _futures_rows(groups, price_fn)

    events: list[_Ev] = []
    for gid, legs in groups.items():
        spot_trade = any(g.event_type in SPOT_TRADE_TYPES for g in legs) and not any(
            g.event_subtype == "usdm_fill" for g in legs)
        if spot_trade:
            px = _leg_prices(legs, price_fn)
            for g in legs:
                if g.leg_role in ("principal", "counter") and dec(g) != 0 and g.asset.upper() not in cash:
                    events.append(_Ev(g.ts_event, gid, g.venue, g.asset, dec(g), px[g.ledger_id]))
        else:
            for g in legs:
                if g.event_type in LOT_INCOME_TYPES and dec(g) > 0 and g.asset.upper() not in cash:
                    events.append(_Ev(g.ts_event, gid, g.venue, g.asset, dec(g),
                                      quote_price(price_fn, g.asset, g.ts_event)))
    unpriced = sorted({e.asset for e in events if e.px is None})
    bad = set(unpriced)
    unpriced_legs = sum(1 for e in events if e.asset in bad)
    events = [e for e in events if e.asset not in bad]
    events.sort(key=lambda e: (e.ts, e.gid, 0 if e.qty < 0 else 1, e.asset))

    lots: dict[str, deque[list[Decimal]]] = defaultdict(deque)     # asset -> [units, unit cost usd]
    uncovered: dict[str, Decimal] = defaultdict(Decimal)
    disposals: list[SpotDisposal] = []
    for e in events:
        assert e.px is not None
        if e.qty > 0:
            lots[e.asset].append([e.qty, e.px])
            continue
        need = -e.qty
        matched, cost = Decimal(0), Decimal(0)
        q = lots[e.asset]
        while need > 0 and q:
            lot = q[0]
            take = min(lot[0], need)
            cost += take * lot[1]
            matched += take
            need -= take
            lot[0] -= take
            if lot[0] == 0:
                q.popleft()
        if need > 0:
            uncovered[e.asset] += need
        if matched > 0 or need > 0:
            proceeds = matched * e.px
            disposals.append(SpotDisposal(e.ts, e.gid, e.venue, e.asset, matched, proceeds, cost,
                                          proceeds - cost, need))
    agg: dict[tuple[str, str], list] = {}
    for d in disposals:
        if d.quantity == 0:
            continue
        a = agg.setdefault((month_of(d.ts_ms), d.asset), [Decimal(0), 0])
        a[0] += d.result_usd
        a[1] += 1
    for (m, asset), a in sorted(agg.items()):
        rows.append(RealizedRow(m, asset, "spot_fifo", a[0], a[0], a[1], "fifo"))
    open_lots = tuple((asset, sum((l[0] for l in q), Decimal(0)), sum((l[0] * l[1] for l in q), Decimal(0)))
                      for asset, q in sorted(lots.items()) if q)
    disposals.sort(key=lambda d: (-d.ts_ms, d.event_group_id, d.asset))
    return RealizedResult(tuple(rows), tuple(disposals), tuple(unpriced), unpriced_legs,
                          tuple(sorted(uncovered.items())), open_lots)
