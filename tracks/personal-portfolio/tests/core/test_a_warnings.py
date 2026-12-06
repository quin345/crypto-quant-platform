from collections import Counter

from a_helpers import cov, hold, make_cfg

from portfolio.metrics.warnings import build_warnings
from portfolio.types import ContractCheck, FreshnessItem, LpView, PerpView

CFG = make_cfg()


def lp(in_range=False):
    return LpView(network="bsc", protocol="pancakeswap_v3", wallet_display="main", token_id="42",
                  pair="WBNB/USDT", fee_tier_pct=0.05, tick_lower=1, tick_upper=2, tick_current=3,
                  price_lower=1.0, price_upper=2.0, price_current_info=3.0, price_unit="USDT per WBNB",
                  in_range=in_range, symbol0="WBNB", symbol1="USDT", amount0=0.0, amount1=1.0,
                  value_usd=1.0, fees0=0.0, fees1=0.0, fees_value_usd=0.0, fees_method="collect_static",
                  labels=())


PERP = PerpView("BTCUSDT", "SHORT", -0.002, 60000.0, 58250.0, 116.5, -3.5, 3.0, None)


def run(**kw):
    base = dict(rows=[], snapshot_exists=True, snapshot_complete=True, missing_groups=[],
                latest_coverage=[], freshness=[], lps=[], perps=[], contract_checks=[])
    base.update(kw)
    return build_warnings(base.pop("cfg", CFG), **base)


def cats(ws):
    return Counter(w.category for w in ws)


def test_baseline_only_always_on_items():
    ws = run()
    assert cats(ws) == {"PROXY_NOT_ASSESSED": 1, "FLOWS_INCOMPLETE": 1}
    off = run(cfg=make_cfg("[binance]\nenabled = false\n"))
    assert cats(off) == {"PROXY_NOT_ASSESSED": 1}
    assert [w.severity for w in ws] == ["info", "info"]


