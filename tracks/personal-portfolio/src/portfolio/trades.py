"""Trades and Transactions: ledger -> derived tables -> TradesView, plus CSV/Parquet export
(SPEC-003 sections 5 WP-G and 6). Orchestration only; the maths lives in portfolio.metrics.*.

Pure except `write_exports` and `build_for_paths`, which read / write under the data root.
"""
from __future__ import annotations

import csv
import dataclasses
import io
import os
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

from portfolio.mask import mask_hex, mask_text
from portfolio.metrics import activity as activity_mod
from portfolio.metrics import costs as costs_mod
from portfolio.metrics import dual as dual_mod
from portfolio.metrics import fills as fills_mod
from portfolio.metrics import match as match_mod
from portfolio.metrics import realized as realized_mod
from portfolio.metrics._ledger import PriceFn, first_non_null, group_legs
from portfolio.model import SourceCompleteness, TradesView, TransferRow, empty_trades_view
from portfolio.types import CoverageKind, CoverageRow, CoverageStatus, DciPositionRow, LedgerLeg

_STATUS_RANK = {"error": 5, "unsupported": 4, "truncated": 3, "skipped": 2, "ok": 1, "empty": 0}
_BAD_WINDOW = {"truncated", "error", "unsupported", "skipped"}
CSV_PREFIX = "trades_"

NOTES = (
    "Realised results are on the ANALYTICS_BASIS (SPEC-001 6.10): FIFO lots in USD from execution "
    "price or the price table. Not a tax figure.",
    "Assets without a price are excluded from the FIFO result and counted, never valued by guess.",
    "Sales with no lot behind them (history before the first collected event) are listed as "
    "uncovered quantity and carry no result.",
    "Fee legs are costs and do not consume lots; see Costs.",
)


@dataclass(frozen=True)
class Derived:
    """Full (uncapped) derived tables."""
    ledger_rows: int
    activity: list[activity_mod.ActivityRow]
    fills: list[fills_mod.Fill]
    fill_totals: list[fills_mod.SymbolTotal]
    transfers: list[TransferRow]
    unmatched: list[TransferRow]
    costs: costs_mod.CostsResult
    realized: realized_mod.RealizedResult
    completeness: list[SourceCompleteness]
    dual: list[dual_mod.DualPosition] = dataclasses.field(default_factory=list)


# ------------------------------------------------------------------ completeness
def completeness(ledger: Sequence[LedgerLeg], coverage: Sequence[CoverageRow]) -> list[SourceCompleteness]:
    first: dict[str, int] = {}
    last: dict[str, int] = {}
    groups: dict[str, set[str]] = {}
    partial_label: set[str] = set()
    for g in ledger:
        s = g.source
        first[s] = min(first.get(s, g.ts_event), g.ts_event)
        last[s] = max(last.get(s, g.ts_event), g.ts_event)
        groups.setdefault(s, set()).add(g.event_group_id)
        if "PARTIAL_HISTORY" in g.labels:
            partial_label.add(s)
    # one row per (source, endpoint, scope, window); the latest run wins
    latest: dict[tuple, CoverageRow] = {}
    for c in coverage:
        if c.kind != CoverageKind.HISTORY.value:
            continue
        k = (c.source, c.endpoint, c.scope, c.ts_window_start, c.ts_window_end)
        if k not in latest or c.run_id >= latest[k].run_id:
            latest[k] = c
    by_src: dict[str, list[CoverageRow]] = {}
    for c in latest.values():
        by_src.setdefault(c.source, []).append(c)
    out: list[SourceCompleteness] = []
    for s in sorted(set(first) | set(by_src)):
        cs = by_src.get(s, [])
        n = {st.value: 0 for st in CoverageStatus}
        for c in cs:
            n[c.status] = n.get(c.status, 0) + 1
        worst = max((c.status for c in cs), key=lambda st: _STATUS_RANK.get(st, 1), default="no_coverage")
        windowed = [c for c in cs if c.ts_window_start is not None]
        earliest = min(windowed, key=lambda c: (c.ts_window_start, c.endpoint, c.scope), default=None)
        partial = s in partial_label or (earliest is not None and earliest.status in _BAD_WINDOW)
        out.append(SourceCompleteness(
            s, first.get(s), last.get(s), len(groups.get(s, ())), n["ok"], n["empty"], n["truncated"],
            n["error"], n["unsupported"], n["skipped"], worst, partial))
    return out


