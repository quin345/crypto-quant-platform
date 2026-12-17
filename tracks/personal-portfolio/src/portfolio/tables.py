"""Row dataclasses <-> polars/Parquet (dtype rule SPEC-002 section 5.4) and content hashes."""
from __future__ import annotations

import dataclasses
import hashlib
import json
import os
import types as _types
import typing
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import polars as pl

from portfolio import types as T

TS_DTYPE = pl.Datetime("ms", "UTC")


@dataclass(frozen=True)
class _Col:
    name: str
    kind: str            # "str" | "int" | "ts" | "float" | "bool" | "list"
    nullable: bool
    dtype: Any


@dataclass(frozen=True)
class TableSpec:
    name: str                    # file stem under normalized/
    row_type: type
    sort_key: tuple[str, ...]


TABLES: dict[str, TableSpec] = {s.name: s for s in (
    TableSpec("ledger", T.LedgerLeg, ("ts_event", "ledger_id")),
    TableSpec("balances", T.BalanceRow, ("run_id", "account", "asset_id", "asset_kind", "position_ref")),
    TableSpec("lp_positions", T.LpPositionRow, ("run_id", "network", "position_manager", "token_id")),
    TableSpec("perp_positions", T.PerpPositionRow, ("run_id", "symbol", "position_side")),
    TableSpec("dci_positions", T.DciPositionRow, ("run_id", "position_id")),
    TableSpec("prices", T.PriceQuote, ("run_id", "price_source", "symbol", "ts_price")),
    TableSpec("earn_rates", T.EarnRate, ("run_id", "asset", "product_id")),
    TableSpec("coverage", T.CoverageRow,
              ("run_id", "source", "endpoint", "scope", "ts_window_start", "raw_ref")),
    TableSpec("contract_checks", T.ContractCheck, ("run_id", "network", "token")),
    TableSpec("normalize_issues", T.NormalizeIssue, ("run_id", "raw_ref", "message")),
)}
HOLDINGS_SORT_KEY = ("account", "asset_id", "asset_kind", "position_ref")


# ------------------------------------------------------------------ schema
@lru_cache(maxsize=None)
def columns(row_type: type) -> tuple[_Col, ...]:
    hints = typing.get_type_hints(row_type)
    cols = []
    for f in dataclasses.fields(row_type):
        hint = hints[f.name]
        nullable = False
        origin = typing.get_origin(hint)
        if origin in (typing.Union, _types.UnionType):
            args = [a for a in typing.get_args(hint) if a is not type(None)]
            nullable = len(args) != len(typing.get_args(hint))
            if len(args) != 1:
                raise TypeError(f"unsupported union in {row_type.__name__}.{f.name}")
            hint = args[0]
            origin = typing.get_origin(hint)
        if hint is str:
            kind, dtype = "str", pl.String
        elif hint is bool:
            kind, dtype = "bool", pl.Boolean
        elif hint is int:
            if f.name.startswith("ts_"):
                kind, dtype = "ts", TS_DTYPE
            else:
                kind, dtype = "int", pl.Int64
        elif hint is float:
            kind, dtype = "float", pl.Float64
        elif origin is tuple:
            kind, dtype = "list", pl.List(pl.String)
        else:
            raise TypeError(f"unsupported type {hint!r} in {row_type.__name__}.{f.name}")
        cols.append(_Col(f.name, kind, nullable, dtype))
    return tuple(cols)


def schema(row_type: type) -> dict[str, Any]:
    return {c.name: c.dtype for c in columns(row_type)}


def _validate(value: Any, col: _Col, row_type: type) -> Any:
    where = f"{row_type.__name__}.{col.name}"
    if value is None:
        if not col.nullable:
            raise ValueError(f"{where} is None but not nullable")
        return None
    k = col.kind
    if k == "str":
        ok = isinstance(value, str)
    elif k == "bool":
        ok = isinstance(value, bool)
    elif k in ("int", "ts"):
        ok = isinstance(value, int) and not isinstance(value, bool)
    elif k == "float":
        ok = isinstance(value, (int, float)) and not isinstance(value, bool)
        if ok:
            value = float(value)
    else:  # list
        ok = isinstance(value, (tuple, list)) and all(isinstance(x, str) for x in value)
        if ok:
            value = list(value)
    if not ok:
        raise ValueError(f"{where} has wrong type {type(value).__name__}")
    return value


