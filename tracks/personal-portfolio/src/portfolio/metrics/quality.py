"""Coverage -> CoverageView, gaps, counts, freshness, assumptions (SPEC-002 section 5.11)."""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Sequence

from portfolio.metrics.nav import merge_intervals
from portfolio.snapshot import EP_TICKER
from portfolio.timeutil import run_id_to_ms
from portfolio.types import (
    AppConfig, CoverageKind, CoverageRow, CoverageStatus, CoverageView, ErrorView, FreshnessItem,
    GapReason, GapView, HoldingSnapshotRow, Label, LpPositionRow, NormalizeIssue, LedgerLeg,
)

DAY_MS = 86_400_000
_OK = (CoverageStatus.OK.value, CoverageStatus.EMPTY.value)
# worst first
_SEVERITY = [CoverageStatus.ERROR.value, CoverageStatus.UNSUPPORTED.value,
             CoverageStatus.TRUNCATED.value, CoverageStatus.SKIPPED.value,
             CoverageStatus.EMPTY.value, CoverageStatus.OK.value]
_RANK = {s: i for i, s in enumerate(_SEVERITY)}
_REASON = {
    CoverageStatus.ERROR.value: GapReason.ERROR.value,
    CoverageStatus.TRUNCATED.value: GapReason.TRUNCATED.value,
    CoverageStatus.UNSUPPORTED.value: GapReason.UNSUPPORTED.value,
    CoverageStatus.SKIPPED.value: GapReason.SKIPPED.value,
}

COUNT_KEYS = (
    "holdings_priced", "holdings_unpriced", "ledger_undecoded", "unknown_tokens",
    "discovered_tokens", "normalize_issues", "coverage_errors", "coverage_truncated",
    "coverage_skipped", "coverage_unsupported", "snapshots_total", "snapshots_partial",
    "lp_positions", "lp_out_of_range", "lp_closed",
)


def worst(statuses: Iterable[str]) -> str:
    return min(statuses, key=lambda s: _RANK.get(s, -1))


def latest_run_id(coverage: Sequence[CoverageRow]) -> str | None:
    return max((c.run_id for c in coverage), default=None)


def reference_ts(coverage: Sequence[CoverageRow], run_id: str | None) -> int | None:
    """T of the latest run: the planner's `now_ms` = the largest window end of that run
    (SPEC-002 ambiguity: `latest_run_ts` is not defined; run ids are second-truncated and
    ts_fetched is later than the window ends, either would create spurious edge gaps)."""
    if run_id is None:
        return None
    rows = [c for c in coverage if c.run_id == run_id]
    ends = [c.ts_window_end for c in rows if c.ts_window_end is not None]
    if ends:
        return max(ends)
    if rows:
        return max(c.ts_fetched for c in rows)
    return run_id_to_ms(run_id)


def _windows(rows: Sequence[CoverageRow]) -> dict[tuple[str, int, int], tuple[str, int]]:
    """(run_id, ws, we) -> (worst status of its records, latest ts_fetched)."""
    grp: dict[tuple[str, int, int], list[CoverageRow]] = defaultdict(list)
    for r in rows:
        if r.ts_window_start is not None and r.ts_window_end is not None:
            grp[(r.run_id, r.ts_window_start, r.ts_window_end)].append(r)
    return {k: (worst(r.status for r in v), max(r.ts_fetched for r in v)) for k, v in grp.items()}


