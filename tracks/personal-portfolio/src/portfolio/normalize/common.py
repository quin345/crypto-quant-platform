"""Shared normalizer helpers: Decimal parsing, ids, coverage derivation (SPEC-002 sections 5.0, 5.5).

Pure: no clock, no network, no polars.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation, localcontext
from typing import Any

from portfolio.types import (
    BalanceRow, ContractCheck, CoverageRow, DciPositionRow, EarnRate, LedgerLeg, LpPositionRow, NormalizeIssue,
    NormalizedBatch, PerpPositionRow, PriceQuote, RawRecord,
)

NORMALIZER_VERSION = "0.1.0"
_PREC = 120


class Bad(Exception):
    """A single item of a record is malformed (missing field / unparsable number)."""


def dec(v: Any) -> Decimal:
    """str/int -> finite Decimal, else Bad. Floats are refused (never float arithmetic on raw data)."""
    if isinstance(v, bool) or v is None or isinstance(v, float):
        raise Bad(f"not a decimal string: {v!r}"[:80])
    try:
        d = Decimal(str(v).strip())
    except (InvalidOperation, ValueError):
        raise Bad(f"unparsable number: {str(v)[:40]!r}") from None
    if not d.is_finite():
        raise Bad("non-finite number")
    return d


def dec_str(d: Decimal) -> str:
    """Exact, no exponent, trailing zeros stripped, "0" for zero."""
    s = format(d, "f")
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    if s in ("", "-0", "-"):
        s = "0"
    return s


def qty(d: Decimal) -> tuple[float, str]:
    return float(d), dec_str(d)


def scale_down(n: int, decimals: int) -> Decimal:
    with localcontext() as ctx:
        ctx.prec = _PREC
        return Decimal(n).scaleb(-decimals)


def labels(*xs: Any) -> tuple[str, ...]:
    return tuple(sorted({str(x) for x in xs if x}))


def need(row: Any, key: str) -> Any:
    if not isinstance(row, dict) or key not in row or row[key] is None:
        raise Bad(f"missing field {key}")
    return row[key]


def to_int(v: Any, what: str = "integer") -> int:
    if isinstance(v, bool):
        raise Bad(f"bad {what}")
    try:
        return int(v)
    except (TypeError, ValueError):
        raise Bad(f"bad {what}: {str(v)[:40]!r}") from None


def ledger_id(source_endpoint: str, natural_key: str, leg_index: int) -> str:
    return hashlib.sha256(f"{source_endpoint}|{natural_key}|{leg_index}".encode()).hexdigest()[:32]


def event_group_id(source_endpoint: str, natural_key: str) -> str:
    return hashlib.sha256(f"{source_endpoint}|{natural_key}".encode()).hexdigest()[:32]


def endpoint_path(rec: RawRecord) -> str:
    return rec.endpoint.split(" ", 1)[-1]


def load_body(rec: RawRecord) -> Any:
    """Parsed JSON body; raises Bad if absent/invalid."""
    if rec.body_text is None:
        raise Bad("no body")
    try:
        return json.loads(rec.body_text)
    except ValueError:
        raise Bad("body is not valid JSON") from None


def count_rows(body: Any) -> int:
    if isinstance(body, list):
        return len(body)
    if isinstance(body, dict):
        # "list", "data" and "userAssetDribblets" are the SPEC-003 WP-D row containers (null = empty).
        for k in ("rows", "balances", "assets", "list", "data", "userAssetDribblets"):
            if isinstance(body.get(k), list):
                return len(body[k])
            if k in ("list", "data") and k in body and body[k] is None:
                return 0
    return 1


def coverage_row(rec: RawRecord, rows: int, error: str | None = None) -> CoverageRow:
    """Status: ok -> empty (0 rows) / truncated; any non-ok status passes through; a body that
    could not be parsed on an ok record becomes `error` (error text set by the caller)."""
    if error is not None:
        status = "error"
    elif rec.status == "ok":
        status = "truncated" if rec.truncated else ("empty" if rows == 0 else "ok")
    else:
        status = rec.status
    return CoverageRow(
        run_id=rec.run_id, source=rec.source, endpoint=rec.endpoint, scope=rec.scope,
        kind=rec.kind, ts_window_start=rec.window_start_ms, ts_window_end=rec.window_end_ms,
        status=status, rows=rows if rec.status == "ok" and error is None else 0,
        http_status=rec.http_status, error=error if error is not None else rec.error,
        ts_fetched=rec.fetched_ms, raw_ref=rec.raw_ref)


@dataclass
class Out:
    ledger: list[LedgerLeg] = field(default_factory=list)
    balances: list[BalanceRow] = field(default_factory=list)
    lp_positions: list[LpPositionRow] = field(default_factory=list)
    perp_positions: list[PerpPositionRow] = field(default_factory=list)
    prices: list[PriceQuote] = field(default_factory=list)
    earn_rates: list[EarnRate] = field(default_factory=list)
    coverage: list[CoverageRow] = field(default_factory=list)
    contract_checks: list[ContractCheck] = field(default_factory=list)
    issues: list[NormalizeIssue] = field(default_factory=list)
    dci_positions: list[DciPositionRow] = field(default_factory=list)
    _seen_ledger: set[tuple[str, str]] = field(default_factory=set)

    def issue(self, rec: RawRecord, severity: str, message: str) -> None:
        self.issues.append(NormalizeIssue(run_id=rec.run_id, raw_ref=rec.raw_ref,
                                          endpoint=rec.endpoint, severity=severity,
                                          message=message[:300]))

    def add_leg(self, run_id: str, leg: LedgerLeg) -> None:
        # Overlapping pages/windows repeat events: one leg per (run, ledger_id).
        k = (run_id, leg.ledger_id)
        if k not in self._seen_ledger:
            self._seen_ledger.add(k)
            self.ledger.append(leg)

    def batch(self) -> NormalizedBatch:
        return NormalizedBatch(
            ledger=tuple(self.ledger), balances=tuple(self.balances),
            lp_positions=tuple(self.lp_positions), perp_positions=tuple(self.perp_positions),
            prices=tuple(self.prices), earn_rates=tuple(self.earn_rates),
            coverage=tuple(self.coverage), contract_checks=tuple(self.contract_checks),
            issues=tuple(self.issues), dci_positions=tuple(self.dci_positions))
