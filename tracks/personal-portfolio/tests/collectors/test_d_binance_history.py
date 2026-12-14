"""WP-D collectors (SPEC-003 A2-A6, A16): key gate, symbol discovery, windows, budget, coverage.
Offline only: FakeTransport + synthetic fixtures."""
import json
import logging

import pytest

from portfolio.binance.endpoints import DAY_MS, ENDPOINTS, plan_windows_from, walk_back_windows
from portfolio.binance.restrictions import KeyNotReadOnlyError, check_read_only, evaluate_restrictions
from portfolio.binance.symbols import parse_exchange_info, plan_spot_symbols
from portfolio.binance.collector import split_symbol
from portfolio.collect import run_collect
from portfolio.config import parse_config
from portfolio.normalize import normalize_records
from portfolio.types import BinanceHistoryConfig, CollectAbort, ConfigError

READ_ONLY = {"ipRestrict": True, "enableReading": True, "enableWithdrawals": False,
             "enableInternalTransfer": False, "enableMargin": False, "enableFutures": False,
             "permitsUniversalTransfer": False, "enableVanillaOptions": False,
             "enableSpotAndMarginTrading": False}
RESTR = ("GET", "/sapi/v1/account/apiRestrictions")
HISTORY_PATHS = ("/sapi/v1/capital/deposit/hisrec", "/fapi/v1/income", "/api/v3/myTrades",
                 "/sapi/v1/convert/tradeFlow", "/sapi/v1/dci/product/positions", "/api/v3/account")


def run(kit, transport, *, hist=None, creds=True, **bkw):
    cfg = kit.make_cfg(networks={}, wallets=(), binance=kit.make_binance_cfg(
        history=hist or BinanceHistoryConfig(), **bkw))
    sink = kit.MemorySink()
    summary = run_collect(cfg, sink, "R1", kit.creds if creds else None, onchain=False, now_ms=kit.NOW,
                          transport=transport, sleep=lambda s: None)
    return cfg, sink, summary


def restrictions(body):
    return {RESTR: lambda q, n: (200, {}, body)}


# ------------------------------------------------------------------ A3: key gate
@pytest.mark.parametrize("field", ["enableWithdrawals", "enableSpotAndMarginTrading", "enableFutures",
                                   "enableMargin", "enableInternalTransfer", "permitsUniversalTransfer"])
def test_a3_key_with_dangerous_permission_stops_before_any_history_call(kit, field):
    t = kit.FakeTransport(binance_overrides=restrictions({**READ_ONLY, field: True}))
    with pytest.raises(CollectAbort) as ei:
        run(kit, t)
    assert field in str(ei.value)
    paths = [c[1] for c in t.binance_calls]
    assert not set(paths) & set(HISTORY_PATHS)
    signed = [c for c in t.binance_calls if c[3].get("X-MBX-APIKEY")]
    assert [c[1] for c in signed] == ["/sapi/v1/account/apiRestrictions"]
    for v in (kit.SECRET, kit.API_KEY):
        assert v not in str(ei.value)


def test_a3_read_only_key_passes_and_history_runs(kit):
    t = kit.FakeTransport(binance_overrides=restrictions(READ_ONLY))
    _, sink, _ = run(kit, t)
    gate = sink.by(endpoint="GET /sapi/v1/account/apiRestrictions")
    assert len(gate) == 1 and gate[0].status == "ok"
    assert sink.records.index(gate[0]) < sink.records.index(sink.by(endpoint="GET /api/v3/account")[0])
    assert sink.by(endpoint="GET /sapi/v1/capital/deposit/hisrec")


@pytest.mark.parametrize("body", [
    [], "nope", {}, {"enableReading": True},                          # unknown shapes
    {**READ_ONLY, "enableWithdrawals": "false"},                       # not a real boolean
    {**READ_ONLY, "enableSomethingNew": True},                         # unknown capability
    {k: v for k, v in READ_ONLY.items() if k != "enableFutures"},      # required field missing
])
def test_a3_unknown_shapes_are_treated_as_not_read_only(kit, body):
    t = kit.FakeTransport(binance_overrides=restrictions(body))
    with pytest.raises(CollectAbort):
        run(kit, t)
    assert not [c for c in t.binance_calls if c[1] in HISTORY_PATHS]


