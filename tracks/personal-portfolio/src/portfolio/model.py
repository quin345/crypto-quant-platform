"""`build_dashboard_model`: normalized tables + snapshots -> DashboardModel (SPEC-002 section 5.11)."""
from __future__ import annotations

import dataclasses
from collections import defaultdict
from collections.abc import Sequence
from decimal import Decimal
from typing import Any

from portfolio import tables
from portfolio.mask import mask_address, mask_hex, mask_text
from portfolio.metrics import idle as idle_mod
from portfolio.metrics.activity import ActivityRow
from portfolio.metrics.costs import CostRow, CostShare
from portfolio.metrics.dual import DualPosition, DualTotal
from portfolio.metrics.fills import Fill, SymbolTotal
from portfolio.metrics.realized import RealizedRow, SpotDisposal
from portfolio.metrics import income as income_mod
from portfolio.metrics import nav as nav_mod
from portfolio.metrics import quality as quality_mod
from portfolio.metrics import warnings as warnings_mod
from portfolio.metrics.flows import Flow, extract_flows
from portfolio.pricing import PriceBook, build_price_book
from portfolio.snapshot import completeness, location_key, location_name
from portfolio.types import (
    CONTRACT_VERSION, AllocationSlice, AllocationView, AppConfig, AssetClass, AssetKind,
    DashboardModel, DataQualityView, FlowMonth, FlowsView, FlowView, HeaderView, HoldingSnapshotRow,
    HoldingsView, HoldingView, Label, LpPositionRow, LpView, NoDataError, Paths, PerpPositionRow,
    PerpView, Perimeter, Severity, Venue,
)

TITLE = "Portfolio Dashboard"
OTHER_KEY = "other"

_FLOW_NOTES = (
    "Flows are valued at the UTC daily close of the flow day.",
    "Pending (NOT_FINAL) flows are listed but excluded from monthly totals and from TWR.",
    "Binance Pay, P2P, fiat, Convert and sub-account transfers are not collected.",
    "On-chain external flows are not collected.",
)


# ------------------------------------------------------------------ helpers
def _deep_mask(o: Any) -> Any:
    if isinstance(o, str):
        return mask_text(o)
    if isinstance(o, tuple):
        return tuple(_deep_mask(x) for x in o)
    if isinstance(o, list):
        return [_deep_mask(x) for x in o]
    if isinstance(o, dict):
        return {(mask_text(k) if isinstance(k, str) else k): _deep_mask(v) for k, v in o.items()}
    if dataclasses.is_dataclass(o) and not isinstance(o, type):
        return type(o)(**{f.name: _deep_mask(getattr(o, f.name)) for f in dataclasses.fields(o)})
    return o


def _int_or(s: str) -> tuple[int, str]:
    return (int(s), s) if s.isdigit() else (-1, s)


def _slice(key: str, label: str, value: float, nav: float) -> AllocationSlice:
    return AllocationSlice(key, label, value, value / nav if nav > 0 else 0.0)


def _allocation(rows: Sequence[HoldingSnapshotRow], nav: float, top_n: int,
                binance_in_scope: bool = True) -> AllocationView:
    priced = [r for r in rows if r.value_usd is not None]
    loc: dict[str, tuple[str, float]] = {}
    asset: dict[str, float] = defaultdict(float)
    cls: dict[str, float] = defaultdict(float)
    binance = 0.0
    for r in priced:
        v = r.value_usd or 0.0
        k, label = location_key(r.account)
        loc[k] = (label, loc.get(k, (label, 0.0))[1] + v)
        asset[(r.price_symbol or r.asset).upper()] += v
        cls[r.asset_class] += v
        if r.venue == Venue.BINANCE.value:
            binance += v
    by_location = tuple(_slice(k, lb, v, nav) for k, (lb, v) in
                        sorted(loc.items(), key=lambda kv: (-kv[1][1], kv[0])))
    ranked = sorted(asset.items(), key=lambda kv: (-kv[1], kv[0]))
    top, rest = ranked[:top_n], ranked[top_n:]
    by_asset = [_slice(k, k, v, nav) for k, v in top]
    if rest:
        by_asset.append(_slice(OTHER_KEY, "Other", sum(v for _k, v in rest), nav))
    by_class = tuple(_slice(c, c, cls.get(c, 0.0), nav)
                     for c in (AssetClass.STABLECOIN.value, AssetClass.VOLATILE.value))
    return AllocationView(
        by_location=by_location, by_asset=tuple(by_asset), by_class=by_class,
        unpriced_count=sum(1 for r in rows if r.value_usd is None),
        custody_share=binance / nav if (nav > 0 and binance_in_scope) else None)


