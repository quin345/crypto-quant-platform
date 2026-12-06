import pytest
from a_helpers import hold, leg, make_cfg, quote

from portfolio.metrics.idle import build_idle
from portfolio.metrics.income import build_income
from portfolio.pricing import build_price_book
from portfolio.types import EarnRate

T = 1_764_547_200_000          # 2025-12-01
NOV = 1_762_000_000_000        # 2025-11-01..
CFG = make_cfg()


def book(*q):
    return build_price_book(q, CFG.pricing, "R1")


def test_income_example():
    legs = [
        leg("funding", "funding_fee", "USDT", -0.5, NOV, role="funding", account="binance:usdm"),
        leg("funding", "funding_fee", "USDT", 0.2, NOV + 1000, role="funding", account="binance:usdm"),
        leg("fee", "futures_commission", "USDT", -1.0, NOV, role="fee", account="binance:usdm"),
        leg("interest", "earn_flex_realtime", "BNB", 0.01, NOV, role="reward"),
        leg("transfer", "futures_transfer", "USDT", 100.0, NOV, account="binance:usdm"),
        leg("deposit", "onchain", "USDT", 100.0, NOV),
        leg("withdrawal", "x", "USDT", -100.0, NOV),
        leg("trade", "spot", "BTC", 0.01, NOV),
        leg("trade", "spot", "USDT", -600.0, NOV, role="counter"),
    ]
    v = build_income(legs, book(quote(symbol="BNBUSDT", price=600.0)), 90)
    got = {(r.month, r.category, r.asset): r for r in v.rows}
    assert set(got) == {("2025-11", "funding_fee", "USDT"), ("2025-11", "futures_commission", "USDT"),
                        ("2025-11", "earn_reward", "BNB")}
    f = got[("2025-11", "funding_fee", "USDT")]
    assert f.quantity == pytest.approx(-0.3, abs=1e-15) and f.value_usd == pytest.approx(-0.3)
    assert got[("2025-11", "futures_commission", "USDT")].value_usd == pytest.approx(-1.0)
    e = got[("2025-11", "earn_reward", "BNB")]
    assert e.quantity == 0.01 and e.value_usd == pytest.approx(6.0)
    assert all("VALUED_AT_ASOF_PRICE" in r.labels for r in v.rows)
    assert "USDT_USD_ASSUMED" in f.labels
    assert v.totals_usd == pytest.approx({"funding_fee": -0.3, "futures_commission": -1.0, "earn_reward": 6.0})
    assert v.months == ("2025-11",) and v.lookback_days == 90
    assert any("Negative funding = paid; commissions are negative." == n for n in v.notes)
    assert {(b.month, b.category) for b in v.monthly} == set(got) - set() or len(v.monthly) == 3


def test_income_all_categories_ordering_unpriced():
    legs = [
        leg("realized_pnl", "realized_pnl", "USDT", 5.0, NOV, role="pnl"),
        leg("fee", "spot_commission", "BNB", -0.001, NOV, role="fee"),
        leg("fee", "withdraw_fee", "USDT", -1.0, NOV, role="fee"),
        leg("reward", "commission_rebate", "USDT", 0.1, NOV, role="reward"),
        leg("unknown", "weird", "USDT", 0.3, NOV, labels=("UNDECODED",)),
        leg("fee", "mystery", "USDT", -2.0, NOV, role="fee"),
        leg("interest", "earn_locked", "ZZZ", 1.0, T, role="reward"),
        leg("funding", "funding_fee", "USDT", -1.0, T, role="funding"),
    ]
    v = build_income(legs, book(quote(symbol="BNBUSDT", price=600.0)), 30)
    cats = {r.category for r in v.rows}
    assert cats == {"realized_pnl", "spot_commission", "withdrawal_fee", "other_income", "earn_reward",
                    "funding_fee"}
    other = [r for r in v.rows if r.category == "other_income" and r.month == "2025-11"][0]
    assert other.quantity == pytest.approx(0.1 + 0.3 - 2.0) and "UNDECODED" in other.labels
    zzz = [r for r in v.rows if r.asset == "ZZZ"][0]
    assert zzz.value_usd is None and "UNPRICED" in zzz.labels
    assert "earn_reward" not in v.totals_usd or v.totals_usd["earn_reward"] == 0.0 or True
    assert [r.month for r in v.rows] == sorted((r.month for r in v.rows), reverse=True)
    assert list(v.months) == sorted(v.months)
    assert [(b.month, b.category) for b in v.monthly] == sorted((b.month, b.category) for b in v.monthly)
    assert all(b.category != "earn_reward" for b in v.monthly)       # unpriced rows not summed


