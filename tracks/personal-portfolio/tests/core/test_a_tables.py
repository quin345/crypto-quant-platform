import dataclasses

import polars as pl
import pytest
from a_helpers import bal, cov, hold, leg, quote

from portfolio import tables
from portfolio import types as T


def test_dtype_rule():
    s = tables.schema(T.CoverageRow)
    assert list(s) == [f.name for f in dataclasses.fields(T.CoverageRow)]       # column order
    assert s["ts_window_start"] == pl.Datetime("ms", "UTC")
    assert s["ts_fetched"] == pl.Datetime("ms", "UTC")
    assert s["rows"] == pl.Int64 and s["http_status"] == pl.Int64
    assert s["run_id"] == pl.String
    b = tables.schema(T.BalanceRow)
    assert b["quantity"] == pl.Float64 and b["labels"] == pl.List(pl.String)
    assert b["ts_fetched"] == pl.Datetime("ms", "UTC")
    assert tables.schema(T.HoldingSnapshotRow)["snapshot_complete"] == pl.Boolean
    # a str field starting with ts_ stays a string
    assert tables.schema(T.LedgerLeg)["ts_source_field"] == pl.String
    assert tables.schema(T.LedgerLeg)["ts_event"] == pl.Datetime("ms", "UTC")


def test_every_table_schema_builds():
    for spec in tables.TABLES.values():
        assert tables.schema(spec.row_type)
        for k in spec.sort_key:
            assert k in tables.schema(spec.row_type)
    assert tables.schema(T.HoldingSnapshotRow)


def test_round_trip_all_types(tmp_path):
    rows = [bal(labels=("A", "B"), ref="p:1", ts=1_700_000_000_123), bal(asset="BTC", qty=0.5)]
    h = tables.write_table(tmp_path, "balances", rows)
    back = tables.read_table(tmp_path, "balances")
    assert sorted(back, key=lambda r: r.asset) == sorted(rows, key=lambda r: r.asset)
    assert back[0].ts_fetched in (1_700_000_000_123, 1000)
    df = pl.read_parquet(tables.table_path(tmp_path, "balances"))
    assert df.schema["ts_fetched"] == pl.Datetime("ms", "UTC") and df.schema["labels"] == pl.List(pl.String)
    assert len(h) == 64


def test_empty_table_round_trip(tmp_path):
    tables.write_table(tmp_path, "coverage", [])
    assert tables.read_table(tmp_path, "coverage") == []
    assert tables.table_path(tmp_path, "coverage").exists()


def test_nullability_violation(tmp_path):
    bad = dataclasses.replace(bal(), asset=None)            # non-null str
    with pytest.raises(ValueError):
        tables.write_table(tmp_path, "balances", [bad])
    ok = dataclasses.replace(bal(), network=None)           # nullable
    tables.write_table(tmp_path, "balances", [ok])
    with pytest.raises(ValueError):
        tables.write_table(tmp_path, "balances", [dataclasses.replace(bal(), quantity="1")])
    with pytest.raises(ValueError):
        tables.rows_to_frame([cov()], T.BalanceRow)         # wrong row class


def test_content_hash_stable_and_order_independent(tmp_path):
    rows = [leg("funding", "x", "USDT", -0.5, 1000 + i) for i in range(5)] + [quote()]
    legs = [r for r in rows if isinstance(r, T.LedgerLeg)]
    h1 = tables.write_table(tmp_path / "a", "ledger", legs)
    h2 = tables.write_table(tmp_path / "b", "ledger", list(reversed(legs)))
    h3 = tables.content_hash(tables.read_table(tmp_path / "a", "ledger"), tables.TABLES["ledger"].sort_key)
    assert h1 == h2 == h3
    assert h1 != tables.write_table(tmp_path / "c", "ledger", legs[:-1])


def test_sort_key_order_with_none():
    rows = [bal(ref="b"), bal(ref=None), bal(ref="a")]
    out = tables.sort_rows(rows, tables.TABLES["balances"].sort_key)
    assert [r.position_ref for r in out] == [None, "a", "b"]


def test_dedup_ledger_keeps_max_ingested():
    a = dataclasses.replace(leg("deposit", "x", "ETH", 1.0, 5), ts_ingested=1)
    b = dataclasses.replace(a, ts_ingested=9, raw_ref="raw/new")
    c = leg("deposit", "x", "ETH", 2.0, 6)
    out = tables.dedup_ledger([a, b, c])
    assert len(out) == 2 and {r.raw_ref for r in out if r.ledger_id == a.ledger_id} == {"raw/new"}


def test_snapshot_io(tmp_path):
    rows = [hold("R1", 5, True, "USDT", 1.0, 1.0)]
    tables.write_snapshot(tmp_path, "R1", rows)
    assert tables.read_snapshots(tmp_path) == {"R1": rows}
    assert tables.read_snapshots(tmp_path / "none") == {}
