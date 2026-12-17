"""Binance Dual Investment positions: one row per position, totals per coin. Pure.

Moved here from the Axioma admin app (admin_app/dual_positions.py). Units, checked there on a settled position:
`apr` is a decimal fraction, so 114 USDT at 2.2074 for 1 day estimates 0.689 USDT against 0.684 actually paid.
Totals are per invest coin: amounts in different coins are never added together.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal

from portfolio.types import DciPositionRow

ACTIVE, SETTLED = "active", "settled"
_STATUS = {"PURCHASE_SUCCESS": ACTIVE, "SETTLED": SETTLED}
_PLACES = Decimal("1e-8")


@dataclass(frozen=True)
class DualPosition:
    status: str                         # active | settled | the Binance status in lower case
    option_type: str | None
    invest_coin: str
    amount: Decimal
    target_coin: str | None
    strike_price: Decimal | None
    apr_pct: Decimal | None
    duration_days: int | None
    est_interest: Decimal | None        # amount x APR x days / 365, in invest_coin
    exercised: bool | None              # None until settled
    settle_price: Decimal | None
    settle_amount: Decimal | None
    settle_asset: str | None
    realised_interest: Decimal | None   # settle amount - amount; only when paid back in invest_coin
    subscribed_ms: int | None
    purchase_end_ms: int | None
    settle_ms: int | None
    position_id: str


@dataclass(frozen=True)
class DualTotal:
    """Totals of one invest coin."""
    invest_coin: str
    positions: int
    invested: Decimal
    active: Decimal
    settled: Decimal
    est_interest: Decimal
    realised_interest: Decimal
    exercised: int
    not_exercised: int
    weighted_apr_pct: Decimal | None    # weighted by amount


def _d(s: str | None) -> Decimal | None:
    return None if s is None else Decimal(s)


def build_positions(rows: Sequence[DciPositionRow]) -> list[DualPosition]:
    """The newest read of each position: active first, then settled, each by settle date, newest first."""
    latest: dict[str, DciPositionRow] = {}
    for r in rows:
        old = latest.get(r.position_id)
        if old is None or (r.ts_fetched, r.run_id) >= (old.ts_fetched, old.run_id):
            latest[r.position_id] = r
    out = []
    for r in latest.values():
        amount, apr, paid = Decimal(r.amount), _d(r.apr), _d(r.settle_amount)
        est = None
        if apr is not None and r.duration_days is not None:
            est = (amount * apr * r.duration_days / 365).quantize(_PLACES)
        returned = r.is_exercised is False and r.settle_asset == r.invest_coin and paid is not None
        out.append(DualPosition(
            _STATUS.get(r.status, r.status.lower()), r.option_type, r.invest_coin, amount, r.target_coin,
            _d(r.strike_price), None if apr is None else apr * 100, r.duration_days, est, r.is_exercised,
            _d(r.settle_price), paid, r.settle_asset, paid - amount if returned else None,
            r.ts_subscription, r.ts_purchase_end, r.ts_settle, r.position_id))
    rank = {ACTIVE: 0, SETTLED: 1}
    return sorted(out, key=lambda p: (rank.get(p.status, 2), -(p.settle_ms or 0), p.position_id))


def totals(positions: Sequence[DualPosition]) -> list[DualTotal]:
    """Per invest coin. Only active and settled positions count: a failed purchase invested nothing."""
    by: dict[str, list[DualPosition]] = {}
    for p in positions:
        if p.status in (ACTIVE, SETTLED):
            by.setdefault(p.invest_coin, []).append(p)
    out = []
    for coin, ps in sorted(by.items()):
        rated = [p for p in ps if p.apr_pct is not None and p.amount]
        weight = sum((p.amount for p in rated), Decimal(0))
        out.append(DualTotal(
            coin, len(ps), sum((p.amount for p in ps), Decimal(0)),
            sum((p.amount for p in ps if p.status == ACTIVE), Decimal(0)),
            sum((p.amount for p in ps if p.status == SETTLED), Decimal(0)),
            sum((p.est_interest or Decimal(0) for p in ps), Decimal(0)),
            sum((p.realised_interest or Decimal(0) for p in ps), Decimal(0)),
            sum(1 for p in ps if p.exercised is True), sum(1 for p in ps if p.exercised is False),
            (sum((p.apr_pct * p.amount for p in rated), Decimal(0)) / weight).quantize(Decimal("0.0001"))
            if weight else None))
    return out
