"""`portfolio import` attaches files to the newest existing run, so the latest run keeps its balances and snapshot."""
import json

from portfolio.cli import main
from portfolio.raw_store import RawStore
from portfolio.types import RawRecord

from test_bscscan_csv import ME, ROWS, write

CONFIG = f'schema_version = 1\n[[wallets]]\nlabel = "main"\naddress = "{ME}"\nnetworks = ["bsc"]\n'


def seed_run(root, run_id):
    store = RawStore(root / "raw")
    store.write(RawRecord(run_id=run_id, seq=0, source="binance_public", endpoint="GET /api/v3/time", scope="server",
                          kind="meta", params={}, window_start_ms=None, window_end_ms=None, fetched_ms=1, status="ok",
                          http_status=200, body_text=json.dumps({"serverTime": 1}), error=None))
    return store


def test_import_attaches_to_latest_run_and_creates_no_new_run(tmp_path, capsys):
    root = tmp_path / "data"
    for d in ("raw", "normalized", "snapshots", "reports", "logs"):
        (root / d).mkdir(parents=True)
    (root / "config.toml").write_text(CONFIG)
    store = seed_run(root, "20260101T000000Z")
    csv = write(tmp_path, ROWS)
    rc = main(["import", str(csv), "--data-root", str(root)])
    assert rc == 0
    assert store.run_ids() == ["20260101T000000Z"]                      # no new run
    recs = list(store.iter_records(run_id="20260101T000000Z", source="csv_import"))
    assert len(recs) == 1 and recs[0].endpoint == "csv:bscscan_txlist"
    # importing again appends a second record to the same run (ids stay unique)
    assert main(["import", str(csv), "--data-root", str(root)]) == 0
    assert len(list(store.iter_records(run_id="20260101T000000Z", source="csv_import"))) == 2
    assert "8 rows for wallet 'main'" in capsys.readouterr().out


def test_import_with_no_files_reports_clearly(tmp_path, capsys):
    root = tmp_path / "data"
    for d in ("raw", "normalized", "snapshots", "reports", "logs"):
        (root / d).mkdir(parents=True)
    (root / "config.toml").write_text(CONFIG)
    assert main(["import", "--data-root", str(root)]) != 0
    assert "no CSV files" in capsys.readouterr().err