# ------------------------------------------------------------------ transfers
def _kind(m: match_mod.Movement) -> str:
    if m.leg.venue == "web3":
        return "onchain_in" if m.quantity > 0 else "onchain_out"
    return "deposit" if m.quantity > 0 else "withdrawal"


def _transfer_rows(res: match_mod.MatchResult) -> tuple[list[TransferRow], list[TransferRow]]:
    rows: list[TransferRow] = []
    for p in res.pairs:
        rows.append(TransferRow(
            min(p.out_leg.ts_event, p.in_leg.ts_event), "internal", p.out_leg.asset, p.amount_out,
            p.amount_in, p.out_leg.account, p.in_leg.account,
            first_non_null((p.in_leg.network, p.out_leg.network)),
            first_non_null((p.out_leg.tx_hash, p.in_leg.tx_hash)), p.internal_match_id, p.method, p.flags))
    unmatched_ids = {m.leg.ledger_id for m in res.unmatched}
    unmatched: list[TransferRow] = []
    paired = {x for p in res.pairs for x in (p.out_leg.ledger_id, p.in_leg.ledger_id)}
    for m in res.movements:
        if m.leg.ledger_id in paired:
            continue
        g = m.leg
        un = g.ledger_id in unmatched_ids
        flags = tuple(sorted(set(g.labels) | ({match_mod.UNMATCHED} if un else set())))
        out = m.outgoing
        row = TransferRow(g.ts_event, _kind(m), g.asset, abs(m.quantity) if out else None,
                          None if out else m.quantity, g.account if out else g.counterparty,
                          g.counterparty if out else g.account, g.network, g.tx_hash, None, None, flags)
        rows.append(row)
        if un:
            unmatched.append(row)
    key = lambda r: (-r.ts_ms, r.kind, r.asset, r.tx_hash or "")     # noqa: E731
    rows.sort(key=key)
    unmatched.sort(key=key)
    return rows, unmatched


# ------------------------------------------------------------------ derive
def derive(ledger: Sequence[LedgerLeg], coverage: Sequence[CoverageRow], price_fn: PriceFn, *,
           numeraire: Sequence[str] = realized_mod.DEFAULT_NUMERAIRE,
           time_tolerance_ms: int = match_mod.DEFAULT_TIME_TOLERANCE_MS,
           amount_tolerance: Decimal = match_mod.DEFAULT_AMOUNT_TOLERANCE,
           dci_positions: Sequence[DciPositionRow] = ()) -> Derived:
    res = match_mod.match_internal(ledger, time_tolerance_ms=time_tolerance_ms,
                                   amount_tolerance=amount_tolerance)
    transfers, unmatched = _transfer_rows(res)
    unmatched_groups = {m.leg.event_group_id for m in res.unmatched}
    groups = group_legs(ledger)
    fills = fills_mod.build_fills(ledger, groups=groups)
    return Derived(
        ledger_rows=len(ledger),
        activity=activity_mod.build_activity(ledger, internal_ids=res.internal_ids,
                                             unmatched_groups=unmatched_groups, groups=groups),
        fills=fills, fill_totals=fills_mod.totals_by_symbol(fills), transfers=transfers,
        unmatched=unmatched, costs=costs_mod.build_costs(ledger, fills, price_fn, groups=groups),
        realized=realized_mod.build_realized(ledger, price_fn, numeraire=numeraire, groups=groups),
        completeness=completeness(ledger, coverage), dual=dual_mod.build_positions(dci_positions))


