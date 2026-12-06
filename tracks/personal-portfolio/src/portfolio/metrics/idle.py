"""Idle-capital point estimate (SPEC-002 section 5.10, D9)."""
from __future__ import annotations

from collections.abc import Iterable, Sequence

from portfolio.snapshot import location_name
from portfolio.types import (
    AssetClass, AssetKind, EarnRate, HoldingSnapshotRow, IdleRow, IdleView, Label, Venue,
)

RATE_SOURCE = "binance_simple_earn_flexible"
_KEEP_FROM_ROW = (Label.PARTIAL_SNAPSHOT.value, Label.USDT_USD_ASSUMED.value)

_NOTES = (
    "Advertised vs realized APR: the Simple Earn flexible APR is the advertised rate and may differ "
    "from what is actually earned (SPEC-001 A3).",
    "Tier caps and bonus-tier limits are not modeled; the highest purchasable product rate is used.",
    "Web3 balances are compared to a Binance rate that carries different risk (custody, smart "
    "contract, liquidity); treat as a benchmark proxy only.",
    "Futures margin and Simple Earn balances are excluded from idle capital.",
)


def is_idle(r: HoldingSnapshotRow) -> bool:
    if r.asset_class != AssetClass.STABLECOIN.value or r.value_usd is None or r.value_usd <= 0:
        return False
    if r.account in ("binance:spot", "binance:funding"):
        return True
    return (r.venue == Venue.WEB3.value
            and r.asset_kind in (AssetKind.TOKEN.value, AssetKind.NATIVE.value)
            and not r.account.endswith(":lp"))


def build_idle(rows: Sequence[HoldingSnapshotRow], rates: Iterable[EarnRate]) -> IdleView:
    """`rows`: latest snapshot; `rates`: EarnRate rows of that snapshot's run only."""
    best: dict[str, float] = {}
    for rt in rates:
        if rt.can_purchase:
            a = rt.asset.upper()
            best[a] = max(best.get(a, rt.apr), rt.apr)
    out: list[IdleRow] = []
    for r in rows:
        if not is_idle(r):
            continue
        assert r.value_usd is not None
        apr = best.get((r.price_symbol or "").upper())
        labels = {Label.ESTIMATE.value} | {l for l in r.labels if l in _KEEP_FROM_ROW}
        if r.venue == Venue.WEB3.value:
            labels.add(Label.BENCHMARK_PROXY.value)
        annual = None if apr is None else r.value_usd * apr
        out.append(IdleRow(
            location=location_name(r.account), asset=r.asset, quantity=r.quantity,
            value_usd=r.value_usd, apr=apr, est_annual_usd=annual,
            est_monthly_usd=None if annual is None else annual / 12.0,
            rate_source=RATE_SOURCE if apr is not None else "none", labels=tuple(sorted(labels))))
    out.sort(key=lambda x: (-x.value_usd, x.location, x.asset))
    return IdleView(rows=tuple(out), total_idle_usd=sum(x.value_usd for x in out),
                    total_est_annual_usd=(sum(x.est_annual_usd for x in out if x.est_annual_usd is not None)
                          if any(x.est_annual_usd is not None for x in out) else None),
                    notes=_NOTES)