def compute_gaps(horizon: tuple[int, int],
                 windows: dict[tuple[str, int, int], tuple[str, int]]) -> tuple[GapView, ...]:
    """Horizon minus union of ok/empty windows (inclusive ms); each maximal piece gets the reason
    of the latest overlapping non-ok window, else NOT_FETCHED."""
    hs, he = horizon
    covered = merge_intervals((ws, we) for (_r, ws, we), (st, _t) in windows.items() if st in _OK)
    pieces: list[tuple[int, int]] = []
    cur = hs
    for s, e in covered:
        if e < hs:
            continue
        if s > he:
            break
        if s > cur:
            pieces.append((cur, min(s - 1, he)))
        cur = max(cur, e + 1)
    if cur <= he:
        pieces.append((cur, he))
    out: list[GapView] = []
    for a, b in pieces:
        # Split the uncovered range at non-ok window boundaries so each segment gets the reason of
        # the latest non-ok window overlapping it; adjacent segments with equal reason are merged.
        cuts = {a, b + 1}
        for (_rid, ws, we), (st, _ts) in windows.items():
            if st not in _OK:
                for c in (ws, we + 1):
                    if a < c <= b:
                        cuts.add(c)
        edges = sorted(cuts)
        segs: list[tuple[int, int, str]] = []
        for lo, nxt in zip(edges, edges[1:]):
            hi = nxt - 1
            best: tuple[int, str, str] | None = None
            for (rid, ws, we), (st, ts) in windows.items():
                if st in _OK or we < lo or ws > hi:
                    continue
                cand = (ts, rid, st)
                if best is None or cand > best:
                    best = cand
            reason = (_REASON.get(best[2], GapReason.NOT_FETCHED.value) if best
                      else GapReason.NOT_FETCHED.value)
            if segs and segs[-1][2] == reason:
                segs[-1] = (segs[-1][0], hi, reason)
            else:
                segs.append((lo, hi, reason))
        out.extend(GapView(lo, hi, reason) for lo, hi, reason in segs)
    return tuple(out)


def coverage_views(cfg: AppConfig, coverage: Sequence[CoverageRow]) -> tuple[CoverageView, ...]:
    by_key: dict[tuple[str, str, str], list[CoverageRow]] = defaultdict(list)
    for c in coverage:
        by_key[(c.source, c.endpoint, c.scope)].append(c)
    run = latest_run_id(coverage)
    t_ref = reference_ts(coverage, run)
    views: list[CoverageView] = []
    for (source, endpoint, scope), rows in sorted(by_key.items()):
        key_run = max(r.run_id for r in rows)
        latest = [r for r in rows if r.run_id == key_run]
        kind = latest[-1].kind
        status = worst(r.status for r in latest)
        succ = [r.ts_fetched for r in rows if r.status in _OK]
        windowed = kind == CoverageKind.HISTORY.value and any(
            r.ts_window_start is not None for r in rows)
        hs = he = None
        gaps: tuple[GapView, ...] = ()
        w_ok = w_empty = w_err = w_trunc = 0
        if windowed and t_ref is not None:
            he = t_ref
            hs = he - cfg.binance.history_lookback_days * DAY_MS
            wins = _windows(rows)
            gaps = compute_gaps((hs, he), wins)
            for st, _ts in wins.values():
                if st == CoverageStatus.OK.value:
                    w_ok += 1
                elif st == CoverageStatus.EMPTY.value:
                    w_empty += 1
                elif st == CoverageStatus.ERROR.value:
                    w_err += 1
                elif st == CoverageStatus.TRUNCATED.value:
                    w_trunc += 1
        views.append(CoverageView(
            source=source, endpoint=endpoint, scope=scope, kind=kind, status=status,
            horizon_start_ms=hs, horizon_end_ms=he, gaps=gaps,
            last_success_ms=max(succ) if succ else None, windows_ok=w_ok, windows_empty=w_empty,
            windows_error=w_err, windows_truncated=w_trunc, rows=sum(r.rows for r in latest)))
    return tuple(views)


def error_views(coverage: Sequence[CoverageRow], run_id: str | None) -> tuple[ErrorView, ...]:
    out = [ErrorView(ts_ms=c.ts_fetched, source=c.source, endpoint=c.endpoint, scope=c.scope,
                     message=c.error or c.status)
           for c in coverage if c.run_id == run_id
           and c.status in (CoverageStatus.ERROR.value, CoverageStatus.UNSUPPORTED.value)]
    out.sort(key=lambda e: (e.ts_ms, e.source, e.endpoint, e.scope))
    return tuple(out)