def _lp_side_value(rows: list[HoldingSnapshotRow], token: str, amount: float | None) -> float | None:
    """Value of one LP side: its snapshot row if present, else 0.0 for a zero quantity (a zero side
    counts as priced), else None."""
    for r in rows:
        if r.asset_id.rsplit(":", 1)[-1] == token.lower():
            return r.value_usd
    return 0.0 if amount is not None and amount == 0 else None


def _lp_views(cfg: AppConfig, lps: Sequence[LpPositionRow], rows: Sequence[HoldingSnapshotRow],
              wallet_display) -> tuple[LpView, ...]:
    idx: dict[tuple[str, str, str], list[HoldingSnapshotRow]] = defaultdict(list)
    for r in rows:
        if r.position_ref:
            idx[(r.account, r.position_ref, r.asset_kind)].append(r)
    out: list[LpView] = []
    for p in sorted((p for p in lps if Label.LP_CLOSED.value not in p.labels),
                    key=lambda p: (p.network, p.wallet_label, p.protocol, _int_or(p.token_id))):
        key = (f"web3:{p.network}:{p.wallet_label}:lp", f"{p.protocol}:{p.token_id}")
        und = idx.get((*key, AssetKind.LP_UNDERLYING.value), [])
        fee = idx.get((*key, AssetKind.LP_FEES.value), [])
        v0, v1 = _lp_side_value(und, p.token0, p.amount0), _lp_side_value(und, p.token1, p.amount1)
        value = v0 + v1 if v0 is not None and v1 is not None else None
        f0, f1 = _lp_side_value(fee, p.token0, p.fees0), _lp_side_value(fee, p.token1, p.fees1)
        fees_value = f0 + f1 if f0 is not None and f1 is not None else None
        out.append(LpView(
            network=p.network, protocol=p.protocol,
            wallet_display=wallet_display(p.wallet_label, p.address), token_id=p.token_id,
            pair=f"{p.symbol0}/{p.symbol1}", fee_tier_pct=p.fee / 10000, tick_lower=p.tick_lower,
            tick_upper=p.tick_upper, tick_current=p.tick_current, price_lower=p.price_lower,
            price_upper=p.price_upper, price_current_info=p.price_current,
            price_unit=f"{p.symbol1} per {p.symbol0}", in_range=p.in_range, symbol0=p.symbol0,
            symbol1=p.symbol1, amount0=p.amount0, amount1=p.amount1, value_usd=value,
            fees0=p.fees0, fees1=p.fees1, fees_value_usd=fees_value, fees_method=p.fees_method,
            labels=tuple(sorted(set(p.labels)))))
    return tuple(out)


def _perp_views(perps: Sequence[PerpPositionRow], book: PriceBook) -> tuple[PerpView, ...]:
    out = []
    for p in sorted(perps, key=lambda p: (p.symbol, p.position_side)):
        if p.position_amt == 0:
            continue
        px = book.price(p.margin_asset or "USDT").price_usd
        out.append(PerpView(
            symbol=p.symbol, side="LONG" if p.position_amt > 0 else "SHORT",
            position_amt=p.position_amt, entry_price=p.entry_price, mark_price=p.mark_price,
            notional_usd=None if px is None or p.notional is None else abs(p.notional) * px,
            unrealized_pnl_usd=None if px is None or p.unrealized_pnl is None else p.unrealized_pnl * px,
            leverage=p.leverage, liquidation_price=p.liquidation_price))
    return tuple(out)