def test_a3_unverifiable_key_is_refused(kit):
    t = kit.FakeTransport(binance_overrides={RESTR: lambda q, n: (500, {}, {"code": -1, "msg": "boom"})})
    with pytest.raises(CollectAbort, match="cannot verify"):
        run(kit, t)


def test_a3_gate_can_only_get_stricter(kit):
    assert evaluate_restrictions(READ_ONLY) == []
    assert evaluate_restrictions(READ_ONLY, ("enableReading",)) == ["enableReading"]
    assert evaluate_restrictions({**READ_ONLY, "ipRestrict": False}, (), True) == \
        ["ipRestrict (key is not IP-restricted)"]
    # nothing in config can allow a permission: no key of BinanceHistoryConfig mentions allow/ignore
    assert not [f for f in BinanceHistoryConfig.__dataclass_fields__ if "allow" in f or "ignore" in f]
    t = kit.FakeTransport(binance_overrides=restrictions({**READ_ONLY, "ipRestrict": False}))
    with pytest.raises(CollectAbort, match="ipRestrict"):
        run(kit, t, hist=BinanceHistoryConfig(gate_require_ip_restrict=True))


def test_check_read_only_raises_the_specific_error(kit):
    from portfolio.binance.client import BinanceClient
    from portfolio.net.http import HttpClient, RecordEmitter
    t = kit.FakeTransport(binance_overrides=restrictions({**READ_ONLY, "enableMargin": True}))
    cfg = kit.make_cfg(networks={}, wallets=())
    http = HttpClient(min_interval_ms=0, max_retries=1, timeout_s=5.0, transport=t, sleep=lambda s: None)
    client = BinanceClient(cfg.binance, kit.creds, http, clock_ms=lambda: kit.NOW)
    sig = RecordEmitter(kit.MemorySink(), "R1", "binance_signed", lambda: kit.NOW)
    with pytest.raises(KeyNotReadOnlyError, match="enableMargin"):
        check_read_only(cfg, client, sig)


def test_gate_failure_is_a_coverage_error_row(kit):
    t = kit.FakeTransport(binance_overrides=restrictions({**READ_ONLY, "enableWithdrawals": True}))
    sink = kit.MemorySink()
    cfg = kit.make_cfg(networks={}, wallets=())
    with pytest.raises(CollectAbort):
        run_collect(cfg, sink, "R1", kit.creds, onchain=False, now_ms=kit.NOW, transport=t,
                    sleep=lambda s: None)
    (g,) = sink.by(endpoint="GET /sapi/v1/account/apiRestrictions")
    assert g.status == "error" and "enableWithdrawals" in g.error


# ------------------------------------------------------------------ A2: no credentials
def test_a2_no_credentials_every_binance_signed_source_is_skipped(kit):
    t = kit.FakeTransport()
    _, sink, _ = run(kit, t, creds=False)
    signed = sink.by(source="binance_signed")
    assert signed and all(r.status == "skipped" and r.error == "no credentials" for r in signed)
    eps = {r.endpoint for r in signed}
    for e in ("GET /sapi/v1/account/apiRestrictions", "GET /sapi/v1/convert/tradeFlow",
              "GET /sapi/v1/dci/product/positions", "GET /fapi/v1/userTrades",
              "GET /sapi/v1/fiat/orders", "GET /sapi/v1/asset/dribblet"):
        assert e in eps, e
    assert not [c for c in t.binance_calls if c[3].get("X-MBX-APIKEY")]
    b = normalize_records(sink.records, kit.make_cfg())
    assert {c.status for c in b.coverage if c.source == "binance_signed"} == {"skipped"}


