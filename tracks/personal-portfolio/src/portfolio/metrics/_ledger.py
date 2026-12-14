"""Shared helpers for the ledger-derived tables of SPEC-003 (pure, Decimal-safe, no I/O)."""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Iterable
from decimal import Decimal, InvalidOperation

from portfolio.timeutil import month_key
from portfolio.types import LedgerLeg

# (asset symbol, ts_ms) -> USD price per unit, or None when unpriced (never guessed).
PriceFn = Callable[[str, int], "Decimal | None"]

ROLE_ORDER = {"principal": 0, "counter": 1, "reward": 2, "funding": 3, "pnl": 4, "receipt": 5, "fee": 6}
ANALYTICS_BASIS = "ANALYTICS_BASIS"


def dec(leg: LedgerLeg) -> Decimal:
    """Signed quantity as Decimal: `quantity_dec` is authoritative, the float is only a fallback."""
    try:
        d = Decimal(leg.quantity_dec)
        if d.is_finite():
            return d
    except (InvalidOperation, TypeError, ValueError):
        pass
    return Decimal(repr(leg.quantity))


def dec_or_none(v: float | None) -> Decimal | None:
    return None if v is None else Decimal(repr(v))


def _leg_key(g: LedgerLeg) -> tuple[int, int, str]:
    return ROLE_ORDER.get(g.leg_role, 9), g.ts_event, g.ledger_id


def group_legs(ledger: Iterable[LedgerLeg]) -> dict[str, list[LedgerLeg]]:
    """event_group_id -> legs, each group ordered by (role order, ts, ledger_id)."""
    out: dict[str, list[LedgerLeg]] = defaultdict(list)
    for g in ledger:
        out[g.event_group_id].append(g)
    for legs in out.values():
        if len(legs) > 1:
            legs.sort(key=_leg_key)
    return dict(out)


_MONTHS: dict[int, str] = {}


def month_of(ts_ms: int) -> str:
    """UTC "YYYY-MM", cached per day."""
    d = ts_ms // 86_400_000
    m = _MONTHS.get(d)
    if m is None:
        m = _MONTHS[d] = month_key(ts_ms)
    return m


def group_ts(legs: list[LedgerLeg]) -> int:
    return min(g.ts_event for g in legs)


def head_leg(legs: list[LedgerLeg]) -> LedgerLeg:
    """The leg that names the event: first by role order (principal first)."""
    return legs[0]


def first_non_null(values: Iterable[str | None]) -> str | None:
    for v in values:
        if v:
            return v
    return None


def norm_hash(h: str | None) -> str | None:
    return h.strip().lower() if h and h.strip() else None


def quote_price(price_fn: PriceFn, asset: str, ts: int) -> Decimal | None:
    p = price_fn(asset, ts)
    return p if p is not None and p > 0 else None
