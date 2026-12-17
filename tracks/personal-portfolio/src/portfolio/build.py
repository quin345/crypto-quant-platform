"""`run_build`: raw store -> normalized tables + run snapshots (SPEC-002 sections 5.3.1, 5.4)."""
from __future__ import annotations

import logging
from collections import defaultdict
from collections.abc import Callable, Iterable

from portfolio import tables
from portfolio.raw_store import RawStore
from portfolio.snapshot import build_snapshot
from portfolio.types import (
    AppConfig, BuildSummary, CoverageKind, CoverageStatus, HoldingSnapshotRow, NormalizedBatch,
    Paths, RawRecord,
)

log = logging.getLogger("portfolio.build")

Normalizer = Callable[[Iterable[RawRecord], AppConfig], NormalizedBatch]


def run_build(cfg: AppConfig, paths: Paths, *, rebuild_snapshots: bool = False,
              normalizer: Normalizer | None = None) -> BuildSummary:
    if normalizer is None:
        from portfolio.normalize import normalize_records  # lazy: WP-B owns this module
        normalizer = normalize_records

    store = RawStore(paths.raw)
    batch = normalizer(store.iter_records(), cfg)

    ledger = tables.dedup_ledger(batch.ledger)
    paths.normalized.mkdir(mode=0o700, parents=True, exist_ok=True)
    named = {
        "ledger": ledger,
        "balances": batch.balances,
        "lp_positions": batch.lp_positions,
        "perp_positions": batch.perp_positions,
        "dci_positions": batch.dci_positions,
        "prices": batch.prices,
        "earn_rates": batch.earn_rates,
        "contract_checks": batch.contract_checks,
        "normalize_issues": batch.issues,
        "coverage": batch.coverage,     # written last: its presence means the build completed
    }
    for name, rows in named.items():
        tables.write_table(paths.normalized, name, list(rows))

    # ---- snapshots: one per run with >= 1 BalanceRow or any balance coverage row
    bal_by_run = defaultdict(list)
    for b in batch.balances:
        bal_by_run[b.run_id].append(b)
    cov_by_run = defaultdict(list)
    for c in batch.coverage:
        cov_by_run[c.run_id].append(c)
    run_ids = sorted(set(bal_by_run) | {
        rid for rid, cs in cov_by_run.items() if any(c.kind == CoverageKind.BALANCE.value for c in cs)})

    written: list[str] = []
    complete_by_run: dict[str, bool] = {}
    for rid in run_ids:
        path = tables.snapshot_path(paths.snapshots, rid)
        exists = path.exists()
        if exists and not rebuild_snapshots:
            existing = tables.read_rows(path, HoldingSnapshotRow)
            if existing:
                complete_by_run[rid] = existing[0].snapshot_complete
            continue
        rows = build_snapshot(cfg, rid, bal_by_run.get(rid, []), cov_by_run.get(rid, []), batch.prices)
        if not rows:
            # No BalanceRow: a snapshot cannot be represented by rows (nothing to store).
            log.warning("run %s has no balance rows; no snapshot written", rid)
            continue
        tables.write_snapshot(paths.snapshots, rid, rows)
        written.append(rid)
        complete_by_run[rid] = rows[0].snapshot_complete

    latest = max(store.run_ids(), default=None)
    if latest is None and batch.coverage:
        latest = max(c.run_id for c in batch.coverage)
    return BuildSummary(
        latest_run_id=latest,
        snapshots_written=tuple(written),
        latest_snapshot_complete=complete_by_run.get(latest) if latest else None,
        ledger_rows=len(ledger),
        balance_rows=len(batch.balances),
        normalize_issues=len(batch.issues),
        coverage_errors=sum(1 for c in batch.coverage
                            if c.run_id == latest and c.status == CoverageStatus.ERROR.value),
    )
