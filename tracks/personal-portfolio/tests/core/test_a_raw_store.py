import hashlib
import json
import stat

import pytest

from portfolio.raw_store import RawStore
from portfolio.types import RawRecord


def rec(seq=1, run="20261201T000000Z", source="binance_signed", params=None, body="hello é"):
    return RawRecord(run_id=run, seq=seq, source=source, endpoint="GET /api/v3/account", scope="spot",
                     kind="balance", params=params if params is not None else {"omitZeroBalances": "true"},
                     window_start_ms=None, window_end_ms=None, fetched_ms=123, status="ok",
                     http_status=200, body_text=body, error=None)


def test_round_trip_and_format(tmp_path):
    store = RawStore(tmp_path / "raw")
    out = store.write(rec())
    assert out.raw_ref == "raw/20261201T000000Z/binance_signed/000001.json"
    assert out.body_sha256 == hashlib.sha256("hello é".encode()).hexdigest()
    f = tmp_path / out.raw_ref
    assert stat.S_IMODE(f.stat().st_mode) == 0o600
    doc = json.loads(f.read_text(encoding="utf-8"))
    assert set(doc) == {"meta", "body_text"} and doc["body_text"] == "hello é"
    assert "body_text" not in doc["meta"] and "raw_ref" not in doc["meta"]
    assert doc["meta"]["body_sha256"] == out.body_sha256
    back = list(store.iter_records())
    assert back == [out]


def test_none_body_has_empty_sha(tmp_path):
    out = RawStore(tmp_path / "raw").write(rec(body=None))
    assert out.body_sha256 == ""
    assert list(RawStore(tmp_path / "raw").iter_records())[0].body_text is None


def test_collision_raises(tmp_path):
    s = RawStore(tmp_path / "raw")
    s.write(rec(1))
    with pytest.raises(ValueError):
        s.write(rec(1))
    s.write(rec(2))                       # different seq fine


@pytest.mark.parametrize("params", [
    {"signature": "abc"}, {"Timestamp": 1}, {"recvWindow": 5000}, {"apiKey": "k"},
    {"X-MBX-APIKEY": "k"}, {"outer": {"nested": {"apiKey": "k"}}}, {"l": [{"SIGNATURE": "x"}]},
])
def test_secret_params_rejected(tmp_path, params):
    s = RawStore(tmp_path / "raw")
    with pytest.raises(ValueError):
        s.write(rec(params=params))
    assert list(s.iter_records()) == []   # nothing written


def test_unsafe_path_components(tmp_path):
    s = RawStore(tmp_path / "raw")
    with pytest.raises(ValueError):
        s.write(rec(run="../evil"))
    with pytest.raises(ValueError):
        s.write(rec(source="a/b"))


def test_iter_filters_and_run_ids(tmp_path):
    s = RawStore(tmp_path / "raw")
    assert s.run_ids() == [] and list(s.iter_records()) == []
    s.write(rec(2, run="B", source="rpc"))
    s.write(rec(1, run="B", source="rpc"))
    s.write(rec(1, run="A", source="binance_signed"))
    assert s.run_ids() == ["A", "B"]
    assert [(r.run_id, r.seq) for r in s.iter_records()] == [("A", 1), ("B", 1), ("B", 2)]
    assert [r.run_id for r in s.iter_records(run_id="B")] == ["B", "B"]
    assert [r.source for r in s.iter_records(source="binance_signed")] == ["binance_signed"]
    assert list(s.iter_records(run_id="nope")) == []


def test_corrupt_file_skipped(tmp_path, caplog):
    s = RawStore(tmp_path / "raw")
    out = s.write(rec(1))
    (tmp_path / out.raw_ref).write_text("{not json")
    s.write(rec(2))
    assert [r.seq for r in s.iter_records()] == [2]
    assert "skipping unreadable" in caplog.text
