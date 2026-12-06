import pytest
from a_helpers import DAY, cov, full_binance_cov, make_cfg

from portfolio.metrics import quality as Q
from portfolio.metrics.quality import COUNT_KEYS, compute_gaps, coverage_views, freshness
from portfolio.types import CoverageView

EP = "GET /sapi/v1/capital/deposit/hisrec"
T = 1_790_000_000_000
H = 3_600_000


def hist(run, ws, we, status="ok", ts=T, endpoint=EP, scope="all", rows=3):
    return cov(run, endpoint, scope, status, kind="history", ws=ws, we=we, ts=ts, rows=rows)


def test_gap_error_window():
    cfg = make_cfg()
    rows = [hist("R1", T - 90 * DAY, T - 60 * DAY - 1), hist("R1", T - 60 * DAY, T - 30 * DAY - 1, "error"),
            hist("R1", T - 30 * DAY, T)]
    (v,) = [x for x in coverage_views(cfg, rows) if x.endpoint == EP]
    assert (v.horizon_start_ms, v.horizon_end_ms) == (T - 90 * DAY, T)
    assert len(v.gaps) == 1
    g = v.gaps[0]
    assert (g.start_ms, g.end_ms, g.reason) == (T - 60 * DAY, T - 30 * DAY - 1, "ERROR")
    assert (v.windows_ok, v.windows_error, v.windows_empty, v.windows_truncated) == (2, 1, 0, 0)
    assert v.status == "error" and v.last_success_ms == T and v.rows == 9


def test_zero_gap_endpoint_still_listed_ac6():
    cfg = make_cfg()
    rows = [hist("R1", T - 90 * DAY, T - 45 * DAY - 1), hist("R1", T - 45 * DAY, T, "empty")] + \
        full_binance_cov("R1", ts=T)
    views = coverage_views(cfg, rows)
    keys = {(v.source, v.endpoint, v.scope) for v in views}
    assert keys == {(c.source, c.endpoint, c.scope) for c in rows}              # every key present
    v = [x for x in views if x.endpoint == EP][0]
    assert v.gaps == () and v.status == "empty" and v.windows_empty == 1
    bal = [x for x in views if x.endpoint == "GET /api/v3/account"][0]
    assert bal.horizon_start_ms is None and bal.gaps == () and bal.status == "ok"