def test_every_trigger_exactly_once_with_severity_and_titles():
    rows = [
        hold("R1", 1, False, "USDT", 1000.0, 1000.0, labels=("USDT_USD_ASSUMED", "PARTIAL_SNAPSHOT")),
        hold("R1", 1, False, "BNB", 10.0, 6000.0, cls="volatile", account="binance:earn_locked", kind="token"),
        hold("R1", 1, False, "JUNK", 1.0, None, account="web3:bsc:main", venue="web3", network="bsc",
             labels=("UNKNOWN_TOKEN",), price_symbol=None, asset_id="evm:56:0x1"),
        hold("R1", 1, False, "DISC", 1.0, None, account="web3:bsc:main", venue="web3", network="bsc",
             labels=("DISCOVERED", "UNKNOWN_TOKEN"), price_symbol=None, asset_id="evm:56:0x2"),
        hold("R1", 1, False, "SPM", 1.0, None, account="web3:bsc:main", venue="web3", network="bsc",
             labels=("SPAM",), price_symbol=None, asset_id="evm:56:0x3"),
        hold("R1", 1, False, "COIN", 1.0, None, account="web3:bsc:main", venue="web3", network="bsc",
             labels=("TOKENIZED_STOCK",), price_symbol=None, asset_id="evm:56:0x4"),
        hold("R1", 1, False, "TKN", 100.0, 10.0, account="web3:bsc:main", venue="web3", network="bsc",
             cls="volatile", asset_id="evm:56:0x" + "7" * 40),
    ]
    cc = [ContractCheck("R1", "bsc", "0x" + "7" * 40, "TKN", "eip1967_proxy", "0x" + "8" * 40, "raw/x"),
          ContractCheck("R1", "bsc", "0x" + "9" * 40, "NOTHELD", "eip1967_proxy", None, "raw/x")]
    c = [cov("R1", "A", "s", "error"), cov("R1", "B", "s", "error"),
         cov("R1", "GET /sapi/v1/capital/deposit/hisrec", "all", "truncated", kind="history")]
    fr = [FreshnessItem("Prices", 1, 30.0, True, "ok"), FreshnessItem("Binance history", None, None, False, "not_run")]
    ws = run(rows=rows, snapshot_complete=False, missing_groups=["binance futures"], latest_coverage=c,
             freshness=fr, lps=[lp(False), lp(True)], perps=[PERP], contract_checks=cc)
    got = cats(ws)
    assert got == {"PARTIAL_SNAPSHOT": 1, "COVERAGE_ERROR": 1, "COVERAGE_TRUNCATED": 1, "STALE_DATA": 1,
                   "UNKNOWN_TOKEN": 2, "SPAM": 1, "TOKENIZED_STOCK": 1, "CONCENTRATION": 1,
                   "CUSTODY": 1, "PROXY": 1, "PROXY_NOT_ASSESSED": 1, "LP_OUT_OF_RANGE": 1,
                   "FUTURES_EXPOSURE": 1, "LOCKED_EARN": 1, "FLOWS_INCOMPLETE": 1, "USDT_ASSUMPTION": 1}
    by = {w.category: w for w in ws if w.category not in ("UNKNOWN_TOKEN", "CONCENTRATION")}
    sev = {k: v.severity for k, v in by.items()}
    assert sev == {"PARTIAL_SNAPSHOT": "critical", "COVERAGE_ERROR": "warn", "COVERAGE_TRUNCATED": "warn",
                   "STALE_DATA": "warn", "SPAM": "info", "TOKENIZED_STOCK": "info", "CUSTODY": "info",
                   "PROXY": "warn", "PROXY_NOT_ASSESSED": "info", "LP_OUT_OF_RANGE": "warn",
                   "FUTURES_EXPOSURE": "info", "LOCKED_EARN": "info", "FLOWS_INCOMPLETE": "info",
                   "USDT_ASSUMPTION": "info"}
    assert by["PARTIAL_SNAPSHOT"].title == "Latest snapshot is partial"
    assert "binance futures" in by["PARTIAL_SNAPSHOT"].detail
    assert by["COVERAGE_ERROR"].title == "2 request(s) failed"
    assert by["COVERAGE_TRUNCATED"].title == "History truncated for GET /sapi/v1/capital/deposit/hisrec all"
    assert by["STALE_DATA"].title == "Prices data is 30 h old"
    assert by["SPAM"].title == "Spam token SPM excluded"
    assert by["TOKENIZED_STOCK"].title == "COIN: tokenized stock, unpriced"
    assert by["PROXY"].title == "TKN on bsc is an upgradeable proxy"
    assert by["LP_OUT_OF_RANGE"].title == "WBNB/USDT #42 out of range: earning no fees"
    assert by["FUTURES_EXPOSURE"].title == "Open futures: BTCUSDT notional $116.50"
    assert by["LOCKED_EARN"].title == "BNB locked in Simple Earn"
    assert by["USDT_ASSUMPTION"].title == "USDT valued at 1 USD (no USD market)"
    assert by["FLOWS_INCOMPLETE"].title == ("Binance Pay, P2P, fiat, Convert and sub-account transfers "
                                            "are not collected")
    unk = sorted(w.title for w in ws if w.category == "UNKNOWN_TOKEN")
    assert unk == ["Unknown token DISC on bsc: do not interact (no approvals, swaps, or links)",
                   "Unknown token JUNK on bsc: do not interact (no approvals, swaps, or links)"]
    conc = {w.subject: w.title for w in ws if w.category == "CONCENTRATION"}
    assert conc["BNB"] == "BNB is 86% of priced NAV"
    # sorted critical -> warn -> info
    order = {"critical": 0, "warn": 1, "info": 2}
    assert [order[w.severity] for w in ws] == sorted(order[w.severity] for w in ws)
    assert ws[0].category == "PARTIAL_SNAPSHOT"


def test_no_triggers_when_below_thresholds_and_complete():
    rows = [hold("R1", 1, True, "USDT", 50.0, 50.0), hold("R1", 1, True, "BTC", 1.0, 50.0, cls="volatile"),
            hold("R1", 1, True, "ETH", 1.0, 50.0, cls="volatile", account="web3:bsc:m", venue="web3", network="bsc",
                 asset_id="native:56")]
    ws = run(rows=rows, cfg=make_cfg("[general]\nconcentration_warn_share = 0.5\ncustody_warn_share = 0.9\n"))
    assert set(cats(ws)) == {"PROXY_NOT_ASSESSED", "FLOWS_INCOMPLETE"}
    assert not any(w.category == "PARTIAL_SNAPSHOT" for w in run(snapshot_exists=False, snapshot_complete=False))


def test_proxy_masks_address_when_no_symbol():
    rows = [hold("R1", 1, True, "X", 1.0, 1.0, account="web3:bsc:m", venue="web3", network="bsc",
                 asset_id="evm:56:0x" + "7" * 40)]
    cc = [ContractCheck("R1", "bsc", "0x" + "7" * 40, None, "eip1967_proxy", None, "raw/x")]
    ws = run(rows=rows, contract_checks=cc, fmt_addr=lambda a: "MASKED")
    assert [w.title for w in ws if w.category == "PROXY"] == ["MASKED on bsc is an upgradeable proxy"]
