import json

import pytest

from portfolio.collect import run_collect
from portfolio.normalize import normalize_records
from portfolio.onchain.collector import plan_log_chunks


def go(kit, cfg, files, extra=(), url_rules=None, sleeps=None):
    t = kit.FakeTransport(rpc_files=files, rpc_extra=extra, url_rules=url_rules)
    sink = kit.MemorySink()
    sl = sleeps if sleeps is not None else []
    summary = run_collect(cfg, sink, "R1", None, exchange=False, onchain=True, now_ms=kit.NOW,
                          transport=t, sleep=sl.append)
    return t, sink, summary, normalize_records(sink.records, cfg)


def test_chunking_200k_blocks_over_30k():
    ch = plan_log_chunks(1_000_000, 200_000, 30_000)
    assert len(ch) == 7
    assert ch[0][0] == 800_001 and ch[-1][1] == 1_000_000
    assert all(b == a2 - 1 for (_, b), (a2, _) in zip(ch, ch[1:]))
    assert all(hi - lo + 1 <= 30_000 for lo, hi in ch)


def disc_cfg(kit):
    net = kit.make_network(discovery_blocks=200_000, logs_max_block_range=30_000)
    return kit.make_cfg(networks={"bsc": net})


def test_getlogs_403_unsupported_then_skipped(kit):
    t, sink, summary, batch = go(kit, disc_cfg(kit), ["getlogs_403", *kit.ALL_RPC])
    logs = [r for r in sink.records if r.endpoint == "rpc:eth_getLogs"]
    assert len(logs) == 14                                   # 7 chunks x 2 directions, one record each
    assert logs[0].status == "unsupported" and logs[0].http_status == 403
    assert all(r.status == "skipped" for r in logs[1:])
    assert sum(1 for p in t.rpc_payloads if p["method"] == "eth_getLogs") == 1
    cov = [c for c in batch.coverage if c.endpoint == "rpc:eth_getLogs"]
    assert [c.status for c in cov] == ["unsupported"] + ["skipped"] * 13
    assert {r.scope for r in logs} == {"bsc:main:in", "bsc:main:out"}


def test_getlogs_chunks_and_topics_and_discovery(kit):
    tok = "0x" + "ee" * 20
    nft = "0x" + "ff" * 20
    w_topic = "0x" + "0" * 24 + "11" * 20
    log3 = {"address": tok, "topics": ["0x" + "dd" * 32, "0x" + "0" * 64, w_topic], "data": "0x",
            "blockNumber": "0x2faf000"}
    log4 = {"address": nft, "topics": ["0x" + "dd" * 32, "0x" + "0" * 64, w_topic, "0x" + "0" * 64],
            "data": "0x", "blockNumber": "0x2faf010"}
    extra = [
        kit.rpc_entry("eth_getLogs", [log3, log4], times=1),
        kit.rpc_entry("eth_getLogs", []),
        kit.rpc_entry("eth_call", "0x" + format(7 * 10 ** 18, "064x"), to=tok, data_prefix="0x70a08231"),
        kit.rpc_entry("eth_call", "0x" + format(18, "064x"), to=tok, data_prefix="0x313ce567"),
        kit.rpc_entry("eth_call", "0x" + format(32, "064x") + format(3, "064x") + "414243".ljust(64, "0"),
                      to=tok, data_prefix="0x95d89b41"),
    ]
    t, sink, _, batch = go(kit, disc_cfg(kit), kit.ALL_RPC, extra)
    logs = [r for r in sink.records if r.endpoint == "rpc:eth_getLogs"]
    assert len(logs) == 14 and all(r.status == "ok" for r in logs)
    ranges = [(r.params["from_block"], r.params["to_block"]) for r in logs[::2]]
    assert len(set(ranges)) == 7 and ranges[0][0] == 0x2faf080 - 200_000 + 1 and ranges[-1][1] == 0x2faf080
    assert [r.params["direction"] for r in logs[:2]] == ["in", "out"]
    # topic filters: in = [T, null, pad(addr)], out = [T, pad(addr)]
    gl = [p for p in t.rpc_payloads if p["method"] == "eth_getLogs"]
    assert gl[0]["params"][0]["topics"] == ["0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef", None, w_topic]
    assert gl[1]["params"][0]["topics"] == ["0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef", w_topic]
    # only the 3-topic (ERC-20 shaped) log produced a discovered token; the 4-topic one was ignored
    disc = [r for r in sink.records if r.endpoint == "rpc:erc20_balanceOf" and r.params["discovered"]]
    assert [r.params["token"] for r in disc] == [tok]
    (b,) = [x for x in batch.balances if x.asset_id.endswith(tok)]
    assert b.asset == "ABC" and b.quantity == 7.0 and b.price_symbol is None
    assert set(b.labels) == {"DISCOVERED", "UNKNOWN_TOKEN", "ONCHAIN_METADATA"}
    assert not [x for x in batch.balances if x.asset_id.endswith(nft)]
    # proxy probe covers the discovered token too
    assert {r.params["token"] for r in sink.records if r.endpoint == "rpc:eip1967_check"} == {kit.USDT_BSC, tok}


