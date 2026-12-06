"""NAV series and snapshot-based TWR (SPEC-002 section 5.9, D3)."""
from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence

from portfolio.metrics.flows import Flow
from portfolio.types import (
    CoverageRow, CoverageStatus, HoldingSnapshotRow, Label, NavPoint, Perimeter, PerformanceView,
    SubPeriodReturn, TwrResult,
)

DAY_MS = 86_400_000
FLOW_CONVENTION = (
    "External flows (Binance deposits and withdrawals) are applied at the start of each sub-period "
    "between consecutive complete snapshots and valued at the UTC daily close of the flow day "
    "(SPEC-001 §6.1, §6.4)."
)
EP_DEPOSITS = "GET /sapi/v1/capital/deposit/hisrec"
EP_WITHDRAWALS = "GET /sapi/v1/capital/withdraw/history"
_OK = {CoverageStatus.OK.value, CoverageStatus.EMPTY.value}
PERIMETERS = (Perimeter.BINANCE.value, Perimeter.WEB3.value, Perimeter.PORTFOLIO.value)


def _in_perimeter(r: HoldingSnapshotRow, perimeter: str) -> bool:
    return perimeter == Perimeter.PORTFOLIO.value or r.venue == perimeter


def nav_of(rows: Iterable[HoldingSnapshotRow], perimeter: str) -> tuple[float, int]:
    """(sum of priced value_usd, unpriced row count) for a perimeter."""
    nav, unpriced = 0.0, 0
    for r in rows:
        if not _in_perimeter(r, perimeter):
            continue
        if r.value_usd is None:
            unpriced += 1
        else:
            nav += r.value_usd
    return nav, unpriced


def _perimeters_in_scope(cfg, snapshots: Mapping[str, Sequence[HoldingSnapshotRow]]) -> set[str]:
    """SPEC-002 ambiguity: 'perimeters with no rows in config scope are omitted' is read as:
    a perimeter is in scope if the config enables it (binance enabled / wallets configured) or if
    any snapshot has rows of that venue. `portfolio` is in scope iff either other one is."""
    scope: set[str] = set()
    if cfg.binance.enabled:
        scope.add(Perimeter.BINANCE.value)
    if cfg.wallets:
        scope.add(Perimeter.WEB3.value)
    for rows in snapshots.values():
        for r in rows:
            scope.add(r.venue)
    if scope:
        scope.add(Perimeter.PORTFOLIO.value)
    return scope


def snapshot_index(snapshots: Mapping[str, Sequence[HoldingSnapshotRow]]
                   ) -> list[tuple[int, str, bool, Sequence[HoldingSnapshotRow]]]:
    """[(ts_snapshot, run_id, complete, rows)] ascending; empty snapshots are skipped."""
    idx = [(rows[0].ts_snapshot, rid, all(r.snapshot_complete for r in rows), rows)
           for rid, rows in snapshots.items() if rows]
    idx.sort(key=lambda t: (t[0], t[1]))
    return idx


def nav_points(cfg, snapshots: Mapping[str, Sequence[HoldingSnapshotRow]]) -> list[NavPoint]:
    scope = _perimeters_in_scope(cfg, snapshots)
    pts: list[NavPoint] = []
    for ts, _rid, complete, rows in snapshot_index(snapshots):
        for p in PERIMETERS:
            if p in scope:
                nav, unp = nav_of(rows, p)
                pts.append(NavPoint(ts_ms=ts, perimeter=p, nav_usd=nav, complete=complete,
                                    unpriced_count=unp))
    return pts


# ------------------------------------------------------------------ coverage of flow endpoints
def _covered_windows(coverage: Iterable[CoverageRow], endpoint: str) -> list[tuple[int, int]]:
    """Merged inclusive [start, end] ms intervals fully fetched (ok/empty) for `endpoint`.

    A window is covered only if every record of it (one per page) in that run is ok/empty; the end
    is clipped to the record's `ts_fetched` (data after the fetch cannot be known).
    """
    groups: dict[tuple[str, int, int], list[CoverageRow]] = {}
    for c in coverage:
        if c.endpoint == endpoint and c.ts_window_start is not None and c.ts_window_end is not None:
            groups.setdefault((c.run_id, c.ts_window_start, c.ts_window_end), []).append(c)
    ivs: list[tuple[int, int]] = []
    for (_rid, ws, we), rows in groups.items():
        if all(r.status in _OK for r in rows):
            end = min(we, min(r.ts_fetched for r in rows))
            if end >= ws:
                ivs.append((ws, end))
    return merge_intervals(ivs)


def merge_intervals(ivs: Iterable[tuple[int, int]]) -> list[tuple[int, int]]:
    out: list[tuple[int, int]] = []
    for s, e in sorted(ivs):
        if out and s <= out[-1][1] + 1:
            out[-1] = (out[-1][0], max(out[-1][1], e))
        else:
            out.append((s, e))
    return out


def _fully_inside(merged: Sequence[tuple[int, int]], lo_excl: int, hi_incl: int) -> bool:
    """All integer ms in (lo_excl, hi_incl] covered by `merged`."""
    if hi_incl <= lo_excl:
        return True
    return any(s <= lo_excl + 1 and e >= hi_incl for s, e in merged)


