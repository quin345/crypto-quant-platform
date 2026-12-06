import dataclasses

import pytest
from a_helpers import DAY, cov, hold, leg, make_cfg, ms, quote

from portfolio.metrics.flows import extract_flows
from portfolio.metrics.nav import (
    EP_DEPOSITS, EP_WITHDRAWALS, FLOW_CONVENTION, compute_performance, nav_points,
)
from portfolio.pricing import build_price_book

T0, T1, T2 = ms(2026, 11, 1), ms(2026, 11, 15), ms(2026, 11, 30)
DEP_TS, WDR_TS = ms(2026, 11, 10), ms(2026, 11, 20)


def cfg(extra=""):
    return make_cfg(extra)


def snaps(navs, times, complete=(True, True, True), unpriced_at=None):
    out = {}
    for i, (nav, t, c) in enumerate(zip(navs, times, complete)):
        out[f"R{i}"] = [hold(f"R{i}", t, c, "USDT", nav, nav)]
    return out


def flow_cov(start=ms(2026, 10, 25), end=ms(2026, 12, 1), ts=ms(2026, 12, 1), wdr_status="ok", wdr_ws=None):
    return [cov("RX", EP_DEPOSITS, "all", "ok", kind="history", ws=start, we=end, ts=ts),
            cov("RX", EP_WITHDRAWALS, "all", wdr_status, kind="history", ws=wdr_ws or start, we=end, ts=ts)]


def ledger():
    return [leg("deposit", "onchain", "USDT", 50.0, DEP_TS),
            leg("withdrawal", "x", "USDT", -100.0, WDR_TS)]


def perf(c, snapshots, ledger_legs, coverage, prices=()):
    book = build_price_book(prices, c.pricing, "R9")
    return compute_performance(c, snapshots, extract_flows(ledger_legs, book), coverage)


def binance_twr(p):
    return {t.perimeter: t for t in p.twr}["binance"]


def test_worked_example_ac8():
    p = perf(cfg(), snaps([1000, 1100, 990], [T0, T1, T2]), ledger(), flow_cov())
    t = binance_twr(p)
    sp = [s for s in p.sub_periods if s.perimeter == "binance"]
    assert len(sp) == 2 and all(s.included for s in sp)
    assert sp[0].ret == pytest.approx(50 / 1050, abs=1e-12)
    assert sp[1].ret == pytest.approx(-0.01, abs=1e-12)
    assert sp[0].flow_usd == 50 and sp[1].flow_usd == -100
    assert t.twr == pytest.approx(1.0476190476190477 * 0.99 - 1, abs=1e-12)
    assert t.twr == pytest.approx(0.037142857142857, abs=1e-12)
    assert t.twr_annualized is None and t.reason is None
    assert (t.periods_total, t.periods_used, t.start_ms, t.end_ms) == (2, 2, T0, T2)
    assert p.flow_convention == FLOW_CONVENTION and not p.insufficient_history
    assert p.snapshot_count == 3
    assert [x.perimeter for x in p.twr] == ["binance", "web3", "portfolio"]


def test_portfolio_equals_binance_without_wallets_and_web3_not_collected():
    p = perf(cfg(), snaps([1000, 1100, 990], [T0, T1, T2]), ledger(), flow_cov())
    by = {t.perimeter: t for t in p.twr}
    assert by["portfolio"].twr == by["binance"].twr and by["portfolio"].reason is None
    # web3 has no rows and nothing configured -> PERIMETER_EMPTY
    assert by["web3"].reason == "PERIMETER_EMPTY" and by["web3"].twr is None


def test_web3_and_portfolio_with_wallets():
    c = cfg(f'[[wallets]]\nlabel = "main"\naddress = "0x{"1" * 40}"\n')
    snapshots = {}
    for i, t in enumerate((T0, T1, T2)):
        snapshots[f"R{i}"] = [hold(f"R{i}", t, True, "USDT", 1000.0, 1000.0),
                              hold(f"R{i}", t, True, "ETH", 1.0, 3000.0, account="web3:bsc:main", venue="web3",
                                   kind="native", cls="volatile", asset_id="native:56")]
    p = perf(c, snapshots, ledger(), flow_cov())
    by = {t.perimeter: t for t in p.twr}
    assert by["web3"].reason == "ONCHAIN_FLOWS_NOT_COLLECTED" and by["web3"].twr is None
    assert by["portfolio"].reason == "ONCHAIN_FLOWS_NOT_COLLECTED" and by["portfolio"].twr is None
    assert by["binance"].twr is not None
    pts = {(n.perimeter, n.ts_ms): n.nav_usd for n in p.nav_points}
    assert pts[("binance", T0)] == 1000 and pts[("web3", T0)] == 3000 and pts[("portfolio", T0)] == 4000


