"""Full fixture run: run_collect over every SPEC-002 5.12.4 / 5.13.4 fixture, then normalize."""
import json
from collections import Counter

import pytest

from portfolio.collect import run_collect
from portfolio.normalize import NORMALIZER_VERSION, normalize_records


def trades_override(query, n):
    if query.get("symbol") == "BTCUSDT":
        return None
    return 200, {}, []


@pytest.fixture(scope="module")
def pipeline(kit):
    t = kit.FakeTransport(rpc_files=kit.ALL_RPC,
                          binance_overrides={("GET", "/api/v3/myTrades"): trades_override})
    cfg = kit.make_cfg()
    sink = kit.MemorySink()
    summary = run_collect(cfg, sink, "20251201T000000Z", kit.creds, now_ms=kit.NOW, transport=t,
                          sleep=lambda s: None)
    batch = normalize_records(sink.records, cfg)
    return t, cfg, sink, summary, batch


def test_one_record_per_binance_request(pipeline):
    t, _, sink, _, _ = pipeline
    bn = [r for r in sink.records if r.source.startswith("binance")]
    assert len(bn) == len(t.binance_calls)            # AC6: one record per request, no retries here
    assert all(r.status == "ok" for r in bn), [(r.endpoint, r.error) for r in bn if r.status != "ok"]


def test_seq_unique_and_ascending_per_source(pipeline):
    _, _, sink, _, _ = pipeline
    for src in {r.source for r in sink.records}:
        seqs = [r.seq for r in sink.records if r.source == src]
        assert seqs == sorted(seqs) and len(set(seqs)) == len(seqs)


def test_summary(pipeline):
    _, _, sink, summary, _ = pipeline
    assert summary.records_written == len(sink.records)
    assert sum(summary.by_status.values()) == len(sink.records)
    assert summary.http_stats["requests"] > 0 and summary.aborted_sources == ()
    assert summary.errors == ()


def test_expected_endpoints_present(pipeline):
    _, _, sink, _, _ = pipeline
    eps = Counter(r.endpoint for r in sink.records)
    for e in ["GET /api/v3/time", "GET /api/v3/ticker/price", "GET /api/v3/klines", "GET /api/v3/account",
              "POST /sapi/v1/asset/get-funding-asset", "GET /fapi/v3/account", "GET /fapi/v3/positionRisk",
              "GET /sapi/v1/simple-earn/flexible/list", "GET /api/v3/myTrades", "rpc:eth_blockNumber",
              "rpc:eth_getBalance", "rpc:erc20_balanceOf", "rpc:lp_enumerate", "rpc:lp_position",
              "rpc:eip1967_check"]:
        assert eps[e] >= 1, e
    assert eps["rpc:eip1967_check"] == 1       # only USDT has a balance > 0
    flex = [r for r in sink.records if r.endpoint.endswith("flexible/history/rewardsRecord")]
    assert {r.scope for r in flex} == {"flexible:BONUS", "flexible:REALTIME", "flexible:REWARDS"}
    # SPEC-003: symbols also come from assets seen in history; held+listed pairs are still planned
    assert {"BTC/USDT", "BNB/USDT"} <= {r.scope for r in sink.by(endpoint="GET /api/v3/myTrades")}
    assert [r.scope for r in sink.by(endpoint="GET /api/v3/klines")] == ["ETHUSDT"]


def test_raw_params_sanitized_everywhere(pipeline):
    _, _, sink, _, _ = pipeline
    for r in sink.records:
        assert not ({k.lower() for k in r.params} & {"signature", "timestamp", "recvwindow", "apikey"})
        json.dumps(r.params)


def test_coverage_one_per_record(pipeline):
    _, _, sink, _, batch = pipeline
    assert len(batch.coverage) == len(sink.records)
    assert {c.raw_ref for c in batch.coverage} == {r.raw_ref for r in sink.records}
    assert not batch.issues, batch.issues
    st = Counter(c.status for c in batch.coverage)
    assert st["error"] == 0 and st["ok"] > 0


def test_balances(pipeline):
    *_, batch = pipeline
    b = {(r.account, r.asset, r.asset_kind): r for r in batch.balances}
    assert b[("binance:spot", "BTC", "token")].quantity == 0.01
    assert ("binance:spot", "LDUSDT", "token") not in b             # LD shadow dropped
    assert b[("binance:spot", "LDO", "token")].quantity == 5.0       # real token kept
    assert b[("binance:spot", "LDO", "token")].labels == ()
    assert b[("binance:funding", "USDT", "token")].quantity == 50.0
    assert b[("binance:earn_flex", "USDT", "token")].quantity == 100.0
    assert b[("binance:earn_locked", "BNB", "token")].quantity_dec == "1.5"
    assert b[("binance:usdm", "USDT", "token")].quantity == 200.0
    pnl = b[("binance:usdm", "USDT", "unrealized_pnl")]
    assert pnl.quantity == -3.5 and pnl.price_symbol == "USDT" and pnl.asset_id == "binance:USDT"
    assert all(r.price_symbol == r.asset for r in batch.balances if r.venue == "binance")
    # on-chain wallet
    assert b[("web3:bsc:main", "BNB", "native")].quantity_dec == "1.5"
    assert b[("web3:bsc:main", "BNB", "native")].asset_id == "native:56"
    assert b[("web3:bsc:main", "USDT", "token")].quantity == 100.0