def _flows_view(flows: Sequence[Flow], mask: bool) -> FlowsView:
    rows = tuple(FlowView(
        ts_ms=f.ts_event, kind=f.kind, asset=f.asset, quantity=f.quantity, value_usd=f.value_usd,
        fee_quantity=f.fee_quantity, network=f.network, status=f.status,
        tx_display=None if f.tx_hash is None else (mask_hex(f.tx_hash) if mask else f.tx_hash),
        labels=f.labels) for f in sorted(flows, key=lambda f: (-f.ts_event, f.event_group_id)))
    from portfolio.timeutil import month_key
    dep: dict[str, float] = defaultdict(float)
    wdr: dict[str, float] = defaultdict(float)
    unp: dict[str, int] = defaultdict(int)
    months: set[str] = set()
    for f in flows:
        if not f.final:
            continue
        m = month_key(f.ts_event)
        months.add(m)
        if f.value_usd is None:
            unp[m] += 1
        elif f.kind == "deposit":
            dep[m] += f.value_usd
        else:
            wdr[m] += f.value_usd
    monthly = tuple(FlowMonth(m, dep[m], wdr[m], dep[m] + wdr[m], unp[m]) for m in sorted(months))
    return FlowsView(rows=rows, monthly=monthly, notes=_FLOW_NOTES)