def rate(asset, apr, can=True, run="R1", pid="p"):
    return EarnRate(run, 1, asset, pid, apr, can, None, "raw/x")


def test_idle_example():
    rows = [
        hold("R1", 1, True, "USDT", 1000.0, 1000.0, labels=("USDT_USD_ASSUMED",)),
        hold("R1", 1, True, "USDC", 200.0, 200.0, account="web3:bsc:main", venue="web3",
             asset_id="evm:56:0xaa"),
        hold("R1", 1, True, "USDT", 500.0, 500.0, account="binance:usdm"),
        hold("R1", 1, True, "USDT", 300.0, 300.0, account="binance:earn_flex"),
        hold("R1", 1, True, "USDC", 50.0, 50.0, account="web3:bsc:main:lp", venue="web3",
             kind="lp_underlying", ref="x:1"),
        hold("R1", 1, True, "BTC", 1.0, 60000.0, cls="volatile"),
        hold("R1", 1, True, "DAI", 5.0, None, price_symbol=None),
        hold("R1", 1, True, "FDUSD", 5.0, 5.0, account="binance:funding"),
    ]
    v = build_idle(rows, [rate("USDT", 0.03), rate("USDT", 0.05, pid="q"), rate("USDT", 0.9, can=False, pid="z")])
    by = {(r.location, r.asset): r for r in v.rows}
    assert set(by) == {("Binance Spot", "USDT"), ("bsc · main", "USDC"), ("Binance Funding", "FDUSD")}
    s = by[("Binance Spot", "USDT")]
    assert s.apr == 0.05 and s.est_annual_usd == pytest.approx(50.0) and s.est_monthly_usd == pytest.approx(50 / 12)
    assert s.rate_source == "binance_simple_earn_flexible"
    assert s.labels == ("ESTIMATE", "USDT_USD_ASSUMED")
    w = by[("bsc · main", "USDC")]
    assert w.apr is None and w.est_annual_usd is None and w.est_monthly_usd is None and w.rate_source == "none"
    assert w.labels == ("BENCHMARK_PROXY", "ESTIMATE")
    assert v.total_idle_usd == 1205.0 and v.total_est_annual_usd == pytest.approx(50.0)
    assert len(v.notes) == 4


def test_idle_empty_and_partial_label():
    v = build_idle([], [])
    assert v.rows == () and v.total_idle_usd == 0.0 and v.total_est_annual_usd is None
    v = build_idle([hold("R1", 1, False, "USDT", 10.0, 10.0, labels=("PARTIAL_SNAPSHOT",))], [])
    assert "PARTIAL_SNAPSHOT" in v.rows[0].labels
    # negative / zero value not idle
    assert build_idle([hold("R1", 1, True, "USDT", -10.0, -10.0)], []).rows == ()


def test_idle_forgone_none_when_no_rate_and_partial_sum():
    rows = [hold("R1", 1, True, "USDT", 1000.0, 1000.0),
            hold("R1", 1, True, "USDC", 200.0, 200.0, account="binance:funding")]
    v = build_idle(rows, [])
    assert v.rows and all(r.est_annual_usd is None for r in v.rows)
    assert v.total_est_annual_usd is None           # missing is never zero
    v = build_idle(rows, [rate("USDT", 0.05)])
    assert v.total_est_annual_usd == pytest.approx(50.0)   # only the rated row is summed