def test_block_unavailable_skips_network_others_continue(kit):
    nets = {"bsc": kit.make_network(rpc_url="https://bad.example.invalid/x"),
            "ethereum": kit.make_network("ethereum", chain_id=1, native_symbol="ETH", native_price_symbol="ETH",
                                         rpc_url="https://good.example.invalid/x", lp_managers=(), tokens=())}
    cfg = kit.make_cfg(networks=nets)
    t, sink, summary, batch = go(kit, cfg, kit.ALL_RPC, url_rules={"bad.example": (500, "down")})
    bsc = [r for r in sink.records if r.scope.startswith("bsc")]
    assert bsc[0].endpoint == "rpc:eth_blockNumber" and bsc[0].status == "error"
    assert len(bsc) > 4 and all(r.status == "skipped" and r.error == "block number unavailable" for r in bsc[1:])
    eth = [r for r in sink.records if r.scope.startswith("ethereum")]
    assert [r.status for r in eth] == ["ok", "ok"] and eth[1].endpoint == "rpc:eth_getBalance"
    assert summary.aborted_sources == ("rpc:bsc",)
    assert [b.asset for b in batch.balances] == ["ETH"]
    assert not any(c.status == "ok" for c in batch.coverage if c.scope.startswith("bsc"))


def test_robinhood_429_then_200_absorbed(kit):
    net = kit.make_network("robinhood", chain_id=4663, native_symbol="ETH", native_price_symbol="ETH",
                           min_interval_ms=0, lp_managers=(), tokens=())
    cfg = kit.make_cfg(networks={"robinhood": net})
    sleeps = []
    t, sink, summary, batch = go(kit, cfg, ["rate_limited", *kit.ALL_RPC], sleeps=sleeps)
    assert summary.http_stats["http_429"] == 1 and summary.http_stats["retries"] == 1
    assert max(sleeps) >= 1.0
    first = sink.by(source="rpc")[0]
    assert first.endpoint == "rpc:eth_blockNumber" and first.status == "ok"
    assert sink.records[0].endpoint == "GET /api/v3/ticker/price"   # public ticker precedes on-chain
    assert summary.by_status.get("error", 0) == 0


def test_rpc_url_never_in_raw_records(kit):
    net = kit.make_network()
    cfg = kit.make_cfg(networks={"bsc": net})
    t, sink, summary, _ = go(kit, cfg, kit.ALL_RPC)
    assert "KEYSEGMENT" not in json.dumps([r.__dict__ for r in sink.records], default=str) + repr(summary)


def test_only_read_only_methods_are_sent(kit):
    t, *_ = go(kit, disc_cfg(kit), kit.ALL_RPC)
    assert {p["method"] for p in t.rpc_payloads} <= {"eth_blockNumber", "eth_getBalance", "eth_call",
                                                     "eth_getLogs", "eth_getStorageAt"}
    assert all(p["jsonrpc"] == "2.0" and isinstance(p["id"], int) for p in t.rpc_payloads)
    ids = [p["id"] for p in t.rpc_payloads]
    assert ids == sorted(ids) and len(set(ids)) == len(ids)


def test_proxy_probe_detects_impl_and_not_detected(kit):
    impl = "0x" + "0" * 24 + "ab" * 20
    extra = [kit.rpc_entry("eth_getStorageAt", impl)]
    _, sink, _, batch = go(kit, kit.make_cfg(), kit.ALL_RPC, extra)
    (cc,) = batch.contract_checks
    assert (cc.network, cc.token, cc.symbol, cc.result, cc.implementation) == \
        ("bsc", kit.USDT_BSC, "USDT", "eip1967_proxy", "0x" + "ab" * 20)
    _, sink, _, batch = go(kit, kit.make_cfg(), kit.ALL_RPC)
    assert [c.result for c in batch.contract_checks] == ["not_detected"]


def test_proxy_probe_disabled(kit):
    cfg = kit.make_cfg(networks={"bsc": kit.make_network(check_proxies=False)})
    _, sink, _, batch = go(kit, cfg, kit.ALL_RPC)
    assert not [r for r in sink.records if r.endpoint == "rpc:eip1967_check"] and not batch.contract_checks


def test_erc20_meta_for_unconfigured_token_symbols_sanitized(kit):
    # configured token without symbol/decimals -> read from chain; malicious symbol sanitized
    mal = "0x" + "a3" * 20
    from portfolio.types import TokenConfig
    net = kit.make_network(tokens=(TokenConfig(mal, None, None, None, kind="unknown"),), lp_managers=())
    cfg = kit.make_cfg(networks={"bsc": net})
    extra = [kit.rpc_entry("eth_call", "0x" + format(5 * 10 ** 18, "064x"), to=mal, data_prefix="0x70a08231")]
    _, sink, _, batch = go(kit, cfg, ["symbols", *kit.ALL_RPC], extra)
    (b,) = [x for x in batch.balances if x.asset_kind == "token"]
    assert b.asset == "<img src=x onerror=alert(1)>" and b.quantity == 5.0
    assert b.price_symbol is None and set(b.labels) == {"UNKNOWN_TOKEN", "ONCHAIN_METADATA"}
