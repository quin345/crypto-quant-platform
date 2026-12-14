"""Income / cost aggregation from the ledger (SPEC-002 section 5.10)."""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from decimal import Decimal, InvalidOperation

from portfolio.pricing import PriceBook
from portfolio.timeutil import month_key
from portfolio.types import (
    EventType, IncomeBar, IncomeCategory, IncomeRow, IncomeView, LedgerLeg, Label,
)

_NOTES = (
    "Negative funding = paid; commissions are negative.",
    "Income and fees are valued at the as-of price, not at receipt; native quantities are exact.",
    "Only the lookback windows that were collected are included (see data quality).",
)


def categorize(leg: LedgerLeg) -> tuple[str, tuple[str, ...]] | None:
    """(category, extra labels) or None if the leg is not income/cost."""
    et, st = leg.event_type, leg.event_subtype
    if et == EventType.FUNDING.value:
        return IncomeCategory.FUNDING_FEE.value, ()
    if et == EventType.FEE.value:
        if st == "futures_commission":
            return IncomeCategory.FUTURES_COMMISSION.value, ()
        if st == "spot_commission":
            return IncomeCategory.SPOT_COMMISSION.value, ()
        if st == "withdraw_fee":
            return IncomeCategory.WITHDRAWAL_FEE.value, ()
        if st in ("gas", "fee"):                       # SPEC-003: EVM gas and Solana network fee legs
            return IncomeCategory.GAS_FEE.value, ()
        # SPEC-002 ambiguity: a fee leg with an unlisted subtype is not mapped by section 5.10.
        # Dropping it would hide a cost; it is kept as other_income and labeled UNDECODED.
        return IncomeCategory.OTHER_INCOME.value, (Label.UNDECODED.value,)
    if et == EventType.REALIZED_PNL.value:
        return IncomeCategory.REALIZED_PNL.value, ()
    if et == EventType.INTEREST.value:
        return IncomeCategory.EARN_REWARD.value, ()
    if et in (EventType.REWARD.value, EventType.UNKNOWN.value):
        return IncomeCategory.OTHER_INCOME.value, ()
    return None


def _dec(leg: LedgerLeg) -> Decimal:
    try:
        return Decimal(leg.quantity_dec)
    except (InvalidOperation, TypeError):
        return Decimal(repr(leg.quantity))


def build_income(ledger: Iterable[LedgerLeg], book: PriceBook, lookback_days: int) -> IncomeView:
    qty: dict[tuple[str, str, str], Decimal] = defaultdict(Decimal)
    labels: dict[tuple[str, str, str], set[str]] = defaultdict(set)
    for leg in ledger:
        cat = categorize(leg)
        if cat is None:
            continue
        key = (month_key(leg.ts_event), cat[0], leg.asset)
        qty[key] += _dec(leg)
        labels[key].update(leg.labels)
        labels[key].update(cat[1])
    rows: list[IncomeRow] = []
    for (month, category, asset), q in qty.items():
        quantity = float(q)
        pv = book.price(asset)
        lab = set(labels[(month, category, asset)]) | set(pv.labels) | {Label.VALUED_AT_ASOF_PRICE.value}
        value = None if pv.price_usd is None else quantity * pv.price_usd
        rows.append(IncomeRow(month, category, asset, quantity, value, tuple(sorted(lab))))
    # month descending, then category, asset ascending
    rows_sorted = tuple(sorted(rows, key=lambda r: (_neg_month(r.month), r.category, r.asset)))

    monthly: dict[tuple[str, str], float] = defaultdict(float)
    totals: dict[str, float] = defaultdict(float)
    for r in rows:
        if r.value_usd is not None:
            monthly[(r.month, r.category)] += r.value_usd
            totals[r.category] += r.value_usd
    bars = tuple(IncomeBar(m, c, v) for (m, c), v in sorted(monthly.items()))
    months = tuple(sorted({r.month for r in rows}))
    return IncomeView(rows=rows_sorted, monthly=bars, totals_usd=dict(sorted(totals.items())),
                      months=months, lookback_days=lookback_days, notes=_NOTES)


def _neg_month(m: str) -> tuple[int, int]:
    y, mo = m.split("-")
    return (-int(y), -int(mo))
