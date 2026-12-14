"""WP-E collector: A2 (no key), A4 (canary), A10 (bisection), unsupported chain, budget, retries."""
from __future__ import annotations

import dataclasses
import json
import logging

from evm_helpers import (
    CANARY, NOW, OTHER, WALLET, FakeEtherscan, MemorySink, cfg_text, make_cfg, normal,
)

from portfolio.collect import run_collect
from portfolio.evm.collector import collect_evm
from portfolio.net.http import RecordEmitter
from portfolio.config import parse_config
from portfolio.normalize import normalize_records
from portfolio.raw_store import RawStore

ACTIONS = 5


def collect(cfg, transport, key=CANARY, sink=None):
    """Collector only: (emitter, sink). `emitter.counts` is the by-status tally."""
    sink = sink if sink is not None else MemorySink()
    em = RecordEmitter(sink, "R1", "etherscan", lambda: NOW)
    collect_evm(cfg, em, key, transport=transport, sleep=lambda s: None)
    return em, sink


def run_wired(cfg, transport, **kw):
    """Through run_collect (all [networks] disabled so only the Binance ticker is also attempted)."""
    sink = MemorySink()
    summary = run_collect(cfg, sink, "R1", None, exchange=False, onchain=True, now_ms=NOW,
                          transport=transport, sleep=lambda s: None, **kw)
    return summary, sink


def _no_networks(cfg):
    return cfg.__class__(**{**cfg.__dict__, "networks": {}})


def test_a2_no_key_is_skipped_and_run_completes(monkeypatch):
    monkeypatch.delenv("ETHERSCAN_API_KEY", raising=False)
    cfg = _no_networks(make_cfg(chains=("ethereum = 1", "bsc = 56")))
    t = FakeEtherscan({})
    summary, sink = run_wired(cfg, t)                      # run completes without a key
    assert not [c for c in t.calls if "chainid" in c]
    assert summary.by_status["skipped"] == 2 * ACTIONS
    recs = [r for r in sink.records if r.source == "etherscan"]
    assert len(recs) == 2 * ACTIONS and all(r.status == "skipped" for r in recs)
    batch = normalize_records(recs, cfg)
    assert [c.status for c in batch.coverage] == ["skipped"] * (2 * ACTIONS)
    assert batch.ledger == ()


def test_disabled_makes_no_records():
    _, sink = run_wired(_no_networks(make_cfg(enabled="false")), FakeEtherscan({}), evm_key=CANARY)
    assert [r for r in sink.records if r.source == "etherscan"] == []


def test_key_from_environment_is_used(monkeypatch):
    monkeypatch.setenv("ETHERSCAN_API_KEY", CANARY)
    t = FakeEtherscan({})
    _, sink = run_wired(_no_networks(make_cfg()), t)
    assert [r.status for r in sink.records if r.endpoint == "etherscan:txlist"] == ["ok"]


def test_a10_result_cap_bisects_and_each_tx_once():
    # 25 txs over blocks 1..100 with cap 10 -> the full window hits the cap and is bisected.
    rows = [normal(i, 4 * i, value=10**18) for i in range(1, 26)] + [normal(99, 401, to=WALLET, frm=OTHER, value=5 * 10**17)]
    cfg = make_cfg(cap=10)
    t = FakeEtherscan({(1, "txlist"): rows}, head=500)
    _, sink = collect(cfg, t)
    seen = [r["hash"] for rec in sink.records if rec.endpoint == "etherscan:txlist" and rec.status == "ok"
            for r in json.loads(rec.body_text)["result"]]
    assert sorted(seen) == sorted(set(seen)) and len(seen) == 26      # fetched exactly once
    assert len(t.action_calls("txlist")) > 3                           # bisection happened
    assert all(len(json.loads(r.body_text)["result"]) < 10 for r in sink.records
               if r.endpoint == "etherscan:txlist" and r.status == "ok" and r.body_text.startswith('{"status": "1"'))
    batch = normalize_records(sink.records, cfg)
    value_legs = [l for l in batch.ledger if l.event_subtype == "native"]
    assert len(value_legs) == 26 and len({l.tx_hash for l in value_legs}) == 26
    assert len({l.ledger_id for l in batch.ledger}) == len(batch.ledger)
    cov = [c for c in batch.coverage if c.endpoint == "etherscan:txlist"]
    assert len(cov) == len([r for r in sink.records if r.endpoint == "etherscan:txlist"])
    assert "truncated" not in {c.status for c in cov}


def test_a10_single_block_over_cap_is_truncated():
    rows = [normal(i, 50, value=1) for i in range(1, 13)]             # 12 txs, one block, cap 10
    cfg = make_cfg(cap=10)
    _, sink = collect(cfg, FakeEtherscan({(1, "txlist"): rows}, head=100))
    batch = normalize_records(sink.records, cfg)
    cov = [c for c in batch.coverage if c.endpoint == "etherscan:txlist"]
    assert "truncated" in {c.status for c in cov}


