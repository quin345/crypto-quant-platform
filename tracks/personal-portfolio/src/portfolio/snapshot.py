"""Run snapshots and completeness rule (SPEC-002 section 5.9)."""
from __future__ import annotations

import re
from collections.abc import Iterable, Sequence

from portfolio.pricing import asset_class, price_holding, build_price_book
from portfolio.types import (
    AppConfig, BalanceRow, CoverageKind, CoverageRow, CoverageStatus, HoldingSnapshotRow,
    Label, PriceQuote,
)

_OK = {CoverageStatus.OK.value, CoverageStatus.EMPTY.value}
_FAPI_ACCOUNT = re.compile(r"^GET /fapi/v\d+/account$")

EP_PAPI_UM_POSITIONS = "GET /papi/v1/um/positionRisk"   # Portfolio Margin accounts: the futures requirement
EP_TICKER = "GET /api/v3/ticker/price"
EP_SPOT = "GET /api/v3/account"
EP_FUNDING = "POST /sapi/v1/asset/get-funding-asset"
EP_EARN_FLEX_POS = "GET /sapi/v1/simple-earn/flexible/position"
EP_EARN_LOCKED_POS = "GET /sapi/v1/simple-earn/locked/position"


def _all_ok(rows: Sequence[CoverageRow]) -> bool:
    return bool(rows) and all(r.status in _OK for r in rows)


def completeness(cfg: AppConfig, coverage: Iterable[CoverageRow]) -> tuple[bool, list[str]]:
    """(complete, missing groups) for the coverage rows of ONE run (section 5.9 table).

    Missing row = not ok. Every row of a required (endpoint, scope) must be ok/empty, because
    paged requests produce one coverage row per page.
    SPEC-002 ambiguity: the futures account endpoint has a v3 -> v2 fallback (section 5.12.1), so
    that requirement is satisfied by ANY ok/empty `/fapi/v*/account` row.
    SPEC-002 ambiguity: coverage rows carry no `discovered` flag, so the per-token requirement is
    derived from the configured tokens (scope `<network>:<wallet>:<token address>`); balanceOf rows
    of discovered tokens are therefore never required.
    """
    cov = list(coverage)
    missing: list[str] = []

    def by(endpoint: str, scope: str | None = None) -> list[CoverageRow]:
        return [r for r in cov if r.endpoint == endpoint and (scope is None or r.scope == scope)]

    if not _all_ok(by(EP_TICKER)):
        missing.append("prices")
    if cfg.binance.enabled:
        if not (_all_ok(by(EP_SPOT)) and _all_ok(by(EP_FUNDING))):
            missing.append("binance core")
        if cfg.binance.earn_enabled and not (_all_ok(by(EP_EARN_FLEX_POS))
                                             and _all_ok(by(EP_EARN_LOCKED_POS))):
            missing.append("binance earn")
        if cfg.binance.futures_enabled:
            if cfg.binance.portfolio_margin:
                if not _all_ok(by(EP_PAPI_UM_POSITIONS)):
                    missing.append("binance futures")
            else:
                fut = [r for r in cov if _FAPI_ACCOUNT.match(r.endpoint)]
                if not any(r.status in _OK for r in fut):
                    missing.append("binance futures")
    for w in cfg.wallets:
        for n in w.networks:
            net = cfg.networks.get(n)
            if net is None:
                continue
            prefix = f"{n}:{w.label}"
            group_ok = _all_ok(by("rpc:eth_getBalance", prefix))
            for tok in net.tokens:
                group_ok &= _all_ok(by("rpc:erc20_balanceOf", f"{prefix}:{tok.address.lower()}"))
            for lp in net.lp_managers:
                group_ok &= _all_ok(by("rpc:lp_enumerate", f"{prefix}:{lp.protocol}"))
            pos = [r for r in cov if r.endpoint == "rpc:lp_position" and r.scope.startswith(prefix + ":")]
            group_ok &= all(r.status in _OK for r in pos)
            if not group_ok:
                missing.append(f"{w.label}@{n}")
    return (not missing, missing)


def snapshot_ts(balances: Sequence[BalanceRow], coverage: Sequence[CoverageRow]) -> int | None:
    if balances:
        return max(b.ts_fetched for b in balances)
    ts = [c.ts_fetched for c in coverage if c.kind == CoverageKind.BALANCE.value]
    return max(ts) if ts else None


def build_snapshot(cfg: AppConfig, run_id: str, balances: Sequence[BalanceRow],
                   coverage: Sequence[CoverageRow], prices: Iterable[PriceQuote]
                   ) -> list[HoldingSnapshotRow]:
    """One HoldingSnapshotRow per BalanceRow of `run_id`. `balances`/`coverage` may contain other
    runs; they are filtered here. Returns [] when the run has no BalanceRow (no snapshot can be
    represented without rows)."""
    bal = [b for b in balances if b.run_id == run_id]
    cov = [c for c in coverage if c.run_id == run_id]
    if not bal:
        return []
    ts = snapshot_ts(bal, cov)
    assert ts is not None
    complete, _ = completeness(cfg, cov)
    book = build_price_book(prices, cfg.pricing, run_id)
    out: list[HoldingSnapshotRow] = []
    for b in bal:
        pv = price_holding(book, b.price_symbol, b.labels)
        labels = set(b.labels) | set(pv.labels)
        if not complete:
            labels.add(Label.PARTIAL_SNAPSHOT.value)
        value = None if pv.price_usd is None else b.quantity * pv.price_usd
        out.append(HoldingSnapshotRow(
            run_id=run_id, ts_snapshot=ts, snapshot_complete=complete, venue=b.venue,
            account=b.account, network=b.network, wallet_label=b.wallet_label, address=b.address,
            asset=b.asset, asset_id=b.asset_id, asset_kind=b.asset_kind,
            asset_class=asset_class(b.price_symbol, pv.price_usd is not None, cfg.pricing),
            price_symbol=b.price_symbol, quantity=b.quantity, quantity_dec=b.quantity_dec,
            price_usd=pv.price_usd, value_usd=value, price_source=pv.source,
            position_ref=b.position_ref, labels=tuple(sorted(labels)),
        ))
    out.sort(key=lambda r: (r.account, r.asset_id, r.asset_kind, r.position_ref or ""))
    return out


# ------------------------------------------------------------------ account display (section 5.5)
_BINANCE_NAMES = {
    "binance:spot": "Binance Spot",
    "binance:funding": "Binance Funding",
    "binance:earn_flex": "Binance Earn Flexible",
    "binance:earn_locked": "Binance Earn Locked",
    "binance:usdm": "Binance USD\u24c8-M Futures",
}


def location_name(account: str) -> str:
    """Display name of an account id (section 5.5 'Location display')."""
    if account in _BINANCE_NAMES:
        return _BINANCE_NAMES[account]
    parts = account.split(":")
    if parts[0] == "web3" and len(parts) == 4 and parts[3] == "lp":
        return f"{parts[1]} · {parts[2]} · LP"
    if parts[0] == "web3" and len(parts) == 3:
        return f"{parts[1]} · {parts[2]}"
    return account


def location_key(account: str) -> tuple[str, str]:
    """(key, label) for the allocation `by_location` view: Binance account, or `web3:<network>`."""
    parts = account.split(":")
    if parts[0] == "web3" and len(parts) >= 2:
        return f"web3:{parts[1]}", parts[1]
    return account, location_name(account)