# ------------------------------------------------------------------ A4: canary
def test_a4_canary_secret_in_no_record_log_error_or_summary(kit, caplog):
    def echo(q, n):                        # a hostile server echoing the credentials back in an error
        return 400, {}, {"code": -1100, "msg": f"bad {kit.SECRET} {kit.API_KEY} "}
    t = kit.FakeTransport(binance_overrides={("GET", "/sapi/v1/convert/tradeFlow"): echo,
                                             RESTR: lambda q, n: (200, {}, READ_ONLY)})
    with caplog.at_level(logging.DEBUG):
        _, sink, summary = run(kit, t)
    for r in sink.records:
        assert not ({k.lower() for k in r.params} & {"signature", "timestamp", "recvwindow", "apikey"})
    # even a server echoing the credentials back leaves them out of records, summary and logs
    ours = json.dumps([r.__dict__ for r in sink.records], default=str) + repr(summary) + caplog.text
    for v in (kit.SECRET, kit.API_KEY):
        assert v not in ours
    assert not [c for c in t.calls if kit.SECRET in c[1] or kit.SECRET in str(c[3])]   # secret never sent
    assert "REDACTED" in sink.by(endpoint="GET /sapi/v1/convert/tradeFlow")[0].body_text


def test_a4_canary_not_in_gate_failure_message_or_logs(kit, caplog):
    t = kit.FakeTransport(binance_overrides=restrictions({**READ_ONLY, "enableFutures": True}))
    with caplog.at_level(logging.DEBUG), pytest.raises(CollectAbort) as ei:
        run(kit, t)
    for v in (kit.SECRET, kit.API_KEY):
        assert v not in str(ei.value) and v not in caplog.text
    assert "signature=" not in caplog.text.lower()


# ------------------------------------------------------------------ A5: symbol discovery
def test_a5_delisted_pair_from_deposit_history_is_probed(kit):
    def deposits(q, n):
        return 200, {}, [{"id": "d9", "amount": "5", "coin": "LUNA", "status": 1, "insertTime": kit.NOW - 5,
                          "walletType": 0, "txId": "0x1"}] if n == 1 else []
    t = kit.FakeTransport(binance_overrides={("GET", "/sapi/v1/capital/deposit/hisrec"): deposits})
    _, sink, _ = run(kit, t)
    scopes = {r.scope for r in sink.by(endpoint="GET /api/v3/myTrades")}
    assert {"LUNA/USDT", "LUNA/BTC", "LUNA/BNB"} <= scopes       # not in exchangeInfo, still probed
    assert sink.by(endpoint="GET /api/v3/exchangeInfo")


def test_a5_discovery_can_be_switched_off(kit):
    def deposits(q, n):
        return 200, {}, [{"id": "d9", "amount": "5", "coin": "LUNA", "status": 1, "insertTime": kit.NOW - 5,
                          "walletType": 0}] if n == 1 else []
    t = kit.FakeTransport(binance_overrides={("GET", "/sapi/v1/capital/deposit/hisrec"): deposits})
    _, sink, _ = run(kit, t, hist=BinanceHistoryConfig(discover_from_history=False))
    assert not [r for r in sink.by(endpoint="GET /api/v3/myTrades") if r.scope.startswith("LUNA")]


def test_symbol_plan_unit():
    info = json.dumps({"symbols": [{"symbol": "ETHUSDT", "baseAsset": "ETH", "quoteAsset": "USDT"},
                                   {"symbol": "ETHBTC", "baseAsset": "ETH", "quoteAsset": "BTC"},
                                   {"junk": 1}]})
    listed = parse_exchange_info(info)
    assert listed == {"ETHUSDT": ("ETH", "USDT"), "ETHBTC": ("ETH", "BTC")}
    plan = plan_spot_symbols(assets=["ETH", "LUNA", "USDT", ""], quotes=("USDT", "BTC"), listed=listed,
                             ticker=frozenset(), extra_symbols=("FOOUSDT", "WEIRD"), split=split_symbol)
    got = {(i.symbol, i.origin) for i in plan.items}
    assert got == {("FOOUSDT", "extra"), ("ETHUSDT", "listed"), ("ETHBTC", "listed"),
                   ("LUNAUSDT", "delisted_probe"), ("LUNABTC", "delisted_probe")}
    assert plan.unsplittable == ("WEIRD",) and plan.assets == 3
    assert plan.items[0].origin == "extra" and plan.count("delisted_probe") == 2
    off = plan_spot_symbols(assets=["LUNA"], quotes=("USDT",), listed={}, ticker=frozenset(),
                            extra_symbols=(), split=split_symbol, probe_delisted=False)
    assert off.items == ()


