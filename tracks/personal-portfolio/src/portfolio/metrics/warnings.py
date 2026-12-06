"""WarningItem rules (SPEC-002 section 5.10)."""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Sequence

from portfolio.types import (
    AppConfig, ContractCheck, CoverageRow, CoverageStatus, FreshnessItem, HoldingSnapshotRow, Label,
    LpView, PerpView, Severity, WarningItem,
)

_SEV_ORDER = {Severity.CRITICAL.value: 0, Severity.WARN.value: 1, Severity.INFO.value: 2}


def _usd(v: float | None) -> str:
    return "n/a" if v is None else f"${v:,.2f}"


def build_warnings(
    cfg: AppConfig, *,
    rows: Sequence[HoldingSnapshotRow],
    snapshot_exists: bool,
    snapshot_complete: bool,
    missing_groups: Sequence[str],
    latest_coverage: Sequence[CoverageRow],
    freshness: Sequence[FreshnessItem],
    lps: Sequence[LpView],
    perps: Sequence[PerpView],
    contract_checks: Sequence[ContractCheck],
    fmt_addr: Callable[[str], str] = lambda s: s,
) -> tuple[WarningItem, ...]:
    """`rows`/`latest_coverage`/`contract_checks`: latest snapshot/run only."""
    out: list[WarningItem] = []

    def add(sev: Severity, cat: str, title: str, detail: str, subject: str | None = None) -> None:
        out.append(WarningItem(sev.value, cat, title, detail, subject))

    if snapshot_exists and not snapshot_complete:
        add(Severity.CRITICAL, "PARTIAL_SNAPSHOT", "Latest snapshot is partial",
            "NAV may be understated; this snapshot is excluded from TWR. Missing or failed: "
            + (", ".join(missing_groups) or "unknown"))

    errors = [c for c in latest_coverage if c.status == CoverageStatus.ERROR.value]
    if errors:
        eps = sorted({f"{c.endpoint} {c.scope}".strip() for c in errors})
        add(Severity.WARN, "COVERAGE_ERROR", f"{len(errors)} request(s) failed",
            "; ".join(eps[:10]) + (" ..." if len(eps) > 10 else ""))

    seen_trunc: set[tuple[str, str]] = set()
    for c in sorted((c for c in latest_coverage if c.status == CoverageStatus.TRUNCATED.value),
                    key=lambda c: (c.endpoint, c.scope)):
        if (c.endpoint, c.scope) in seen_trunc:
            continue
        seen_trunc.add((c.endpoint, c.scope))
        add(Severity.WARN, "COVERAGE_TRUNCATED", f"History truncated for {c.endpoint} {c.scope}",
            "A page/size bound was hit; raise max_pages_per_window or shorten the window.",
            f"{c.endpoint} {c.scope}")

    for f in freshness:
        if f.stale and f.age_hours is not None:
            add(Severity.WARN, "STALE_DATA", f"{f.source} data is {f.age_hours:.0f} h old",
                f"Older than stale_after_hours ({cfg.general.stale_after_hours:g}).", f.source)

    unknown_seen: set[tuple[str, str]] = set()
    spam_seen: set[tuple[str, str]] = set()
    stock_seen: set[tuple[str, str]] = set()
    locked_seen: set[str] = set()
    for r in sorted(rows, key=lambda r: (r.account, r.asset, r.asset_id)):
        net = r.network or "-"
        k = (net, r.asset)
        lab = set(r.labels)
        if lab & {Label.UNKNOWN_TOKEN.value, Label.DISCOVERED.value} and k not in unknown_seen:
            unknown_seen.add(k)
            add(Severity.WARN, "UNKNOWN_TOKEN",
                f"Unknown token {r.asset} on {net}: do not interact (no approvals, swaps, or links)",
                "Not priced and excluded from NAV.", f"{net}:{r.asset}")
        if Label.SPAM.value in lab and k not in spam_seen:
            spam_seen.add(k)
            add(Severity.INFO, "SPAM", f"Spam token {r.asset} excluded",
                "Not priced and excluded from NAV.", f"{net}:{r.asset}")
        if Label.TOKENIZED_STOCK.value in lab and k not in stock_seen:
            stock_seen.add(k)
            add(Severity.INFO, "TOKENIZED_STOCK", f"{r.asset}: tokenized stock, unpriced",
                "No Binance market; excluded from NAV.", f"{net}:{r.asset}")
        if r.account == "binance:earn_locked" and r.asset not in locked_seen:
            locked_seen.add(r.asset)
            add(Severity.INFO, "LOCKED_EARN", f"{r.asset} locked in Simple Earn",
                "Locked positions cannot be redeemed early without conditions.", r.asset)

    priced = [r for r in rows if r.value_usd is not None]
    nav = sum(r.value_usd for r in priced if r.value_usd is not None)
    if nav > 0:
        by_asset: dict[str, float] = defaultdict(float)
        for r in priced:
            if r.price_symbol and r.value_usd is not None:
                by_asset[r.price_symbol.upper()] += r.value_usd
        for asset, v in sorted(by_asset.items()):
            share = v / nav
            if share > cfg.general.concentration_warn_share:
                add(Severity.WARN, "CONCENTRATION", f"{asset} is {share:.0%} of priced NAV",
                    f"Threshold {cfg.general.concentration_warn_share:.0%}.", asset)
        binance = sum(r.value_usd for r in priced if r.venue == "binance" and r.value_usd is not None)
        if binance / nav > cfg.general.custody_warn_share:
            add(Severity.INFO, "CUSTODY", f"{binance / nav:.0%} of priced NAV is on one exchange",
                "Exchange counterparty risk; Binance holds this share.")

    held_ids = {(r.network, r.asset_id) for r in rows if r.quantity != 0}
    proxy_seen: set[tuple[str, str]] = set()
    for cc in sorted(contract_checks, key=lambda c: (c.network, c.token)):
        if cc.result != "eip1967_proxy" or (cc.network, cc.token) in proxy_seen:
            continue
        net = cfg.networks.get(cc.network)
        if net is None:
            continue
        if (cc.network, f"evm:{net.chain_id}:{cc.token.lower()}") in held_ids:
            proxy_seen.add((cc.network, cc.token))
            sym = cc.symbol or fmt_addr(cc.token)
            add(Severity.WARN, "PROXY", f"{sym} on {cc.network} is an upgradeable proxy",
                "The contract owner may change token behavior.", f"{cc.network}:{sym}")
    add(Severity.INFO, "PROXY_NOT_ASSESSED",
        "Upgradeability of other token contracts was not assessed (only EIP-1967 slots probed)",
        "Other proxy patterns, owner privileges, and blacklists are not checked.")

    for lp in lps:
        if lp.in_range is False:
            add(Severity.WARN, "LP_OUT_OF_RANGE",
                f"{lp.pair} #{lp.token_id} out of range: earning no fees",
                f"{lp.protocol} on {lp.network}.", f"{lp.network}:{lp.token_id}")

    for p in perps:
        add(Severity.INFO, "FUTURES_EXPOSURE",
            f"Open futures: {p.symbol} notional {_usd(p.notional_usd)}",
            f"{p.side} {p.position_amt:g}; leverage {p.leverage if p.leverage is not None else 'n/a'}.",
            p.symbol)

    if cfg.binance.enabled:
        add(Severity.INFO, "FLOWS_INCOMPLETE",
            "Binance Pay, P2P, fiat, Convert and sub-account transfers are not collected",
            "Binance TWR is distorted if these products are used (SPEC-002 FM17).")

    if any(Label.USDT_USD_ASSUMED.value in r.labels for r in rows):
        add(Severity.INFO, "USDT_ASSUMPTION", "USDT valued at 1 USD (no USD market)",
            "A USDT depeg would be invisible in NAV (SPEC-002 D4, FM11).")

    out.sort(key=lambda w: (_SEV_ORDER[w.severity], w.category, w.subject or "", w.title))
    return tuple(out)
