"""normalize_records: raw records -> NormalizedBatch (SPEC-002 section 5.3.2). Pure."""
from __future__ import annotations

from collections.abc import Iterable
from itertools import groupby

from portfolio.normalize.common import NORMALIZER_VERSION, Bad, Out, coverage_row, count_rows, load_body
from portfolio.types import AppConfig, NormalizedBatch, RawRecord

__all__ = ["NORMALIZER_VERSION", "normalize_records"]


def normalize_records(records: Iterable[RawRecord], cfg: AppConfig) -> NormalizedBatch:
    """Exactly one CoverageRow per RawRecord. May consume records of several runs; per-run logic
    (LD shadow, token metadata) groups by run_id. Output order: (run_id, source, seq)."""
    from portfolio.normalize.binance import flex_assets_ok, normalize_binance
    from portfolio.normalize.evm import EvmRun
    from portfolio.normalize.onchain import build_meta, normalize_rpc
    from portfolio.normalize.bscscan_csv import is_bscscan_import, normalize_bscscan
    from portfolio.normalize.solana import is_solana, normalize_solana

    recs = sorted(records, key=lambda r: (r.run_id, r.source, r.seq))
    out = Out()
    for run_id, grp in groupby(recs, key=lambda r: r.run_id):
        run = list(grp)
        flex = flex_assets_ok(run)
        meta = build_meta(run)
        evm = EvmRun(cfg, out)          # SPEC-003 WP-E: etherscan records, classified at flush
        for rec in run:
            rows, err = 0, None
            if rec.status == "ok":
                try:
                    body = load_body(rec)
                    rows = count_rows(body)
                    if rec.source in ("binance_signed", "binance_public"):
                        normalize_binance(rec, body, out, flex)
                    elif is_bscscan_import(rec):  # SPEC-003 manual BscScan CSV import
                        rows = normalize_bscscan(rec, body, cfg, out)
                    elif is_solana(rec):          # WP-F
                        rows = normalize_solana(rec, body, cfg, out)
                    elif rec.source == "rpc":
                        rows = normalize_rpc(rec, body, cfg, meta, out)
                    elif rec.source == "etherscan":
                        rows = evm.add(rec, body)
                except Bad as exc:
                    err = f"unparsable body: {exc}"[:200]
                    out.issue(rec, "warn", err)
            out.coverage.append(coverage_row(rec, rows, err))
        evm.flush()
    return out.batch()
