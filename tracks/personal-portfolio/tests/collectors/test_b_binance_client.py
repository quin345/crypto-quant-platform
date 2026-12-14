import json
from urllib.parse import parse_qsl, urlsplit

import pytest

from portfolio.binance.client import BinanceClient, build_signed_query, sign
from portfolio.binance.endpoints import next_page_params, ENDPOINTS, plan_windows
from portfolio.collect import run_collect
from portfolio.net.http import HttpClient
from portfolio.types import CollectAbort

DOC_SECRET = "NhqPtmdSJYdKjVHjA7PZj4Mge3R5YNiP1e3UZjInClVN65XAbvqqM6A7H5fATj0j"
DOC_QUERY = ("symbol=LTCBTC&side=BUY&type=LIMIT&timeInForce=GTC&quantity=1&price=0.1"
             "&recvWindow=5000&timestamp=1499827319559")
DOC_SIG = "c8db56825ae71d6d79447849e617115f4a920fa2acdcab2b053c4b2838bd6b71"


def test_signing_vector():
    assert sign(DOC_SECRET, DOC_QUERY) == DOC_SIG


def test_build_signed_query_matches_vector():
    q = build_signed_query({"symbol": "LTCBTC", "side": "BUY", "type": "LIMIT", "timeInForce": "GTC",
                            "quantity": 1, "price": "0.1"}, recv_window_ms=5000,
                           timestamp_ms=1499827319559, secret=DOC_SECRET)
    assert q[-1] == ("signature", DOC_SIG)
    assert [k for k, _ in q[-3:]] == ["recvWindow", "timestamp", "signature"]


def mk_client(kit, transport, creds=True, cfg=None):
    clk = kit.FakeClock()
    http = HttpClient(min_interval_ms=0, max_retries=1, timeout_s=5, transport=transport,
                      sleep=clk.sleep, clock=clk.now)
    c = BinanceClient(cfg or kit.make_binance_cfg(), kit.creds if creds else None, http,
                      clock_ms=lambda: 1_700_000_000_000, sleep=clk.sleep)
    return c, clk


def test_signed_url_and_header(kit):
    t = kit.FakeTransport()
    c, _ = mk_client(kit, t)
    res = c.signed_request("GET", "https://api.binance.com", "/api/v3/account", {"omitZeroBalances": "true"})
    assert res.status == "ok"
    method, url, hdrs, body = t.calls[0]
    assert url.startswith("https://api.binance.com/api/v3/account?omitZeroBalances=true&recvWindow=5000&timestamp=")
    assert "&signature=" in url and url.rsplit("&signature=", 1)[1].isalnum()
    assert len(url.rsplit("&signature=", 1)[1]) == 64
    assert hdrs["X-MBX-APIKEY"] == kit.API_KEY and body is None
    # the signature verifies against the query without it
    q = url.split("?", 1)[1].rsplit("&signature=", 1)[0]
    assert sign(kit.SECRET, q) == url.rsplit("&signature=", 1)[1]


def test_post_sends_params_in_query_empty_body(kit):
    t = kit.FakeTransport()
    c, _ = mk_client(kit, t)
    c.signed_request("POST", "https://api.binance.com", "/sapi/v1/asset/get-funding-asset", {})
    method, url, _, body = t.calls[0]
    assert method == "POST" and "signature=" in url and body is None


def test_time_sync_offset_and_1021_retry(kit):
    seen = []

    def account(query, n):
        seen.append(int(query["timestamp"]))
        if n == 1:
            return 400, {}, {"code": -1021, "msg": "Timestamp for this request is outside of the recvWindow."}
        return None

    t = kit.FakeTransport(binance_overrides={("GET", "/api/v3/account"): account,
                                             ("GET", "/api/v3/time"): lambda q, n: (200, {}, {"serverTime": 1_700_000_005_000})})
    c, _ = mk_client(kit, t)
    res = c.signed_request("GET", "https://api.binance.com", "/api/v3/account", {})
    assert res.status == "ok"
    assert seen[0] == 1_700_000_000_000 and seen[1] == 1_700_000_005_000   # resynced offset applied
    assert c.offset_ms == 5000


def test_time_sync_failure_offset_zero(kit):
    t = kit.FakeTransport(binance_overrides={("GET", "/api/v3/time"): lambda q, n: (500, {}, "x")})
    c, _ = mk_client(kit, t)
    res = c.sync_time("https://api.binance.com")
    assert res.status == "error" and c.offset_ms == 0


def test_futures_v3_404_falls_back_to_v2(kit):
    t = kit.FakeTransport(binance_overrides={
        ("GET", "/fapi/v3/account"): lambda q, n: (404, {}, {"code": -5, "msg": "nf"}),
        ("GET", "/fapi/v2/account"): lambda q, n: (200, {}, {"assets": []})})
    c, _ = mk_client(kit, t)
    res = c.signed_request("GET", "https://fapi.binance.com", "/fapi/v3/account", {},
                           fallback_path="/fapi/v2/account")
    assert res.status == "ok" and res.path == "/fapi/v2/account"