# ------------------------------------------------------------------ A6: coverage per planned window
def n_calls(t, path):
    return sum(1 for c in t.binance_calls if c[1] == path)


def test_a6_one_record_per_planned_endpoint_scope_window(kit):
    hist = BinanceHistoryConfig(history_start="2025-09-01", transfer_types=("MAIN_UMFUTURE", "MAIN_FUNDING"))
    t = kit.FakeTransport()
    cfg, sink, _ = run(kit, t, hist=hist)
    start = 1756684800000                                         # 2025-09-01T00:00:00Z
    assert start == int(__import__("datetime").datetime(2025, 9, 1, tzinfo=__import__("datetime").timezone.utc).timestamp() * 1000)
    wins = lambda days: plan_windows_from(start, kit.NOW, days)
    seen = {}
    for r in sink.by(source="binance_signed"):
        seen.setdefault((r.endpoint, r.scope), []).append((r.window_start_ms, r.window_end_ms))
    assert seen[("GET /sapi/v1/convert/tradeFlow", "all")] == wins(30)
    assert seen[("GET /sapi/v1/asset/dribblet", "all")] == wins(90)
    assert seen[("GET /sapi/v1/asset/transfer", "MAIN_UMFUTURE")] == wins(30)
    assert seen[("GET /sapi/v1/asset/transfer", "MAIN_FUNDING")] == wins(30)
    assert seen[("GET /sapi/v1/asset/assetDividend", "all")] == wins(90)
    assert seen[("GET /sapi/v1/simple-earn/flexible/history/subscriptionRecord", "flexible")] == wins(30)
    assert seen[("GET /sapi/v1/simple-earn/locked/history/redemptionRecord", "locked")] == wins(30)
    assert seen[("GET /sapi/v1/fiat/orders", "deposit")] == wins(90)
    assert seen[("GET /sapi/v1/fiat/payments", "sell")] == wins(90)
    assert seen[("GET /sapi/v1/dci/product/positions", "all")] == [(None, None)]
    assert seen[("GET /sapi/v1/capital/deposit/hisrec", "all")][0][0] == start
    assert all(len(v) == len(set(v)) for v in seen.values())       # exactly one row per window
    # futures income/positions fixtures name symbols -> userTrades per symbol and 7-day window
    fut = [k for k in seen if k[0] == "GET /fapi/v1/userTrades"]
    assert fut and all(seen[k] == wins(7) for k in fut)
    # every one of those records becomes exactly one coverage row, empty bodies are EMPTY
    b = normalize_records(sink.records, cfg)
    assert len(b.coverage) == len(sink.records) and not b.issues
    cov = {c.status for c in b.coverage if c.endpoint == "GET /sapi/v1/convert/tradeFlow"}
    assert cov == {"empty"}


def test_a6_page_cap_hit_is_truncated_in_raw_and_coverage(kit):
    def full(q, n):
        return 200, {}, [{"id": n * 1000 + i, "orderId": 1, "symbol": "BTCUSDT", "side": "BUY", "buyer": True,
                          "price": "1", "qty": "1", "realizedPnl": "0", "commission": "0.1",
                          "commissionAsset": "USDT", "time": kit.NOW - 100000 + n * 1000 + i}
                         for i in range(1000)]
    t = kit.FakeTransport(binance_overrides={("GET", "/fapi/v1/userTrades"): full})
    cfg, sink, _ = run(kit, t, hist=BinanceHistoryConfig(history_start="2025-12-01"),
                       max_pages_per_window=2)
    recs = [r for r in sink.by(endpoint="GET /fapi/v1/userTrades") if r.scope == "BTCUSDT"]
    first = recs[:2]
    assert [r.truncated for r in first] == [False, True]
    assert first[0].window_start_ms == first[1].window_start_ms
    b = normalize_records(sink.records, cfg)
    cov = [c for c in b.coverage if c.endpoint == "GET /fapi/v1/userTrades" and c.scope == "BTCUSDT"]
    assert cov[1].status == "truncated" and cov[0].status == "ok"