def test_gap_reasons_and_not_fetched_and_cross_run_fill():
    hs, he = T - 10 * DAY, T
    wins = {("R1", hs, hs + 2 * DAY - 1): ("ok", 1), ("R1", hs + 4 * DAY, hs + 6 * DAY - 1): ("truncated", 5),
            ("R1", hs + 8 * DAY, hs + 9 * DAY): ("skipped", 5)}
    gaps = compute_gaps((hs, he), wins)
    assert [(g.start_ms, g.end_ms, g.reason) for g in gaps] == [
        (hs + 2 * DAY, hs + 4 * DAY - 1, "NOT_FETCHED"),
        (hs + 4 * DAY, hs + 6 * DAY - 1, "TRUNCATED"),
        (hs + 6 * DAY, hs + 8 * DAY - 1, "NOT_FETCHED"),
        (hs + 8 * DAY, hs + 9 * DAY, "SKIPPED"),
        (hs + 9 * DAY + 1, he, "NOT_FETCHED")]
    # latest overlapping non-ok window wins
    wins2 = {("R1", hs, hs + DAY): ("error", 1), ("R2", hs + DAY // 2, hs + DAY): ("unsupported", 9)}
    g2 = compute_gaps((hs, hs + DAY), wins2)
    assert [(g.start_ms, g.end_ms, g.reason) for g in g2] == [
        (hs, hs + DAY // 2 - 1, "ERROR"), (hs + DAY // 2, hs + DAY, "UNSUPPORTED")]
    # a later run covering the gap closes it
    rows = [hist("R1", hs, T, "error", ts=T - DAY), hist("R2", hs, T, "ok", ts=T)]
    v = [x for x in coverage_views(make_cfg("[binance]\nhistory_lookback_days = 10\n"), rows)
         if x.endpoint == EP][0]
    assert v.gaps == () and v.status == "ok"        # latest run is R2


def test_paged_window_worst_status():
    rows = [hist("R1", T - 90 * DAY, T, "ok"), hist("R1", T - 90 * DAY, T, "truncated")]
    v = [x for x in coverage_views(make_cfg(), rows) if x.endpoint == EP][0]
    assert v.status == "truncated" and v.windows_truncated == 1 and v.windows_ok == 0
    assert v.gaps and v.gaps[0].reason == "TRUNCATED"


def test_status_is_from_latest_run_that_attempted_key_worst_order():
    rows = [cov("R1", "GET /api/v3/account", "spot", "error", kind="balance"),
            cov("R2", "GET /api/v3/account", "spot", "ok", kind="balance"),
            cov("R2", "GET /api/v3/account", "spot", "empty", kind="balance"),
            cov("R1", "GET /x", "a", "ok"), cov("R1", "GET /x", "a", "skipped"),
            cov("R1", "GET /x", "b", "unsupported"), cov("R1", "GET /x", "b", "truncated")]
    st = {(v.endpoint, v.scope): v.status for v in coverage_views(make_cfg(), rows)}
    assert st[("GET /api/v3/account", "spot")] == "empty"
    assert st[("GET /x", "a")] == "skipped" and st[("GET /x", "b")] == "unsupported"
    assert all(isinstance(v, CoverageView) for v in coverage_views(make_cfg(), rows))


def test_errors_and_counts_keys():
    rows = [cov("R1", "A", "s", "error", error="boom"), cov("R1", "B", "s", "unsupported"),
            cov("R0", "C", "s", "error", error="old"), cov("R1", "D", "s", "ok")]
    ev = Q.error_views(rows, "R1")
    assert [(e.endpoint, e.message) for e in ev] == [("A", "boom"), ("B", "unsupported")]
    c = Q.build_counts(coverage=rows, run_id="R1", rows=[], ledger=[], issues=[], snapshot_complete_flags=[True, False],
                       lps=[])
    assert set(c) == set(COUNT_KEYS) and c["coverage_errors"] == 1 and c["coverage_unsupported"] == 1
    assert c["snapshots_total"] == 2 and c["snapshots_partial"] == 1 and c["holdings_priced"] == 0


def test_assumptions():
    a = Q.build_assumptions(usdt_assumed=False, has_wallets=False, has_idle=False, has_lps=False, has_futures=False)
    assert len(a) == 4 and a[0].startswith("Holdings are priced at Binance last-trade prices")
    b = Q.build_assumptions(usdt_assumed=True, has_wallets=True, has_idle=True, has_lps=True, has_futures=True)
    assert len(b) == 9 and b[4] == "USDT is assumed to equal 1 USD."


def test_freshness():
    cfg = make_cfg("[networks.base]\nenabled = false\n[binance]\nenabled = true\n")
    now = T + 30 * H
    rows = [cov("R1", "GET /api/v3/ticker/price", ts=now - 2 * H),
            cov("R1", "GET /api/v3/account", "spot", kind="balance", ts=now - 30 * H),
            cov("R1", "GET /fapi/v3/account", "usdm", "error", kind="balance", ts=now - 30 * H),
            cov("R1", "rpc:eth_getBalance", "bsc:main", kind="balance", ts=now - H),
            cov("R1", "rpc:eth_blockNumber", "ethereum", "error", kind="meta", ts=now - H)]
    f = {i.source: i for i in freshness(cfg, rows, now)}
    assert list(f)[:3] == ["Prices", "Binance balances", "Binance history"]
    assert [k for k in f if k.endswith("RPC")] == ["ethereum RPC", "bsc RPC", "arbitrum RPC", "robinhood RPC"]
    assert f["Prices"].status == "ok" and f["Prices"].age_hours == pytest.approx(2.0) and not f["Prices"].stale
    assert f["Binance balances"].stale and f["Binance balances"].age_hours == pytest.approx(30.0)
    assert f["Binance balances"].status == "error"          # futures failed in latest attempt
    assert f["Binance history"].status == "not_run"
    assert f["bsc RPC"].status == "ok" and f["ethereum RPC"].status == "error"
    assert f["ethereum RPC"].last_success_ms is None and not f["ethereum RPC"].stale
    assert f["arbitrum RPC"].status == "not_run"
    off = {i.source: i for i in freshness(make_cfg("[binance]\nenabled = false\n"), rows, now)}
    assert off["Binance balances"].status == "disabled" and off["Binance history"].status == "disabled"