def test_withdrawal_coverage_error_excludes_second_period():
    # withdrawal endpoint only covers up to t1; (t1, t2] has a gap
    cv = flow_cov(wdr_status="ok", end=ms(2026, 12, 1))
    cv[1] = cov("RX", EP_WITHDRAWALS, "all", "ok", kind="history", ws=ms(2026, 10, 25), we=T1,
                ts=ms(2026, 12, 1))
    cv.append(cov("RX", EP_WITHDRAWALS, "all", "error", kind="history", ws=T1 + 1, we=ms(2026, 12, 1),
                  ts=ms(2026, 12, 1)))
    p = perf(cfg(), snaps([1000, 1100, 990], [T0, T1, T2]), ledger(), cv)
    t = binance_twr(p)
    sp = [s for s in p.sub_periods if s.perimeter == "binance"]
    assert [s.included for s in sp] == [True, False]
    assert sp[1].ret is None and "FLOW_COVERAGE_GAP" in sp[1].labels
    assert t.reason == "PARTIAL_PERIODS" and "FLOW_COVERAGE_GAP" in t.labels
    assert t.twr == pytest.approx(50 / 1050, abs=1e-12) and (t.periods_total, t.periods_used) == (2, 1)


def test_no_flow_coverage_at_all_is_gap():
    p = perf(cfg(), snaps([1000, 1100, 990], [T0, T1, T2]), [], [])
    t = binance_twr(p)
    assert t.reason == "NO_VALID_PERIODS" and t.twr is None and t.periods_used == 0
    assert t.labels == ("FLOW_COVERAGE_GAP",)


def test_coverage_window_clipped_to_fetch_time():
    # window claims to extend to Dec 1 but was fetched on Nov 16 -> (t1, t2] not covered
    cv = flow_cov(ts=ms(2026, 11, 16))
    p = perf(cfg(), snaps([1000, 1100, 990], [T0, T1, T2]), ledger(), cv)
    assert [s.included for s in p.sub_periods if s.perimeter == "binance"] == [True, False]


def test_paged_window_with_truncated_page_is_not_covered():
    cv = flow_cov()
    cv.append(cov("RX", EP_DEPOSITS, "all", "truncated", kind="history", ws=ms(2026, 10, 25),
                  we=ms(2026, 12, 1), ts=ms(2026, 12, 1)))
    p = perf(cfg(), snaps([1000, 1100, 990], [T0, T1, T2]), ledger(), cv)
    assert binance_twr(p).reason == "NO_VALID_PERIODS"


def test_low_base_and_unpriced_flow_and_history():
    p = perf(cfg(), snaps([1000, 10, 990], [T0, T1, T2]), ledger(), flow_cov())
    sp = [s for s in p.sub_periods if s.perimeter == "binance"]
    assert sp[0].included and not sp[1].included and sp[1].labels == ("LOW_BASE",)
    t = binance_twr(p)
    assert t.reason == "PARTIAL_PERIODS" and "LOW_BASE" in t.labels

    # unpriced flow: ABC has no kline -> FLOW_UNPRICED
    legs = ledger() + [leg("deposit", "onchain", "ABC", 3.0, ms(2026, 11, 12))]
    p = perf(cfg(), snaps([1000, 1100, 990], [T0, T1, T2]), legs, flow_cov())
    sp = [s for s in p.sub_periods if s.perimeter == "binance"]
    assert not sp[0].included and "FLOW_UNPRICED" in sp[0].labels and sp[0].flow_usd is None
    assert sp[1].included

    # 1 snapshot / 1 complete of 3 -> INSUFFICIENT_HISTORY
    p = perf(cfg(), snaps([1000], [T0], complete=(True,)), [], [])
    assert binance_twr(p).reason == "INSUFFICIENT_HISTORY" and p.insufficient_history
    p = perf(cfg(), snaps([1000, 1100, 990], [T0, T1, T2], complete=(True, False, False)), ledger(), flow_cov())
    assert binance_twr(p).reason == "INSUFFICIENT_HISTORY" and p.insufficient_history
    assert p.snapshot_count == 3 and {n.complete for n in p.nav_points} == {True, False}
    p = perf(cfg(), {}, [], [])
    assert p.insufficient_history and p.nav_points == () and binance_twr(p).reason == "PERIMETER_EMPTY"