# ------------------------------------------------------------------ TWR
def _key_map(rows: Sequence[HoldingSnapshotRow], perimeter: str
             ) -> dict[tuple[str, str, str, str | None], bool]:
    """(account, asset_id, asset_kind, position_ref) -> priced?, non-zero quantity rows only."""
    return {(r.account, r.asset_id, r.asset_kind, r.position_ref): r.value_usd is not None
            for r in rows if _in_perimeter(r, perimeter) and r.quantity != 0}


def _unpriced_changed(a: Sequence[HoldingSnapshotRow], b: Sequence[HoldingSnapshotRow],
                      perimeter: str) -> bool:
    ka, kb = _key_map(a, perimeter), _key_map(b, perimeter)
    return any(k in kb and ka[k] != kb[k] for k in ka)


def compute_twr(perimeter: str, cfg, index: Sequence[tuple[int, str, bool, Sequence[HoldingSnapshotRow]]],
                flows: Sequence[Flow], coverage: Sequence[CoverageRow], *, has_points: bool
                ) -> tuple[TwrResult, list[SubPeriodReturn]]:
    def result(twr=None, ann=None, s=None, e=None, total=0, used=0, reason=None, labels=()):
        return TwrResult(perimeter=perimeter, twr=twr, twr_annualized=ann, start_ms=s, end_ms=e,
                         periods_total=total, periods_used=used, reason=reason,
                         labels=tuple(sorted(set(labels))))

    if not has_points:
        return result(reason="PERIMETER_EMPTY"), []
    complete = [t for t in index if t[2]]
    if len(complete) < 2:
        return result(reason="INSUFFICIENT_HISTORY"), []
    # SPEC-002 ambiguity: INSUFFICIENT_HISTORY is tested before ONCHAIN_FLOWS_NOT_COLLECTED so AC8
    # ("< 2 complete snapshots -> INSUFFICIENT_HISTORY") holds for every perimeter.
    if perimeter == Perimeter.WEB3.value or (perimeter == Perimeter.PORTFOLIO.value and cfg.wallets):
        return result(s=complete[0][0], e=complete[-1][0], reason="ONCHAIN_FLOWS_NOT_COLLECTED"), []

    dep = _covered_windows(coverage, EP_DEPOSITS)
    wdr = _covered_windows(coverage, EP_WITHDRAWALS)
    final_flows = [f for f in flows if f.final]
    subs: list[SubPeriodReturn] = []
    factor, used = 1.0, 0
    for (t0, _r0, _c0, rows0), (t1, _r1, _c1, rows1) in zip(complete, complete[1:]):
        nav0, _ = nav_of(rows0, perimeter)
        nav1, _ = nav_of(rows1, perimeter)
        in_win = [f for f in final_flows if t0 < f.ts_event <= t1]
        labels: set[str] = set()
        flow_usd: float | None
        if any(f.value_usd is None for f in in_win):
            labels.add(Label.FLOW_UNPRICED.value)
            flow_usd = None
        else:
            flow_usd = sum(f.value_usd for f in in_win if f.value_usd is not None)
        if not (_fully_inside(dep, t0, t1) and _fully_inside(wdr, t0, t1)):
            labels.add(Label.FLOW_COVERAGE_GAP.value)
        if flow_usd is not None and (nav0 + flow_usd < cfg.general.low_base_usd
                                     or nav0 + flow_usd <= 0):
            labels.add(Label.LOW_BASE.value)
        if _unpriced_changed(rows0, rows1, perimeter):
            labels.add(Label.UNPRICED_CHANGED.value)
        if labels:
            subs.append(SubPeriodReturn(perimeter, t0, t1, nav0, nav1, flow_usd, None, False,
                                        tuple(sorted(labels))))
            continue
        assert flow_usd is not None
        r = (nav1 - nav0 - flow_usd) / (nav0 + flow_usd)
        factor *= 1.0 + r
        used += 1
        subs.append(SubPeriodReturn(perimeter, t0, t1, nav0, nav1, flow_usd, r, True, ()))
    total = len(subs)
    all_labels = {l for s in subs for l in s.labels}
    start, end = complete[0][0], complete[-1][0]
    if used == 0:
        return result(s=start, e=end, total=total, used=0, reason="NO_VALID_PERIODS",
                      labels=all_labels), subs
    twr = factor - 1.0
    ann = None
    if end - start >= 365 * DAY_MS:
        ann = (1.0 + twr) ** (365.0 / ((end - start) / DAY_MS)) - 1.0
    return result(twr=twr, ann=ann, s=start, e=end, total=total, used=used,
                  reason=None if used == total else "PARTIAL_PERIODS", labels=all_labels), subs


def compute_performance(cfg, snapshots: Mapping[str, Sequence[HoldingSnapshotRow]],
                        flows: Sequence[Flow], coverage: Sequence[CoverageRow]) -> PerformanceView:
    index = snapshot_index(snapshots)
    points = nav_points(cfg, snapshots)
    present = {p.perimeter for p in points}
    results: list[TwrResult] = []
    subs: list[SubPeriodReturn] = []
    for p in PERIMETERS:
        res, sp = compute_twr(p, cfg, index, flows, coverage, has_points=p in present)
        results.append(res)
        subs.extend(sp)
    n_complete = sum(1 for t in index if t[2])
    return PerformanceView(
        nav_points=tuple(points), twr=tuple(results), sub_periods=tuple(subs),
        snapshot_count=len(index), insufficient_history=n_complete < 2,
        flow_convention=FLOW_CONVENTION)
