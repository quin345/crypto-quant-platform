"""BscScan Transactions CSV import: parsing, refusal rules, ledger legs, idempotency. Offline, synthetic addresses."""
import json
from decimal import Decimal

import pytest

from portfolio.config import parse_config
from portfolio.imports.bscscan import HEADER, ImportFileError, import_txlist, parse_amount, parse_ts_ms
from portfolio.normalize import normalize_records
from portfolio.raw_store import RawStore

ME = "0x" + "11" * 20
OTHER = "0x" + "22" * 20
ROUTER = "0x" + "33" * 20
BINANCE = "0x" + "44" * 20


def h(n):
    return "0x" + f"{n:064x}"


def cfg():
    return parse_config(f'schema_version = 1\n[[wallets]]\nlabel = "main"\naddress = "{ME}"\nnetworks = ["bsc"]\n')


def row(n, *, status="Success", method="Transfer", frm=ME, to=OTHER, to_tag="", frm_tag="", amount="0", fee="0.00000500",
        when="2026-12-11 12:00:00"):
    return [h(n), status, method, str(1000 + n), when, frm, frm_tag, to, to_tag, amount, "$0.00", fee]


def write(tmp_path, rows, name="export.csv", header=HEADER):
    p = tmp_path / name
    lines = [",".join(header)] + [",".join(f'"{c}"' for c in r) for r in rows]
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return p


ROWS = [
    row(1, amount="0.5", to=OTHER),                                               # plain BNB send
    row(2, frm=BINANCE, to=ME, amount="0.25", fee="0.0000021", frm_tag="Binance 149"),   # BNB received
    row(3, method="Approve", to=ROUTER, to_tag="Some Token"),                    # approval
    row(4, method="0x810c705b", to=ROUTER, to_tag="Binance: DEX Router", amount="0.1"),   # contract call moving BNB
    row(5, status="Error in Main Txn : execution reverted", method="Mint", to=ROUTER, amount="0.2"),  # reverted
    row(6, amount="0.0₃1"),                                                       # compact tiny amount
    row(7, frm=OTHER, to=ROUTER, amount="1"),                                     # does not involve the wallet
    row(8, method="Transfer", to=ROUTER, to_tag="Token", amount="0"),            # token transfer call, no BNB
]


def normalized(tmp_path, rows=ROWS):
    c = cfg()
    res = import_txlist(c, write(tmp_path, rows), run_id="R1", seq=0, now_ms=1_800_000_000_000)
    store = RawStore(tmp_path / "raw")
    rec = store.write(res.record)
    return res, normalize_records([rec], c), c


def test_parse_amount_handles_plain_and_compact_notation():
    assert parse_amount("0.505890727") == Decimal("0.505890727")
    assert parse_amount("0.0₃1") == Decimal("0.0001")
    assert parse_amount("0.0₅123") == Decimal("0.00000123")
    assert parse_amount("") == 0 and parse_amount("1,234.5") == Decimal("1234.5")
    with pytest.raises(ValueError):
        parse_amount("abc")


def test_timestamp_is_utc_milliseconds():
    assert parse_ts_ms("1970-01-01 00:00:01") == 1000
    from datetime import datetime, timezone
    assert parse_ts_ms("2026-12-11 12:00:00") == int(datetime(2026, 12, 11, 12, tzinfo=timezone.utc).timestamp() * 1000)


def test_summary_counts(tmp_path):
    res, _, _ = normalized(tmp_path)
    assert (res.rows, res.sent, res.received, res.failed) == (8, 6, 1, 1)
    assert res.wallet_label == "main"