# ------------------------------------------------------------------ rows <-> frame
def rows_to_frame(rows: Sequence[Any], row_type: type) -> pl.DataFrame:
    cols = columns(row_type)
    data: dict[str, list[Any]] = {c.name: [] for c in cols}
    for row in rows:
        if not isinstance(row, row_type):
            raise ValueError(f"expected {row_type.__name__}, got {type(row).__name__}")
        for c in cols:
            data[c.name].append(_validate(getattr(row, c.name), c, row_type))
    series = []
    for c in cols:
        if c.kind == "ts":
            s = pl.Series(c.name, data[c.name], dtype=pl.Int64).cast(TS_DTYPE)
        else:
            s = pl.Series(c.name, data[c.name], dtype=c.dtype)
        series.append(s)
    return pl.DataFrame(series)


def frame_to_rows(df: pl.DataFrame, row_type: type) -> list[Any]:
    cols = columns(row_type)
    missing = [c.name for c in cols if c.name not in df.columns]
    if missing:
        raise ValueError(f"parquet is missing columns for {row_type.__name__}: {missing}")
    df = df.select([
        pl.col(c.name).dt.epoch("ms") if c.kind == "ts" else pl.col(c.name) for c in cols
    ])
    out = []
    for d in df.to_dicts():
        for c in cols:
            if c.kind == "list" and d[c.name] is not None:
                d[c.name] = tuple(d[c.name])
        out.append(row_type(**d))
    return out


# ------------------------------------------------------------------ sorting, hashing
def _sort_value(v: Any) -> tuple[int, Any]:
    return (0, "") if v is None else (1, v)


def sort_rows(rows: Iterable[Any], key_fields: Sequence[str]) -> list[Any]:
    """Stable sort by `key_fields`; remaining ties broken by the full JSON line so the order
    (and therefore the content hash) never depends on input order."""
    return sorted(rows, key=lambda r: (tuple(_sort_value(getattr(r, k)) for k in key_fields),
                                       _json_line(r)))


def _json_line(row: Any) -> str:
    return json.dumps(dataclasses.asdict(row), sort_keys=True, ensure_ascii=False,
                      separators=(",", ":"), allow_nan=True)


def content_hash(rows: Iterable[Any], key_fields: Sequence[str]) -> str:
    """sha256 over JSON lines of rows in sort-key order (not Parquet bytes) - AC10."""
    h = hashlib.sha256()
    for r in sort_rows(rows, key_fields):
        h.update(_json_line(r).encode("utf-8"))
        h.update(b"\n")
    return h.hexdigest()


def dedup_ledger(rows: Iterable[T.LedgerLeg]) -> list[T.LedgerLeg]:
    """By `ledger_id`, keep the leg with max `ts_ingested` (ties: later in sorted JSON order)."""
    best: dict[str, T.LedgerLeg] = {}
    for r in rows:
        cur = best.get(r.ledger_id)
        if cur is None or (r.ts_ingested, _json_line(r)) > (cur.ts_ingested, _json_line(cur)):
            best[r.ledger_id] = r
    return list(best.values())


# ------------------------------------------------------------------ parquet io
def write_rows(path: Path, rows: Sequence[Any], row_type: type, key_fields: Sequence[str]) -> str:
    """Sort, validate, atomically write Parquet (mode 0600). Returns the content hash."""
    ordered = sort_rows(rows, key_fields)
    df = rows_to_frame(ordered, row_type)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    df.write_parquet(tmp)
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)
    return content_hash(ordered, key_fields)


def read_rows(path: Path, row_type: type) -> list[Any]:
    if not path.exists():
        return []
    return frame_to_rows(pl.read_parquet(path), row_type)


def table_path(normalized_dir: Path, name: str) -> Path:
    return normalized_dir / f"{name}.parquet"


def write_table(normalized_dir: Path, name: str, rows: Sequence[Any]) -> str:
    spec = TABLES[name]
    return write_rows(table_path(normalized_dir, name), rows, spec.row_type, spec.sort_key)


def read_table(normalized_dir: Path, name: str) -> list[Any]:
    return read_rows(table_path(normalized_dir, name), TABLES[name].row_type)


def snapshot_path(snapshots_dir: Path, run_id: str) -> Path:
    return snapshots_dir / "holdings" / f"{run_id}.parquet"


def write_snapshot(snapshots_dir: Path, run_id: str, rows: Sequence[T.HoldingSnapshotRow]) -> str:
    return write_rows(snapshot_path(snapshots_dir, run_id), rows, T.HoldingSnapshotRow,
                      HOLDINGS_SORT_KEY)


def read_snapshots(snapshots_dir: Path) -> dict[str, list[T.HoldingSnapshotRow]]:
    d = snapshots_dir / "holdings"
    if not d.is_dir():
        return {}
    return {p.stem: read_rows(p, T.HoldingSnapshotRow) for p in sorted(d.glob("*.parquet"))}