# ------------------------------------------------------------------ freshness
def freshness(cfg: AppConfig, coverage: Sequence[CoverageRow], now_ms: int) -> tuple[FreshnessItem, ...]:
    def group(match) -> list[CoverageRow]:
        return [c for c in coverage if match(c)]

    groups: list[tuple[str, list[CoverageRow], bool]] = [
        ("Prices", group(lambda c: c.endpoint == EP_TICKER), True),
        ("Binance balances", group(lambda c: c.source == "binance_signed"
                                   and c.kind == CoverageKind.BALANCE.value), cfg.binance.enabled),
        ("Binance history", group(lambda c: c.source == "binance_signed"
                                  and c.kind == CoverageKind.HISTORY.value), cfg.binance.enabled),
    ]
    for key in cfg.networks:
        groups.append((f"{key} RPC", group(lambda c, k=key: c.source == "rpc" and (
            c.scope == k or c.scope.startswith(k + ":"))), True))
    out: list[FreshnessItem] = []
    for name, rows, enabled in groups:
        if not enabled:
            out.append(FreshnessItem(name, None, None, False, "disabled"))
            continue
        if not rows:
            out.append(FreshnessItem(name, None, None, False, "not_run"))
            continue
        succ = [r.ts_fetched for r in rows if r.status in _OK]
        last = max(succ) if succ else None
        run = max(r.run_id for r in rows)
        # SPEC-002 ambiguity: 'latest attempt not ok' - a truncated page still delivered data, so
        # only error/unsupported/skipped count as not ok here (truncation has its own warning).
        bad = any(r.status in (CoverageStatus.ERROR.value, CoverageStatus.UNSUPPORTED.value,
                               CoverageStatus.SKIPPED.value) for r in rows if r.run_id == run)
        age = None if last is None else max(0.0, (now_ms - last) / 3.6e6)
        out.append(FreshnessItem(name, last, age, age is not None and age > cfg.general.stale_after_hours,
                                 "error" if bad else "ok"))
    return tuple(out)


# ------------------------------------------------------------------ counts, assumptions
def build_counts(*, coverage: Sequence[CoverageRow], run_id: str | None,
                 rows: Sequence[HoldingSnapshotRow], ledger: Sequence[LedgerLeg],
                 issues: Sequence[NormalizeIssue], snapshot_complete_flags: Sequence[bool],
                 lps: Sequence[LpPositionRow]) -> dict[str, int]:
    c = dict.fromkeys(COUNT_KEYS, 0)
    latest = [x for x in coverage if x.run_id == run_id]
    c["holdings_priced"] = sum(1 for r in rows if r.value_usd is not None)
    c["holdings_unpriced"] = sum(1 for r in rows if r.value_usd is None)
    c["ledger_undecoded"] = sum(1 for g in ledger if Label.UNDECODED.value in g.labels)
    c["unknown_tokens"] = sum(1 for r in rows if Label.UNKNOWN_TOKEN.value in r.labels)
    c["discovered_tokens"] = sum(1 for r in rows if Label.DISCOVERED.value in r.labels)
    c["normalize_issues"] = sum(1 for i in issues if i.run_id == run_id)
    for status, key in ((CoverageStatus.ERROR.value, "coverage_errors"),
                        (CoverageStatus.TRUNCATED.value, "coverage_truncated"),
                        (CoverageStatus.SKIPPED.value, "coverage_skipped"),
                        (CoverageStatus.UNSUPPORTED.value, "coverage_unsupported")):
        c[key] = sum(1 for x in latest if x.status == status)
    c["snapshots_total"] = len(snapshot_complete_flags)
    c["snapshots_partial"] = sum(1 for f in snapshot_complete_flags if not f)
    open_lps = [p for p in lps if Label.LP_CLOSED.value not in p.labels]
    c["lp_positions"] = len(open_lps)
    c["lp_out_of_range"] = sum(1 for p in open_lps if p.in_range is False)
    c["lp_closed"] = len(lps) - len(open_lps)
    return c


def build_assumptions(*, usdt_assumed: bool, has_wallets: bool, has_idle: bool, has_lps: bool,
                      has_futures: bool) -> tuple[str, ...]:
    out = [
        "Holdings are priced at Binance last-trade prices at fetch time (USDT markets).",
        "Income and fees are valued at the as-of price, not at receipt.",
        "Flows are valued at the UTC daily close of the flow day.",
        "Endpoint limits and retention windows are unverified (SPEC-002 §5.12).",
    ]
    if usdt_assumed:
        out.append("USDT is assumed to equal 1 USD.")
    if has_wallets:
        out.append("On-chain external flows are not collected; web3 and portfolio TWR are not computed.")
    if has_idle:
        out.append("Idle-capital cost is an estimate: current balance × current flexible APR.")
    if has_lps:
        out.append("Pool-implied LP prices are informational and never used for NAV.")
    if has_futures:
        out.append("Futures are valued as wallet balance plus exchange-reported unrealized PnL.")
    return tuple(out)