def test_partial_snapshot_excluded_chain_links_across_it():
    # t1 partial (NAV understated) is skipped; return computed t0 -> t2 directly with both flows
    p = perf(cfg(), snaps([1000, 400, 990], [T0, T1, T2], complete=(True, False, True)), ledger(), flow_cov())
    sp = [s for s in p.sub_periods if s.perimeter == "binance"]
    assert len(sp) == 1 and sp[0].flow_usd == -50
    assert binance_twr(p).twr == pytest.approx((990 - 1000 + 50) / (1000 - 50), abs=1e-12)


def test_unpriced_changed():
    s = snaps([1000, 1100, 990], [T0, T1, T2])
    s["R1"] = s["R1"] + [hold("R1", T1, True, "FOO", 5.0, None, cls="volatile")]
    s["R0"] = s["R0"] + [hold("R0", T0, True, "FOO", 5.0, 20.0, cls="volatile")]
    p = perf(cfg(), s, ledger(), flow_cov())
    sp = [x for x in p.sub_periods if x.perimeter == "binance"]
    assert "UNPRICED_CHANGED" in sp[0].labels and not sp[0].included and sp[1].included


def test_nonnumeric_flow_not_final_ignored():
    legs = ledger() + [leg("deposit", "onchain", "USDT", 999.0, ms(2026, 11, 12), labels=("NOT_FINAL",))]
    p = perf(cfg(), snaps([1000, 1100, 990], [T0, T1, T2]), legs, flow_cov())
    assert binance_twr(p).twr == pytest.approx(0.037142857142857, abs=1e-12)


def test_annualization_after_one_year():
    t0, t1 = ms(2025, 1, 1), ms(2026, 1, 1)
    p = perf(cfg(), snaps([1000, 1210], [t0, t1], complete=(True, True)), [],
             flow_cov(start=ms(2024, 12, 1), end=ms(2026, 2, 1), ts=ms(2026, 2, 1)))
    t = binance_twr(p)
    assert t.twr == pytest.approx(0.21, abs=1e-12)
    assert t.twr_annualized == pytest.approx(1.21 ** (365 / 365) - 1, abs=1e-12)


def test_flows_extraction_and_valuation():
    d = ms(2026, 11, 10)
    day = d // DAY * DAY
    prices = [quote(run="R5", symbol="ETHUSDT", price=3000.0, source="binance_kline_1d", ts=day)]
    book = build_price_book(prices, cfg().pricing, "R9")
    legs = [leg("deposit", "onchain", "ETH", 0.5, d + 3600_000, group="g1", status="1", tx="0xabc"),
            leg("withdrawal", "x", "USDT", -100.0, d, group="g2"),
            leg("fee", "withdraw_fee", "USDT", -1.0, d, role="fee", group="g2"),
            leg("transfer", "futures_transfer", "USDT", 5.0, d),
            leg("deposit", "x", "ETH", 1.0, d, venue="web3", account="web3:bsc:w")]
    fl = extract_flows(legs, book)
    assert [(f.kind, f.asset) for f in fl] == [("deposit", "ETH"), ("withdrawal", "USDT")] or \
        [(f.kind, f.asset) for f in fl] == [("withdrawal", "USDT"), ("deposit", "ETH")]
    eth = [f for f in fl if f.asset == "ETH"][0]
    usdt = [f for f in fl if f.asset == "USDT"][0]
    assert eth.value_usd == 1500.0 and eth.tx_hash == "0xabc"
    assert usdt.value_usd == -100.0 and usdt.fee_quantity == 1.0 and "USDT_USD_ASSUMED" in usdt.labels
    missing = extract_flows([leg("deposit", "x", "ABC", 1.0, d)], book)[0]
    assert missing.value_usd is None and "FLOW_UNPRICED" in missing.labels
    assert [f.final for f in extract_flows([leg("deposit", "x", "USDT", 1.0, d, labels=("NOT_FINAL",))], book)] == [False]


def test_nav_points_perimeters():
    c = cfg()
    s = {"R0": [hold("R0", T0, False, "USDT", 10.0, 10.0), hold("R0", T0, False, "FOO", 1.0, None, cls="volatile")]}
    pts = nav_points(c, s)
    assert {(p.perimeter): (p.nav_usd, p.unpriced_count, p.complete) for p in pts} == {
        "binance": (10.0, 1, False), "portfolio": (10.0, 1, False)}