def test_other_4xx_message_scrubbed_and_no_auth_block(kit):
    t = kit.FakeTransport(binance_overrides={("GET", "/api/v3/account"): lambda q, n: (
        400, {}, {"code": -1100, "msg": "Illegal characters from ip 1.2.3.4 " + "x" * 300})})
    c, _ = mk_client(kit, t)
    res = c.signed_request("GET", "https://api.binance.com", "/api/v3/account", {})
    assert res.status == "error" and res.error.startswith("HTTP 400 code -1100: ")
    assert "1.2.3.4" not in res.error and len(res.error) < 260
    assert c.auth_error is None


def test_weight_throttle_sleeps_to_minute_boundary(kit):
    t = kit.FakeTransport(binance_overrides={("GET", "/api/v3/account"): lambda q, n: (
        200, {"X-MBX-USED-WEIGHT-1M": "5000"}, {"balances": []})})
    c, clk = mk_client(kit, t)
    c.signed_request("GET", "https://api.binance.com", "/api/v3/account", {})
    assert len(clk.sleeps) == 1 and 0 < clk.sleeps[0] <= 60.6


def test_paging_helpers():
    ep = ENDPOINTS["deposits"]
    assert next_page_params(ep, {"offset": 0, "limit": 1000}, [{}] * 999) is None
    assert next_page_params(ep, {"offset": 0, "limit": 1000}, [{}] * 1000)["offset"] == 1000
    inc = ENDPOINTS["fut_income"]
    nxt = next_page_params(inc, {"startTime": 1, "endTime": 9}, [{"time": 5}, {"time": 7}] + [{"time": 3}] * 998)
    assert nxt["startTime"] == 8


# ------------------------------------------------------------------ planner
def test_planner_90d_7d_windows():
    now = 1_800_000_000_000
    w = plan_windows(now, 90, 7)
    assert len(w) == 13
    assert w[0][0] == now - 90 * 86_400_000 and w[-1][1] == now
    for (s1, e1), (s2, e2) in zip(w, w[1:]):
        assert s2 == e1 + 1
    assert all(e - s + 1 <= 7 * 86_400_000 for s, e in w)


def run_binance(kit, transport, creds=True, cfg=None, exchange=True, onchain=False):
    sink = kit.MemorySink()
    clk = kit.FakeClock()
    summary = run_collect(cfg or kit.make_cfg(networks={}, wallets=()), sink, "R1",
                          kit.creds if creds else None, exchange=exchange, onchain=onchain,
                          now_ms=kit.NOW, transport=transport, sleep=clk.sleep)
    return sink, summary


def test_exact_limit_pages_paginate(kit):
    def deposits(query, n):
        rows = [{"id": f"d{n}-{i}", "amount": "1", "coin": "ETH", "status": 1,
                 "insertTime": kit.NOW - 1000, "walletType": 0} for i in range(1000 if n == 1 else 0)]
        return 200, {}, rows

    t = kit.FakeTransport(binance_overrides={("GET", "/sapi/v1/capital/deposit/hisrec"): deposits})
    cfg = kit.make_cfg(networks={}, wallets=(), binance=kit.make_binance_cfg(history_lookback_days=10,
                       window_days={"deposits": 90, "withdrawals": 90, "futures_income": 7,
                                    "earn_flexible_rewards": 30, "earn_locked_rewards": 30}))
    sink, _ = run_binance(kit, t, cfg=cfg)
    dep = sink.by(endpoint="GET /sapi/v1/capital/deposit/hisrec")
    assert len(dep) == 2                      # full page, then an empty page ends the window
    assert [r.params["offset"] for r in dep] == [0, 1000]
    assert not any(r.truncated for r in dep)
    assert dep[0].window_start_ms == dep[1].window_start_ms


def test_max_pages_per_window_truncates(kit):
    def always_full(query, n):
        return 200, {}, [{"id": f"d{n}-{i}", "amount": "1", "coin": "ETH", "status": 1,
                          "insertTime": 1, "walletType": 0} for i in range(1000)]

    t = kit.FakeTransport(binance_overrides={("GET", "/sapi/v1/capital/deposit/hisrec"): always_full})
    cfg = kit.make_cfg(networks={}, wallets=(), binance=kit.make_binance_cfg(
        max_pages_per_window=3, history_lookback_days=10))
    sink, _ = run_binance(kit, t, cfg=cfg)
    dep = sink.by(endpoint="GET /sapi/v1/capital/deposit/hisrec")
    assert len(dep) == 3 and [r.truncated for r in dep] == [False, False, True]