def test_a6_http_404_is_unsupported_and_later_windows_make_no_request(kit):
    t = kit.FakeTransport(binance_overrides={("GET", "/sapi/v1/convert/tradeFlow"):
                                             lambda q, n: (404, {}, {"code": -1, "msg": "gone"})})
    cfg, sink, _ = run(kit, t, hist=BinanceHistoryConfig(history_start="2025-06-01"))
    recs = sink.by(endpoint="GET /sapi/v1/convert/tradeFlow")
    assert len(recs) > 3 and {r.status for r in recs} == {"unsupported"}
    assert n_calls(t, "/sapi/v1/convert/tradeFlow") == 1
    b = normalize_records(sink.records, cfg)
    assert {c.status for c in b.coverage if c.endpoint == "GET /sapi/v1/convert/tradeFlow"} == {"unsupported"}


def test_request_budget_exhaustion_skips_the_rest_with_a_reason(kit):
    t = kit.FakeTransport()
    _, sink, summary = run(kit, t, hist=BinanceHistoryConfig(request_budget=12, history_start="2025-06-01"))
    signed_calls = [c for c in t.binance_calls if c[3].get("X-MBX-APIKEY")]
    assert len(signed_calls) == 12 + 1                 # budget + the key gate (not counted)
    skipped = [r for r in sink.by(source="binance_signed") if r.status == "skipped"]
    assert skipped and {r.error for r in skipped} >= {"request_budget exhausted"}
    assert summary.by_status["skipped"] >= len(skipped)


# ------------------------------------------------------------------ history_start / walk-back
def test_history_start_sets_the_horizon_and_replaces_lookback(kit):
    t = kit.FakeTransport()
    _, sink, _ = run(kit, t, hist=BinanceHistoryConfig(history_start="2025-11-01"))
    first = sink.by(endpoint="GET /sapi/v1/convert/tradeFlow")[0]
    assert first.window_start_ms == 1761955200000        # 2025-11-01T00:00:00Z, not now - 90 d


def test_default_horizon_is_still_the_lookback_days(kit):
    t = kit.FakeTransport()
    _, sink, _ = run(kit, t)
    assert sink.by(endpoint="GET /sapi/v1/convert/tradeFlow")[0].window_start_ms == kit.NOW - 90 * DAY_MS


def test_walk_back_stops_after_n_consecutive_empty_windows(kit):
    w = list(walk_back_windows(10 * DAY_MS, 3, 365))
    assert w[0][1] == 10 * DAY_MS and w[1][1] == w[0][0] - 1 and all(e - s + 1 <= 3 * DAY_MS for s, e in w)

    def convert(q, n):          # data only in the newest window (call 1) and the next one (call 2)
        row = {"orderId": n, "orderStatus": "SUCCESS", "fromAsset": "USDT", "fromAmount": "1",
               "toAsset": "ETH", "toAmount": "1", "ratio": "1", "createTime": int(q["startTime"])}
        return 200, {}, {"list": [row] if n <= 2 else [], "moreData": False}
    t = kit.FakeTransport(binance_overrides={("GET", "/sapi/v1/convert/tradeFlow"): convert})
    _, sink, _ = run(kit, t, hist=BinanceHistoryConfig(empty_windows_to_stop=3))
    recs = sink.by(endpoint="GET /sapi/v1/convert/tradeFlow")
    assert len(recs) == 2 + 3                                         # 2 with rows, then 3 empty
    ends = [r.window_end_ms for r in recs]
    assert ends[0] == kit.NOW and all(a > b for a, b in zip(ends, ends[1:]))   # newest first