# ------------------------------------------------------------------ main
def build_dashboard_model(cfg: AppConfig, paths: Paths, *, now_ms: int) -> DashboardModel:
    if not tables.table_path(paths.normalized, "coverage").exists():
        raise NoDataError("no normalized data found; run `collect` and `build` first")
    mask = cfg.general.mask_addresses
    coverage = tables.read_table(paths.normalized, "coverage")
    ledger = tables.read_table(paths.normalized, "ledger")
    lp_rows = tables.read_table(paths.normalized, "lp_positions")
    perp_rows = tables.read_table(paths.normalized, "perp_positions")
    prices = tables.read_table(paths.normalized, "prices")
    rates = tables.read_table(paths.normalized, "earn_rates")
    checks = tables.read_table(paths.normalized, "contract_checks")
    issues = tables.read_table(paths.normalized, "normalize_issues")
    snapshots = tables.read_snapshots(paths.snapshots)

    index = nav_mod.snapshot_index(snapshots)
    latest_run = quality_mod.latest_run_id(coverage)
    snap = index[-1] if index else None
    snap_run = snap[1] if snap else latest_run
    rows: Sequence[HoldingSnapshotRow] = snap[3] if snap else ()
    snap_complete = snap[2] if snap else False
    snap_ts = snap[0] if snap else None

    book = build_price_book(prices, cfg.pricing, snap_run or "")

    def addr(a: str) -> str:
        return mask_address(a) if mask else a

    def wallet_display(label: str | None, address: str | None) -> str | None:
        if label is None:
            return None
        return label if address is None else f"{label} ({addr(address)})"

    # ---- NAV, holdings, allocation
    nav, _unp = nav_mod.nav_of(rows, Perimeter.PORTFOLIO.value)
    nav_usd: float | None = nav if snap else None
    alloc = _allocation(rows, nav, cfg.general.top_assets_in_chart, cfg.binance.enabled)

    def hv(r: HoldingSnapshotRow) -> HoldingView:
        return HoldingView(
            location=location_name(r.account), venue=r.venue, network=r.network, account=r.account,
            wallet_display=wallet_display(r.wallet_label, r.address), asset=r.asset,
            asset_kind=r.asset_kind, asset_class=r.asset_class, quantity=r.quantity,
            price_usd=r.price_usd, value_usd=r.value_usd,
            share=None if r.value_usd is None or nav <= 0 else r.value_usd / nav,
            price_source=r.price_source, labels=r.labels)

    dust = cfg.general.dust_usd
    priced_v: list[HoldingView] = []
    dust_n, dust_val = 0, 0.0
    unpriced_v: list[HoldingView] = []
    for r in rows:
        if r.value_usd is None:
            unpriced_v.append(hv(r))
        elif dust > 0 and 0 < abs(r.value_usd) < dust:
            dust_n += 1
            dust_val += r.value_usd
        else:
            priced_v.append(hv(r))
    priced_v.sort(key=lambda h: (-(h.value_usd or 0.0), h.location, h.asset))
    unpriced_v.sort(key=lambda h: (h.location, h.asset))
    holdings = HoldingsView(tuple(priced_v), tuple(unpriced_v), dust_n, dust_val)

    # ---- positions
    lps = _lp_views(cfg, [p for p in lp_rows if p.run_id == snap_run], rows, wallet_display)
    perps = _perp_views([p for p in perp_rows if p.run_id == snap_run], book)

    # ---- ledger-based metrics
    flows = extract_flows(ledger, book)
    income = income_mod.build_income(ledger, book, cfg.binance.history_lookback_days)
    flows_view = _flows_view(flows, mask)
    idle = idle_mod.build_idle(rows, [r for r in rates if r.run_id == snap_run])
    performance = nav_mod.compute_performance(cfg, snapshots, flows, coverage)

    # ---- quality
    run_cov = [c for c in coverage if c.run_id == latest_run]
    snap_cov = [c for c in coverage if c.run_id == snap_run]
    _complete, missing = completeness(cfg, snap_cov) if snap else (False, [])
    fresh = quality_mod.freshness(cfg, coverage, now_ms)
    warns = warnings_mod.build_warnings(
        cfg, rows=rows, snapshot_exists=snap is not None, snapshot_complete=snap_complete,
        missing_groups=missing, latest_coverage=run_cov, freshness=fresh, lps=lps, perps=perps,
        contract_checks=[c for c in checks if c.run_id == snap_run], fmt_addr=addr)
    counts = quality_mod.build_counts(
        coverage=coverage, run_id=latest_run, rows=rows, ledger=ledger, issues=issues,
        snapshot_complete_flags=[t[2] for t in index],
        lps=[p for p in lp_rows if p.run_id == snap_run])
    assumptions = quality_mod.build_assumptions(
        usdt_assumed=any(Label.USDT_USD_ASSUMED.value in r.labels for r in rows),
        has_wallets=bool(cfg.wallets), has_idle=bool(idle.rows), has_lps=bool(lps),
        has_futures=bool(perps) or any(r.account == "binance:usdm" for r in rows))
    normalizer_version = None
    if ledger:
        normalizer_version = max(ledger, key=lambda g: (g.ts_ingested, g.normalizer_version)
                                 ).normalizer_version
    elif coverage:
        # Coverage rows are produced only by the normalizer (written last by run_build); with no
        # ledger rows (e.g. Binance disabled) the version is not carried by any row, so report the
        # code constant of the normalizer that built the tables.
        from portfolio.normalize.common import NORMALIZER_VERSION
        normalizer_version = NORMALIZER_VERSION
    quality = DataQualityView(
        coverage=quality_mod.coverage_views(cfg, coverage),
        errors=quality_mod.error_views(coverage, latest_run), counts=counts,
        assumptions=assumptions, normalizer_version=normalizer_version)

    header = HeaderView(
        title=TITLE, generated_ms=now_ms, as_of_ms=snap_ts, run_id=snap[1] if snap else None,
        nav_usd=nav_usd, nav_complete=snap_complete,
        priced_count=sum(1 for r in rows if r.value_usd is not None),
        unpriced_count=sum(1 for r in rows if r.value_usd is None),
        warning_counts={s.value: sum(1 for w in warns if w.severity == s.value) for s in Severity},
        freshness=fresh, is_sample=False, masked=mask, contract_version=CONTRACT_VERSION)

    model = DashboardModel(
        header=header, allocation=alloc, holdings=holdings, perps=perps, lps=lps, income=income,
        flows=flows_view, idle=idle, performance=performance, warnings=warns, quality=quality)
    # Backstop for AC5: any 0x+40hex address / 0x+64hex hash embedded in any string is masked.
    return _deep_mask(model) if mask else model