# ------------------------------------------------------------------ auth / creds / ban
def test_auth_failure_aborts_remaining_signed_ticker_still_ok(kit):
    t = kit.FakeTransport(binance_overrides={("GET", "/api/v3/account"): lambda q, n: (
        401, {}, {"code": -2015, "msg": "Invalid API-key, IP, or permissions for action, request ip: 9.9.9.9"})})
    sink, summary = run_binance(kit, t)
    ticker = sink.by(endpoint="GET /api/v3/ticker/price")
    assert len(ticker) == 1 and ticker[0].status == "ok"
    gate, *signed = sink.by(source="binance_signed")      # SPEC-003: the key gate is the first signed call
    assert gate.endpoint == "GET /sapi/v1/account/apiRestrictions" and gate.status == "ok"
    assert signed[0].status == "error" and signed[0].error.startswith("auth failed (code -2015)")
    assert "9.9.9.9" not in signed[0].error
    assert len(signed) > 5 and all(r.status == "skipped" for r in signed[1:])
    assert all(r.error == signed[0].error for r in signed[1:])
    assert not any(c[1] == "/sapi/v1/capital/deposit/hisrec" for c in t.binance_calls)
    assert summary.by_status["error"] == 1 and summary.by_status["skipped"] == len(signed) - 1


def test_no_credentials_all_signed_skipped(kit):
    t = kit.FakeTransport()
    sink, _ = run_binance(kit, t, creds=False)
    signed = sink.by(source="binance_signed")
    assert signed and all(r.status == "skipped" and r.error == "no credentials" for r in signed)
    assert not any(c[3].get("X-MBX-APIKEY") for c in t.binance_calls)
    assert sink.by(endpoint="GET /api/v3/ticker/price")[0].status == "ok"
    assert not sink.by(endpoint="GET /api/v3/time")       # no time sync without credentials


def test_418_skips_rest_then_aborts(kit):
    t = kit.FakeTransport(binance_overrides={("GET", "/sapi/v1/simple-earn/flexible/position"):
                                             lambda q, n: (418, {}, "banned")})
    sink = kit.MemorySink()
    with pytest.raises(CollectAbort):
        run_collect(kit.make_cfg(networks={}, wallets=()), sink, "R1", kit.creds, exchange=True,
                    onchain=False, now_ms=kit.NOW, transport=t, sleep=lambda s: None)
    banned = [r for r in sink.records if r.http_status == 418]
    assert len(banned) == 1 and banned[0].status == "error"
    idx = sink.records.index(banned[0])
    after = sink.records[idx + 1:]
    assert after and all(r.status == "skipped" for r in after)
    n_calls = len(t.binance_calls)
    assert t.binance_calls[-1][1] == "/sapi/v1/simple-earn/flexible/position"
    assert n_calls == sum(1 for r in sink.records[: idx + 1])
    # forbidden keys never reach records
    for r in sink.records:
        assert not any(k.lower() in ("signature", "timestamp", "recvwindow") for k in r.params)


def test_records_never_contain_secrets(kit):
    t = kit.FakeTransport()
    sink, summary = run_binance(kit, t)
    blob = json.dumps([r.__dict__ for r in sink.records], default=str) + repr(summary)
    assert kit.SECRET not in blob and kit.API_KEY not in blob and "signature" not in blob.lower()


def test_logs_never_contain_secrets(kit, caplog):
    t = kit.FakeTransport(rpc_files=kit.ALL_RPC)
    with caplog.at_level("DEBUG"):
        run_binance(kit, t, cfg=kit.make_cfg(), onchain=True)
    low = caplog.text.lower()
    assert kit.SECRET.lower() not in low and kit.API_KEY.lower() not in low and "signature=" not in low
    assert kit.WALLET not in caplog.text


def test_auth_failure_on_futures_host_does_not_block_spot_host(kit):
    t = kit.FakeTransport(binance_overrides={
        ("GET", "/fapi/v3/account"): lambda q, n: (401, {}, {"code": -2015, "msg": "Invalid API-key, IP, or permissions"}),
        ("GET", "/api/v3/account"): lambda q, n: (200, {}, {"balances": []})})
    c, _ = mk_client(kit, t)
    fut = c.signed_request("GET", "https://fapi.binance.com", "/fapi/v3/account", {})
    assert fut.status == "error" and fut.error.startswith("auth failed")
    again = c.signed_request("GET", "https://fapi.binance.com", "/fapi/v1/income", {})
    assert again.status == "skipped" and again.error.startswith("auth failed")       # futures stays blocked
    spot = c.signed_request("GET", "https://api.binance.com", "/api/v3/account", {})
    assert spot.status == "ok"                                                         # spot is not
    assert c.auth_error_for("https://fapi.binance.com") and c.auth_error_for("https://api.binance.com") is None