def test_walk_back_is_off_when_history_start_is_set(kit):
    t = kit.FakeTransport()
    _, sink, _ = run(kit, t, hist=BinanceHistoryConfig(history_start="2025-09-01", empty_windows_to_stop=1))
    assert len(sink.by(endpoint="GET /sapi/v1/convert/tradeFlow")) == len(
        plan_windows_from(1756684800000, kit.NOW, 30))


# ------------------------------------------------------------------ optional products
def test_optional_products_are_off_by_default_and_on_when_asked(kit):
    t = kit.FakeTransport()
    _, sink, _ = run(kit, t)
    assert not [r for r in sink.records if "margin" in r.endpoint or "pay/transactions" in r.endpoint
                or "eth-staking" in r.endpoint]
    t = kit.FakeTransport(binance_overrides={
        ("GET", "/sapi/v1/margin/myTrades"): lambda q, n: (200, {}, []),
        ("GET", "/sapi/v1/pay/transactions"): lambda q, n: (200, {}, {"code": "000000", "data": None}),
        ("GET", "/sapi/v1/margin/borrow-repay"): lambda q, n: (200, {}, {"rows": [], "total": 0}),
        ("GET", "/sapi/v1/eth-staking/eth/history/stakingHistory"): lambda q, n: (200, {}, {"rows": []}),
        ("GET", "/sapi/v1/eth-staking/eth/history/redemptionHistory"): lambda q, n: (200, {}, {"rows": []}),
        ("GET", "/sapi/v1/eth-staking/eth/history/rewardsHistory"): lambda q, n: (200, {}, {"rows": []}),
    })
    hist = BinanceHistoryConfig(optional_products=("margin_trades", "margin_borrow_repay", "pay", "eth_staking"),
                                margin_symbols=("BTCUSDT",))
    cfg, sink, _ = run(kit, t, hist=hist)
    assert {r.scope for r in sink.by(endpoint="GET /sapi/v1/margin/myTrades")} == {"BTCUSDT"}
    pay = sink.by(endpoint="GET /sapi/v1/pay/transactions")
    assert pay and {r.status for r in pay} == {"ok"}                  # data:null is an empty page
    assert set(pay[0].params) >= {"startTimestamp", "endTimestamp", "limit"}
    assert sink.by(endpoint="GET /sapi/v1/eth-staking/eth/history/rewardsHistory")
    b = normalize_records(sink.records, cfg)
    assert not [i for i in b.issues if i.severity == "warn"]


def test_product_selection(kit):
    t = kit.FakeTransport()
    _, sink, _ = run(kit, t, hist=BinanceHistoryConfig(products=("convert",)))
    eps = {r.endpoint for r in sink.by(source="binance_signed")}
    assert "GET /sapi/v1/convert/tradeFlow" in eps
    assert not eps & {"GET /sapi/v1/dci/product/positions", "GET /sapi/v1/fiat/orders", "GET /fapi/v1/userTrades"}


# ------------------------------------------------------------------ end to end with data
def test_end_to_end_ledger_from_collected_responses(kit):
    fx = json.loads((kit_path() / "dci/positions_masked.json").read_text())["body"]
    once = lambda body: (lambda q, n: (200, {}, body if n == 1 else (
        {**body, "list": [], "rows": [], "data": []} if isinstance(body, dict) else [])))
    t = kit.FakeTransport(binance_overrides={
        ("GET", "/sapi/v1/dci/product/positions"): once(fx),
        ("GET", "/fapi/v1/userTrades"): lambda q, n: (200, {}, [{
            "id": 5, "orderId": 1, "symbol": q["symbol"], "side": "SELL", "buyer": False, "price": "2",
            "qty": "3", "realizedPnl": "1.5", "commission": "0.01", "commissionAsset": "USDT",
            "time": kit.NOW - 1000}] if n == 1 else []),
    })
    cfg, sink, _ = run(kit, t)
    b = normalize_records(sink.records, cfg)
    subs = {l.event_subtype for l in b.ledger}
    assert {"dci_subscribe", "dci_settle", "dci_interest", "usdm_fill"} <= subs
    assert not [i for i in b.issues if i.severity == "warn"]
    assert len({l.ledger_id for l in b.ledger}) == len(b.ledger)