def test_empty_window_is_empty_not_error():
    cfg = make_cfg()
    _, sink = collect(cfg, FakeEtherscan({}))
    batch = normalize_records(sink.records, cfg)
    hist = [c for c in batch.coverage if c.kind == "history"]
    assert len(hist) == ACTIONS and {c.status for c in hist} == {"empty"}
    assert all(c.rows == 0 for c in hist)


def test_unsupported_chain_names_the_chain_and_stops_requests():
    cfg = parse_config(cfg_text(chains=("ethereum = 1", "zksync = 324")).replace(
        "[evm.chains]", '[evm.native_symbols]\nzksync = "ETH"\n[evm.chains]'))
    # the wallet lists no networks here, so it is read on every configured chain (merge rule: a listed wallet is not)
    cfg = dataclasses.replace(cfg, wallets=tuple(dataclasses.replace(w, networks=()) for w in cfg.wallets))
    t = FakeEtherscan({}, unsupported_chains=(324,))
    em, sink = collect(cfg, t)
    batch = normalize_records(sink.records, cfg)
    uns = [c for c in batch.coverage if c.status == "unsupported" and c.kind == "history"]
    assert len(uns) == ACTIONS
    assert all("zksync" in c.error and "324" in c.error for c in uns)
    assert len([c for c in t.calls if c["chainid"] == "324"]) == 1       # only the head probe
    eth = [c for c in batch.coverage if c.scope.startswith("ethereum") and c.kind == "history"]
    assert {c.status for c in eth} == {"empty"}                           # other chain unaffected
    assert em.counts.get("unsupported") == ACTIONS + 1


def test_rate_limit_message_is_retried():
    cfg = make_cfg()
    limited = json.dumps({"status": "0", "message": "NOTOK", "result": "Max rate limit reached"})
    t = FakeEtherscan({}, script={(1, "txlist"): [(200, limited), (200, limited)]})
    _, sink = collect(cfg, t)
    assert len(t.action_calls("txlist")) == 3
    assert [r.status for r in sink.records if r.endpoint == "etherscan:txlist"] == ["ok"]


def test_http_error_is_error_row_and_run_continues():
    cfg = make_cfg()
    t = FakeEtherscan({}, script={(1, "tokentx"): [(500, "boom")] * 4})
    em, sink = collect(cfg, t)
    assert em.counts.get("error") == 1
    assert [r.status for r in sink.records if r.endpoint == "etherscan:token1155tx"] == ["ok"]


def test_request_budget_skips_the_rest():
    cfg = make_cfg(max_requests=3)
    t = FakeEtherscan({})
    em, sink = collect(cfg, t)
    assert len(t.calls) == 3
    assert em.counts["skipped"] == ACTIONS - 2          # head + 2 actions fetched


def test_a4_canary_key_appears_nowhere(tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    cfg = make_cfg()
    leak = json.dumps({"status": "0", "message": "NOTOK", "result": f"Invalid API Key {CANARY}"})
    t = FakeEtherscan({(1, "txlist"): [normal(1, 5, value=10**18)]},
                      script={(1, "tokentx"): [(200, leak)]})
    raw = tmp_path / "data" / "raw"
    store = RawStore(raw)
    em, _ = collect(cfg, t, sink=store)
    assert any(CANARY in u for u in t.urls)                     # the key did travel in the query
    recs = list(store.iter_records())
    batch = normalize_records(recs, cfg)
    blobs = [p.read_text() for p in (tmp_path / "data").rglob("*") if p.is_file()]
    assert blobs and not any(CANARY in b for b in blobs)
    assert "REDACTED" in "".join(blobs)
    assert CANARY not in caplog.text
    assert CANARY not in repr(em.errors) and CANARY not in repr(batch)
    assert CANARY not in json.dumps([r.params for r in recs])


def test_a4_transport_error_text_is_redacted():
    cfg = make_cfg()

    def boom(method, url, headers, body, timeout):
        raise OSError(f"connection reset for {url}")

    em, sink = collect(cfg, boom)
    assert em.counts.get("error", 0) > 0
    blob = json.dumps([(r.error, r.body_text, r.params) for r in sink.records]) + repr(em.errors)
    assert CANARY not in blob


def test_a1_normalization_is_idempotent():
    cfg = make_cfg()
    rows = [normal(1, 5, value=10**18, frm="0x" + "22" * 20, to="0x" + "11" * 20), normal(2, 9, value=3)]
    _, sink = collect(cfg, FakeEtherscan({(1, "txlist"): rows}))
    a = normalize_records(sink.records, cfg)
    b = normalize_records(list(reversed(sink.records)), cfg)
    assert [l.ledger_id for l in a.ledger] == [l.ledger_id for l in b.ledger]
    assert len({l.ledger_id for l in a.ledger}) == len(a.ledger)