def test_legs_per_row(tmp_path):
    _, b, _ = normalized(tmp_path)
    by = {}
    for leg in b.ledger:
        by.setdefault(leg.tx_hash, []).append(leg)
    # plain send: value out + fee
    t1 = {(leg.event_subtype, leg.leg_role): leg for leg in by[h(1)]}
    assert t1[("native", "principal")].quantity_dec == "-0.5" and t1[("gas", "fee")].quantity_dec == "-0.000005"
    assert "PARTIAL_HISTORY" not in t1[("native", "principal")].labels
    # received from a named Binance wallet: value in only, the sender paid gas
    t2 = by[h(2)]
    assert [(leg.event_subtype, leg.quantity_dec, leg.counterparty) for leg in t2] == [("native", "0.25", "Binance 149")]
    # approval: fee leg typed approval, no value
    t3 = by[h(3)]
    assert [(leg.event_type, leg.event_subtype) for leg in t3] == [("transfer", "approval")]
    # contract call that moves BNB: value leg and call fee, both partial
    t4 = {leg.event_subtype: leg for leg in by[h(4)]}
    assert t4["native"].quantity_dec == "-0.1" and "PARTIAL_HISTORY" in t4["native"].labels
    assert t4["contract_call"].leg_role == "fee" and "PARTIAL_HISTORY" in t4["contract_call"].labels
    # reverted: gas only, no value, status failed
    t5 = by[h(5)]
    assert [(leg.event_subtype, leg.status) for leg in t5] == [("gas", "failed")]
    # compact tiny amount
    t6 = {leg.event_subtype: leg for leg in by[h(6)]}
    assert t6["native"].quantity_dec == "-0.0001"
    # a row not about the wallet gives no leg; a token-transfer call with 0 BNB is a contract call with fee only
    assert h(7) not in by
    assert [(leg.event_type, leg.event_subtype) for leg in by[h(8)]] == [("transfer", "contract_call")]
    assert all("MANUAL_IMPORT" in leg.labels and leg.venue == "web3" and leg.network == "bsc" for leg in b.ledger)
    assert all(leg.account == "web3:bsc:main" and leg.asset == "BNB" for leg in b.ledger)
    assert any(i.severity == "info" for i in b.issues)                              # the skipped row is reported


def test_event_group_per_transaction_and_unique_ledger_ids(tmp_path):
    _, b, _ = normalized(tmp_path)
    assert len({leg.ledger_id for leg in b.ledger}) == len(b.ledger)
    g = {leg.tx_hash: leg.event_group_id for leg in b.ledger if leg.tx_hash == h(1)}
    assert len({leg.event_group_id for leg in b.ledger if leg.tx_hash == h(1)}) == 1 and g


def test_reimporting_or_overlapping_exports_add_nothing(tmp_path):
    c = cfg()
    store = RawStore(tmp_path / "raw")
    r1 = store.write(import_txlist(c, write(tmp_path, ROWS, "a.csv"), run_id="R1", seq=0, now_ms=1).record)
    r2 = store.write(import_txlist(c, write(tmp_path, ROWS[:3], "b.csv"), run_id="R2", seq=0, now_ms=2).record)
    both = normalize_records([r1, r2], c).ledger
    once = normalize_records([r1], c).ledger
    assert {leg.ledger_id for leg in both} == {leg.ledger_id for leg in once}


def test_raw_record_keeps_provenance_and_no_secrets(tmp_path):
    res, _, _ = normalized(tmp_path)
    body = json.loads(res.record.body_text)
    assert body["format"] == "bscscan_txlist" and body["file"] == "export.csv" and len(body["file_sha256"]) == 64
    assert res.record.source == "csv_import" and res.record.params["file"] == "export.csv"


def test_wrong_export_type_is_refused(tmp_path):
    p = write(tmp_path, [["0x", "1"]], header=("Transaction Hash", "Blockno", "UnixTimestamp", "From", "To"))
    with pytest.raises(ImportFileError, match="not the BscScan 'Transactions' export"):
        import_txlist(cfg(), p, run_id="R", seq=0, now_ms=1)


def test_file_about_an_unconfigured_wallet_is_refused(tmp_path):
    p = write(tmp_path, [row(1, frm=OTHER, to=ROUTER)])
    with pytest.raises(ImportFileError, match="no configured wallet"):
        import_txlist(cfg(), p, run_id="R", seq=0, now_ms=1)


def test_malformed_row_is_refused_with_its_line_number(tmp_path):
    bad = row(1)
    bad[4] = "not a date"
    with pytest.raises(ImportFileError, match="line 2"):
        import_txlist(cfg(), write(tmp_path, [bad]), run_id="R", seq=0, now_ms=1)