# ------------------------------------------------------------------ SPEC-003 WP-G (additive)
# Trades and Transactions view. These dataclasses are additive: DashboardModel and the SPEC-002 row
# types are unchanged, and the view is passed to `render_dashboard` next to the model.
@dataclasses.dataclass(frozen=True)
class SourceCompleteness:
    source: str
    first_event_ms: int | None
    last_event_ms: int | None
    events: int                         # event groups in the ledger
    windows_ok: int
    windows_empty: int
    windows_truncated: int
    windows_error: int
    windows_unsupported: int
    windows_skipped: int
    status: str                         # worst coverage status, "no_coverage" if none recorded
    partial_history: bool


@dataclasses.dataclass(frozen=True)
class TransferRow:
    ts_ms: int
    kind: str                           # internal | deposit | withdrawal | onchain_in | onchain_out
    asset: str
    amount_out: Decimal | None          # magnitude leaving the source place
    amount_in: Decimal | None           # magnitude arriving
    from_place: str | None
    to_place: str | None
    network: str | None
    tx_hash: str | None
    internal_match_id: str | None
    method: str | None                  # TX_HASH | TIME_AMOUNT | None
    flags: tuple[str, ...]


@dataclasses.dataclass(frozen=True)
class TradesView:
    has_data: bool
    is_sample: bool
    masked: bool
    embed_limit: int
    page_size: int
    csv_hint: str                       # where the full tables are written
    completeness: tuple[SourceCompleteness, ...]
    partial_history: bool
    activity: tuple[ActivityRow, ...]   # newest `embed_limit` rows
    activity_total: int
    fills: tuple[Fill, ...]
    fills_total: int
    fill_totals: tuple[SymbolTotal, ...]            # aggregate over ALL fills
    transfers: tuple[TransferRow, ...]
    transfers_total: int
    unmatched: tuple[TransferRow, ...]
    unmatched_total: int
    costs: tuple[CostRow, ...]                      # aggregate, never capped
    cost_shares: tuple[CostShare, ...]
    realized: tuple[RealizedRow, ...]               # aggregate, never capped
    disposals: tuple[SpotDisposal, ...]
    disposals_total: int
    spot_total_usd: Decimal
    unpriced_assets: tuple[str, ...]
    unpriced_legs: int
    uncovered: tuple[tuple[str, Decimal], ...]
    notes: tuple[str, ...]
    dual: tuple[DualPosition, ...] = ()
    dual_total: int = 0
    dual_totals: tuple[DualTotal, ...] = ()         # aggregate over ALL positions, per invest coin


def empty_trades_view(*, masked: bool = True, is_sample: bool = False, embed_limit: int = 5000,
                      page_size: int = 50) -> TradesView:
    return TradesView(
        has_data=False, is_sample=is_sample, masked=masked, embed_limit=embed_limit, page_size=page_size,
        csv_hint="", completeness=(), partial_history=False, activity=(), activity_total=0, fills=(),
        fills_total=0, fill_totals=(), transfers=(), transfers_total=0, unmatched=(), unmatched_total=0,
        costs=(), cost_shares=(), realized=(), disposals=(), disposals_total=0, spot_total_usd=Decimal(0),
        unpriced_assets=(), unpriced_legs=0, uncovered=(), notes=())