# ------------------------------------------------------------------ view
_FIELD_NAMES: dict[type, tuple[str, ...]] = {}


def _names(t: type) -> tuple[str, ...]:
    if t not in _FIELD_NAMES:
        _FIELD_NAMES[t] = tuple(f.name for f in dataclasses.fields(t))
    return _FIELD_NAMES[t]


def _mask_row(row: Any, tx_fields: Sequence[str] = ()) -> Any:
    """mask_text over every str / tuple-of-str field; tx hashes with the hash rule."""
    changes: dict[str, Any] = {}
    for name in _names(type(row)):
        v = getattr(row, name)
        if v is None or isinstance(v, (int, Decimal)):
            continue
        if isinstance(v, str):
            m = mask_hex(v) if name in tx_fields else mask_text(v)
            if m != v:
                changes[name] = m
        elif isinstance(v, tuple) and v:
            if name == "legs":
                m2 = tuple((mask_text(a), q, r) for a, q, r in v)
            elif isinstance(v[0], str):
                m2 = tuple(mask_text(x) for x in v)
            else:
                continue
            if m2 != v:
                changes[name] = m2
    return dataclasses.replace(row, **changes) if changes else row


def make_view(d: Derived, *, embed_limit: int, page_size: int, mask: bool, is_sample: bool,
              csv_hint: str) -> TradesView:
    if d.ledger_rows == 0:
        return empty_trades_view(masked=mask, is_sample=is_sample, embed_limit=embed_limit,
                                 page_size=page_size)
    n = max(0, embed_limit)

    def cap(rows: Sequence[Any], tx: Sequence[str] = ("tx_hash",)) -> tuple[Any, ...]:
        sel = rows[:n]
        return tuple(_mask_row(r, tx) for r in sel) if mask else tuple(sel)

    def agg(rows: Sequence[Any]) -> tuple[Any, ...]:
        return tuple(_mask_row(r) for r in rows) if mask else tuple(rows)

    r = d.realized
    return TradesView(
        has_data=True, is_sample=is_sample, masked=mask, embed_limit=n, page_size=page_size,
        csv_hint=csv_hint, completeness=tuple(d.completeness),
        partial_history=any(c.partial_history for c in d.completeness),
        activity=cap(d.activity), activity_total=len(d.activity),
        fills=cap(d.fills, ()), fills_total=len(d.fills), fill_totals=agg(d.fill_totals),
        transfers=cap(d.transfers), transfers_total=len(d.transfers),
        unmatched=cap(d.unmatched), unmatched_total=len(d.unmatched),
        costs=agg(d.costs.rows), cost_shares=tuple(d.costs.shares), realized=agg(r.rows),
        disposals=cap(r.disposals, ()), disposals_total=len(r.disposals), spot_total_usd=r.spot_total_usd,
        unpriced_assets=tuple(mask_text(a) if mask else a for a in r.unpriced_assets),
        unpriced_legs=r.unpriced_legs,
        uncovered=tuple((mask_text(a) if mask else a, q) for a, q in r.uncovered), notes=NOTES,
        dual=cap(d.dual, ()), dual_total=len(d.dual), dual_totals=agg(dual_mod.totals(d.dual)))


# ------------------------------------------------------------------ export (CSV + Parquet)
def _cell(v: Any) -> Any:
    if v is None:
        return ""
    if isinstance(v, Decimal):
        return format(v, "f")
    if isinstance(v, bool):
        return str(v)
    if isinstance(v, (int, str)):
        return v
    if isinstance(v, tuple):
        if v and isinstance(v[0], tuple):
            return ";".join(":".join(str(_cell(x)) for x in t) for t in v)
        return ",".join(str(_cell(x)) for x in v)
    return str(v)


def _flat(rows: Sequence[Any], row_type: type) -> tuple[list[str], list[dict[str, Any]]]:
    names = [f.name for f in dataclasses.fields(row_type)]
    return names, [{k: _cell(getattr(r, k)) for k in names} for r in rows]