def test_ledger_legs(pipeline):
    *_, batch = pipeline
    by = lambda et, sub=None: [l for l in batch.ledger if l.event_type == et and (sub is None or l.event_subtype == sub)]
    (dep,) = by("deposit")
    assert (dep.asset, dep.quantity, dep.account, dep.leg_role, dep.ts_event, dep.ts_source_field) == \
        ("ETH", 0.5, "binance:spot", "principal", 1764547200000, "insertTime")
    assert dep.labels == () and dep.tx_hash == "0xdef..."
    (wd,) = by("withdrawal")
    assert wd.quantity == -100.0 and wd.counterparty == "0x123..." and wd.ts_source_field == "completeTime"
    (fee,) = by("fee", "withdraw_fee")
    assert fee.quantity == -1.0 and fee.leg_role == "fee" and fee.event_group_id == wd.event_group_id
    (ff,) = by("funding")
    assert (ff.quantity, ff.event_subtype, ff.leg_role, ff.account) == (-0.0123, "funding_fee", "funding", "binance:usdm")
    (unk,) = by("unknown")
    assert unk.event_subtype == "some_new_type" and unk.labels == ("UNDECODED",)
    assert {l.event_subtype for l in by("interest")} == {"earn_flex_realtime", "earn_locked"}
    trade = {l.asset + ":" + l.leg_role: l for l in batch.ledger if l.event_group_id and l.symbol == "BTCUSDT"}
    assert trade["BTC:principal"].quantity == 0.01
    assert trade["USDT:counter"].quantity == -600.0
    assert trade["BNB:fee"].quantity == -0.0005 and trade["BNB:fee"].event_subtype == "spot_commission"
    assert trade["BTC:principal"].price_hint == 60000.0 and trade["BTC:principal"].trade_id == "28457"
    assert len({l.ledger_id for l in batch.ledger}) == len(batch.ledger)
    assert all(l.normalizer_version == NORMALIZER_VERSION and len(l.raw_sha256) == 64 for l in batch.ledger)


def test_perp_prices_rates(pipeline):
    *_, batch = pipeline
    (p,) = batch.perp_positions
    assert (p.symbol, p.position_amt, p.entry_price, p.mark_price, p.unrealized_pnl, p.notional,
            p.margin_asset, p.position_side) == ("BTCUSDT", 0.002, 60000.0, 58250.0, -3.5, 116.5, "USDT", "BOTH")
    assert p.leverage is None and p.liquidation_price is None
    tick = {q.symbol: q for q in batch.prices if q.price_source == "binance_ticker"}
    assert tick["BTCUSDT"].price == 60000.0 and tick["USDCUSDT"].price == 0.9998
    (k,) = [q for q in batch.prices if q.price_source == "binance_kline_1d"]
    assert (k.symbol, k.ts_price, k.price) == ("ETHUSDT", 1764547200000, 3000.5)
    (e,) = batch.earn_rates
    assert (e.asset, e.product_id, e.apr, e.can_purchase) == ("USDT", "USDT001", 0.0475, True)
    assert json.loads(e.tiers_json) == {"0-200USDT": "0.05"}


def test_pinned_block_in_every_call(pipeline):
    t, *_ = pipeline
    pinned = hex(0x2faf080)
    for p in t.rpc_payloads:
        if p["method"] == "eth_call":
            assert p["params"][1] == pinned
        elif p["method"] in ("eth_getBalance", "eth_getStorageAt"):
            assert p["params"][-1] == pinned


def test_determinism(pipeline, kit):
    _, cfg, sink, _, batch = pipeline
    assert normalize_records(sink.records, cfg) == batch
    assert normalize_records(list(reversed(sink.records)), cfg) == batch


def test_ld_shadow_kept_when_flex_not_ok(kit):
    t = kit.FakeTransport(binance_overrides={
        ("GET", "/sapi/v1/simple-earn/flexible/position"): lambda q, n: (500, {}, "err")})
    cfg = kit.make_cfg(networks={}, wallets=())
    sink = kit.MemorySink()
    run_collect(cfg, sink, "R1", kit.creds, onchain=False, now_ms=kit.NOW, transport=t, sleep=lambda s: None)
    batch = normalize_records(sink.records, cfg)
    ld = {r.asset: r for r in batch.balances if r.account == "binance:spot" and r.asset.startswith("LD")}
    assert set(ld) == {"LDUSDT", "LDO"}
    assert all("LD_SHADOW_KEPT" in r.labels for r in ld.values())


def test_malformed_items_become_issues(kit):
    t = kit.FakeTransport(binance_overrides={("GET", "/api/v3/account"): lambda q, n: (200, {}, {
        "balances": [{"asset": "BTC", "free": "abc", "locked": "0"}, {"asset": "ETH", "free": "1", "locked": "0"},
                     {"free": "1", "locked": "0"}]})})
    cfg = kit.make_cfg(networks={}, wallets=())
    sink = kit.MemorySink()
    run_collect(cfg, sink, "R1", kit.creds, onchain=False, now_ms=kit.NOW, transport=t, sleep=lambda s: None)
    batch = normalize_records(sink.records, cfg)
    assert [r.asset for r in batch.balances if r.account == "binance:spot"] == ["ETH"]
    assert len([i for i in batch.issues if i.severity == "warn"]) == 2


def test_unparsable_ok_body_becomes_error_coverage(kit):
    t = kit.FakeTransport(binance_overrides={("GET", "/api/v3/account"): lambda q, n: (200, {}, "not json")})
    cfg = kit.make_cfg(networks={}, wallets=())
    sink = kit.MemorySink()
    run_collect(cfg, sink, "R1", kit.creds, onchain=False, now_ms=kit.NOW, transport=t, sleep=lambda s: None)
    batch = normalize_records(sink.records, cfg)
    cov = [c for c in batch.coverage if c.endpoint == "GET /api/v3/account"]
    assert len(cov) == 1 and cov[0].status == "error"