def kit_path():
    from pathlib import Path
    return Path(__file__).parent / "fixtures"


# ------------------------------------------------------------------ config
def test_config_history_section_parses_and_validates():
    cfg = parse_config('schema_version = 1\n[binance.history]\nhistory_start = "2021-01-15"\n'
                       'empty_windows_to_stop = 4\nrequest_budget = 77\nproducts = ["convert", "dci"]\n'
                       'optional_products = ["pay"]\ntransfer_types = ["main_funding"]\n'
                       '[binance.history.window_days]\nconvert = 15\n[binance.history.page_sizes]\nfiat = 100\n')
    h = cfg.binance.history
    assert (h.history_start, h.empty_windows_to_stop, h.request_budget) == ("2021-01-15", 4, 77)
    assert h.products == ("convert", "dci") and h.optional_products == ("pay",)
    assert h.transfer_types == ("MAIN_FUNDING",)
    assert h.window_days["convert"] == 15 and h.window_days["dribblet"] == 90 and h.page_sizes["fiat"] == 100
    d = parse_config("schema_version = 1\n").binance
    assert d.history.history_start is None and d.history.optional_products == ()
    assert d.history_lookback_days == 90 and d.spot_trades_max_pages == 50       # legacy keys still work


@pytest.mark.parametrize("text", [
    '[binance.history]\nhistory_start = "01/02/2021"\n',
    '[binance.history]\nhistory_start = "2021-13-45"\n',
    '[binance.history]\nproducts = ["nope"]\n',
    '[binance.history]\noptional_products = ["convert"]\n',
    '[binance.history]\nbogus = 1\n',
    '[binance.history.window_days]\nbogus = 1\n',
    '[binance.history]\nempty_windows_to_stop = -1\n',
])
def test_config_history_section_rejects_bad_values(text):
    with pytest.raises(ConfigError):
        parse_config("schema_version = 1\n" + text)


def test_example_history_file_parses():
    from pathlib import Path
    p = Path(__file__).resolve().parents[2] / "config.example.history.toml"
    cfg = parse_config("schema_version = 1\n" + p.read_text())
    assert cfg.binance.history.request_budget == 5000


def test_every_wp_d_endpoint_has_a_window_or_page_definition():
    new = [e for e in ENDPOINTS.values() if e.product or e.key in ("api_restrictions",)]
    assert len(new) >= 18
    for e in new:
        if e.key in ("api_restrictions", "dci_positions"):
            continue
        assert e.hist_window_key, e.key


# ---- live verification 2026-12-14: empty windows omit the rows key
def test_empty_window_without_rows_key_is_an_empty_page():
    from portfolio.binance.endpoints import extract_rows
    assert extract_rows("current_size", {"total": 0}, "rows") == []                       # asset/transfer
    assert extract_rows("current_size", {"code": "000000", "message": "success", "total": 0,
                                         "success": True}, "data") == []                   # fiat/payments
    assert extract_rows("current_size", {"rows": None, "total": 0}, "rows") == []
    assert extract_rows("current_size", {"rows": [{"a": 1}], "total": 1}, "rows") == [{"a": 1}]


def test_missing_rows_key_with_nonzero_or_no_total_is_still_unexpected():
    from portfolio.binance.endpoints import extract_rows
    assert extract_rows("current_size", {"total": 3}, "rows") is None                      # rows promised, none sent
    assert extract_rows("current_size", {"code": -1}, "rows") is None
    assert extract_rows("current_size", ["not", "a", "dict"], "rows") is None


def test_earn_subscription_and_redemption_windows_are_30_days():
    from portfolio.types import HISTORY_WINDOW_DAYS
    assert HISTORY_WINDOW_DAYS["earn_subscriptions"] == 30 and HISTORY_WINDOW_DAYS["earn_redemptions"] == 30