def _write_private(path: Path, data: bytes) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as fh:
        fh.write(data)
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def write_exports(d: Derived, reports_dir: Path) -> list[Path]:
    """Full derived tables as CSV and Parquet under `reports_dir` (unmasked, mode 0600: local data)."""
    import polars as pl

    tables: dict[str, tuple[Sequence[Any], type]] = {
        "activity": (d.activity, activity_mod.ActivityRow),
        "fills": (d.fills, fills_mod.Fill),
        "transfers": (d.transfers, TransferRow),
        "unmatched_internal": (d.unmatched, TransferRow),
        "dual_investment": (d.dual, dual_mod.DualPosition),
        "costs": (d.costs.rows, costs_mod.CostRow),
        "cost_share": (d.costs.shares, costs_mod.CostShare),
        "realized": (d.realized.rows, realized_mod.RealizedRow),
        "spot_disposals": (d.realized.disposals, realized_mod.SpotDisposal),
    }
    written: list[Path] = []
    for name, (rows, row_type) in tables.items():
        names, flat = _flat(rows, row_type)
        buf = io.StringIO(newline="")
        w = csv.DictWriter(buf, fieldnames=names, lineterminator="\n")
        w.writeheader()
        w.writerows(flat)
        p = reports_dir / f"{CSV_PREFIX}{name}.csv"
        _write_private(p, buf.getvalue().encode("utf-8"))
        written.append(p)
        pq = reports_dir / f"{CSV_PREFIX}{name}.parquet"
        if flat:
            df = pl.DataFrame({k: [r[k] for r in flat] for k in names}, strict=False)
            tmp = pq.with_name(pq.name + ".tmp")
            df.write_parquet(tmp)
            os.chmod(tmp, 0o600)
            os.replace(tmp, pq)
            written.append(pq)
        elif pq.exists():
            pq.unlink()
    return written


# ------------------------------------------------------------------ data-root entry point
def build_for_paths(cfg: Any, paths: Any, *, mask: bool | None = None) -> tuple[TradesView, Derived | None]:
    """Read the ledger from the normalized tables. No ledger -> an empty-state view and None.

    Any problem reading the optional tables yields the empty state: the rest of the dashboard
    must keep working without ledger data.
    """
    from portfolio import tables
    from portfolio.config import TradesSettings, load_trades_settings
    from portfolio.metrics import quality as quality_mod
    from portfolio.metrics.usdprice import book_price_fn
    from portfolio.pricing import build_price_book

    normalized = getattr(paths, "normalized", None)
    masked = cfg.general.mask_addresses if mask is None else mask
    settings = TradesSettings()
    if normalized is None or not tables.table_path(normalized, "ledger").exists():
        return empty_trades_view(masked=masked), None
    settings = load_trades_settings(paths)
    ledger = tables.read_table(normalized, "ledger")
    if not ledger:
        return empty_trades_view(masked=masked, embed_limit=settings.activity_embed_rows,
                                 page_size=settings.page_size), None
    coverage = tables.read_table(normalized, "coverage")
    prices = tables.read_table(normalized, "prices")
    dci = (tables.read_table(normalized, "dci_positions")       # absent in data built before this table existed
           if tables.table_path(normalized, "dci_positions").exists() else [])
    book = build_price_book(prices, cfg.pricing, quality_mod.latest_run_id(coverage) or "")
    fn = book_price_fn(book, cfg.pricing.stablecoins)
    d = derive(ledger, coverage, fn, numeraire=tuple(cfg.pricing.stablecoins),
               time_tolerance_ms=settings.match_time_tolerance_minutes * 60_000,
               amount_tolerance=Decimal(repr(settings.match_amount_tolerance)), dci_positions=dci)
    view = make_view(d, embed_limit=settings.activity_embed_rows, page_size=settings.page_size, mask=masked,
                     is_sample=False, csv_hint=f"{paths.reports}/{CSV_PREFIX}*.csv")
    return view, d
