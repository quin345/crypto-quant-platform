"""Synthetic DashboardModel for `demo` and tests (SPEC-002 section 5.15.5).

Every value is invented. Addresses are fake and already masked. Deterministic: no clock.
"""
from __future__ import annotations

from datetime import datetime, timezone

from portfolio.types import (
    CONTRACT_VERSION, AllocationSlice, AllocationView, CoverageView, DashboardModel, DataQualityView, ErrorView,
    FlowMonth, FlowsView, FlowView, FreshnessItem, GapView, HeaderView, HoldingsView, HoldingView, IdleRow,
    IdleView, IncomeBar, IncomeRow, IncomeView, LpView, NavPoint, PerformanceView, PerpView, SubPeriodReturn,
    TwrResult, WarningItem,
)

FLOW_CONVENTION = (
    "External flows (Binance deposits and withdrawals) are applied at the start of each sub-period between "
    "consecutive complete snapshots and valued at the UTC daily close of the flow day (SPEC-001 §6.1, §6.4)."
)
ASSUMPTIONS = (
    "Holdings are priced at Binance last-trade prices at fetch time (USDT markets).",
    "Income and fees are valued at the as-of price, not at receipt.",
    "Flows are valued at the UTC daily close of the flow day.",
    "Endpoint limits and retention windows are unverified (SPEC-002 §5.12).",
    "USDT is assumed to equal 1 USD.",
    "On-chain external flows are not collected; web3 and portfolio TWR are not computed.",
    "Idle-capital cost is an estimate: current balance × current flexible APR.",
    "Pool-implied LP prices are informational and never used for NAV.",
    "Futures are valued as wallet balance plus exchange-reported unrealized PnL.",
)
COUNT_KEYS = (
    "holdings_priced", "holdings_unpriced", "ledger_undecoded", "unknown_tokens", "discovered_tokens",
    "normalize_issues", "coverage_errors", "coverage_truncated", "coverage_skipped", "coverage_unsupported",
    "snapshots_total", "snapshots_partial", "lp_positions", "lp_out_of_range", "lp_closed",
)


def _ms(y: int, mo: int, d: int, h: int = 0, mi: int = 0) -> int:
    return int(datetime(y, mo, d, h, mi, tzinfo=timezone.utc).timestamp() * 1000)


def sample_model(variant: str = "full") -> DashboardModel:
    if variant == "full":
        return _full()
    if variant == "empty":
        return _empty()
    raise ValueError(f"unknown sample variant: {variant!r}")


def _empty() -> DashboardModel:
    gen = _ms(2026, 12, 6, 10, 15)
    return DashboardModel(
        header=HeaderView(
            title="Portfolio Dashboard", generated_ms=gen, as_of_ms=None, run_id=None, nav_usd=None,
            nav_complete=False, priced_count=0, unpriced_count=0,
            warning_counts={"critical": 0, "warn": 0, "info": 0}, freshness=(), is_sample=True, masked=True,
            contract_version=CONTRACT_VERSION),
        allocation=AllocationView((), (), (), 0, None),
        holdings=HoldingsView((), (), 0, 0.0),
        perps=(), lps=(),
        income=IncomeView((), (), {}, (), 90, ()),
        flows=FlowsView((), (), ()),
        idle=IdleView((), 0.0, 0.0, ()),
        performance=PerformanceView((), (), (), 0, True, FLOW_CONVENTION),
        warnings=(),
        quality=DataQualityView((), (), {k: 0 for k in COUNT_KEYS}, (), None),
    )


def _full() -> DashboardModel:
    gen = _ms(2026, 12, 6, 10, 15)
    run_id = "20261206T101500Z"
    w_bsc = "main (0x1111…1111)"
    w_eth = "cold (0x2222…2222)"

    # (location, venue, network, account, wallet, asset, kind, class, qty, price, source, labels)
    spec = [
        ("binance:spot", "binance", None, "binance:spot", None, "BTC", "token", "volatile", 0.12, 60000.0, "binance_ticker", ()),
        ("binance:spot", "binance", None, "binance:spot", None, "USDT", "token", "stablecoin", 5000.0, 1.0, "usdt_par_assumed", ("USDT_USD_ASSUMED",)),
        ("binance:spot", "binance", None, "binance:spot", None, "BNB", "token", "volatile", 4.0, 600.0, "binance_ticker", ()),
        ("binance:usdm", "binance", None, "binance:usdm", None, "USDT", "token", "stablecoin", 3000.0, 1.0, "usdt_par_assumed", ("USDT_USD_ASSUMED",)),
        ("binance:usdm", "binance", None, "binance:usdm", None, "USDT", "unrealized_pnl", "stablecoin", 85.5, 1.0, "usdt_par_assumed", ("USDT_USD_ASSUMED",)),
        ("web3:bsc", "web3", "bsc", "bsc:main", w_bsc, "BNB", "native", "volatile", 6.5, 600.0, "binance_ticker", ()),
        ("web3:bsc", "web3", "bsc", "bsc:main", w_bsc, "USDT", "token", "stablecoin", 2500.0, 1.0, "usdt_par_assumed", ("USDT_USD_ASSUMED",)),
        ("web3:bsc", "web3", "bsc", "bsc:main:lp", w_bsc, "WBNB", "lp_underlying", "volatile", 2.0, 600.0, "binance_ticker", ("LP_SIDE",)),
        ("web3:bsc", "web3", "bsc", "bsc:main:lp", w_bsc, "USDT", "lp_underlying", "stablecoin", 1300.0, 1.0, "usdt_par_assumed", ("LP_SIDE", "USDT_USD_ASSUMED")),
        ("web3:ethereum", "web3", "ethereum", "ethereum:cold", w_eth, "ETH", "native", "volatile", 0.8, 3000.0, "binance_ticker", ()),
        ("web3:ethereum", "web3", "ethereum", "ethereum:cold", w_eth, "USDC", "token", "stablecoin", 1500.0, 1.0, "binance_ticker", ()),
        ("web3:ethereum", "web3", "ethereum", "ethereum:cold:lp", w_eth, "WETH", "lp_underlying", "volatile", 0.6, 3000.0, "binance_ticker", ("LP_SIDE", "OUT_OF_RANGE")),
    ]
    nav = sum(q * p for *_, q, p, _s, _l in spec)
    priced = tuple(sorted(
        (HoldingView(loc, ven, net, acc, wal, asset, kind, cls, q, p, q * p, q * p / nav, src, labels)
         for loc, ven, net, acc, wal, asset, kind, cls, q, p, src, labels in spec),
        key=lambda x: -(x.value_usd or 0.0)))
    unpriced = (
        HoldingView("web3:bsc", "web3", "bsc", "bsc:main", w_bsc, "XSTK", "token", "unpriced", 3.25, None, None, None,
                    "none", ("UNPRICED", "TOKENIZED_STOCK")),
        HoldingView("web3:bsc", "web3", "bsc", "bsc:main", w_bsc, "FAKEDROP", "token", "unpriced", 1250000.0, None, None,
                    None, "none", ("UNPRICED", "UNKNOWN_TOKEN", "DISCOVERED")),
    )

    def group(keyf, labelf=None) -> tuple[AllocationSlice, ...]:
        acc: dict[str, float] = {}
        for h in priced:
            acc[keyf(h)] = acc.get(keyf(h), 0.0) + (h.value_usd or 0.0)
        items = sorted(acc.items(), key=lambda kv: -kv[1])
        return tuple(AllocationSlice(k, (labelf or (lambda x: x))(k), v, v / nav) for k, v in items)

    by_asset_all = group(lambda h: h.asset)
    top = by_asset_all[:6]
    other = by_asset_all[6:]
    by_asset = top + ((AllocationSlice("other", "Other", sum(s.value_usd for s in other),
                                       sum(s.value_usd for s in other) / nav),) if other else ())
    binance_total = sum(h.value_usd or 0.0 for h in priced if h.venue == "binance")
    allocation = AllocationView(
        by_location=group(lambda h: h.location), by_asset=by_asset, by_class=group(lambda h: h.asset_class),
        unpriced_count=len(unpriced), custody_share=binance_total / nav)

    perps = (PerpView("BTCUSDT", "SHORT", -0.05, 61710.0, 60000.0, 3000.0, 85.5, 3.0, 78000.0),)

    lps = (
        LpView("bsc", "pancakeswap_v3", w_bsc, "1001", "WBNB/USDT", 0.25, -201000, -199000, -200000, 540.0, 660.0, 600.0,
               "USDT per WBNB", True, "WBNB", "USDT", 2.0, 1300.0, 2500.0, 0.0021, 1.9, 3.16, "collect_static_call", ()),
        LpView("ethereum", "uniswap_v3", w_eth, "2002", "WETH/USDC", 0.05, 193000, 195000, 192000, 3200.0, 3800.0, 3000.0,
               "USDC per WETH", False, "WETH", "USDC", 0.6, 0.0, 1800.0, 0.0, 4.2, 4.2, "tokens_owed",
               ("FEES_LOWER_BOUND", "OUT_OF_RANGE")),
    )

    income_rows = (
        IncomeRow("2026-11", "earn_reward", "BNB", 0.012, 7.2, ("VALUED_AT_ASOF_PRICE",)),
        IncomeRow("2026-11", "funding_fee", "USDT", 14.3, 14.3, ("VALUED_AT_ASOF_PRICE",)),
        IncomeRow("2026-11", "futures_commission", "USDT", -6.1, -6.1, ("VALUED_AT_ASOF_PRICE",)),
        IncomeRow("2026-11", "other_income", "ODDTKN", 12.5, None, ("UNPRICED", "VALUED_AT_ASOF_PRICE")),
        IncomeRow("2026-11", "realized_pnl", "USDT", 120.0, 120.0, ("VALUED_AT_ASOF_PRICE",)),
        IncomeRow("2026-10", "earn_reward", "BNB", 0.01, 6.0, ("VALUED_AT_ASOF_PRICE",)),
        IncomeRow("2026-10", "funding_fee", "USDT", -9.8, -9.8, ("VALUED_AT_ASOF_PRICE",)),
        IncomeRow("2026-10", "futures_commission", "USDT", -8.4, -8.4, ("VALUED_AT_ASOF_PRICE",)),
        IncomeRow("2026-10", "realized_pnl", "USDT", -45.0, -45.0, ("VALUED_AT_ASOF_PRICE",)),
        IncomeRow("2026-09", "earn_reward", "BNB", 0.009, 5.4, ("VALUED_AT_ASOF_PRICE",)),
        IncomeRow("2026-09", "funding_fee", "USDT", 3.2, 3.2, ("VALUED_AT_ASOF_PRICE",)),
        IncomeRow("2026-09", "futures_commission", "USDT", -4.0, -4.0, ("VALUED_AT_ASOF_PRICE",)),
        IncomeRow("2026-09", "realized_pnl", "USDT", 60.0, 60.0, ("VALUED_AT_ASOF_PRICE",)),
    )
    bars = tuple(sorted((IncomeBar(r.month, r.category, r.value_usd) for r in income_rows if r.value_usd is not None),
                        key=lambda b: (b.month, b.category)))
    totals: dict[str, float] = {}
    for b in bars:
        totals[b.category] = totals.get(b.category, 0.0) + b.value_usd
    income = IncomeView(income_rows, bars, dict(sorted(totals.items())), ("2026-09", "2026-10", "2026-11"), 90,
                        ("Negative funding = paid; commissions are negative.",
                         "Rows without a price are listed but excluded from bars and totals."))

    flow_rows = (
        FlowView(_ms(2026, 11, 20, 8, 30), "withdrawal", "USDT", -1500.0, -1500.0, 1.0, "BSC", "completed", "0xaaaa…aaaa", ()),
        FlowView(_ms(2026, 10, 12, 14, 5), "deposit", "LDO", 40.0, None, None, "ETH", "completed", "0xbbbb…bbbb", ("FLOW_UNPRICED",)),
        FlowView(_ms(2026, 10, 3, 9, 0), "deposit", "BTC", 0.05, 3000.0, None, "BTC", "completed", "0xcccc…cccc", ()),
        FlowView(_ms(2026, 9, 14, 16, 45), "deposit", "USDT", 5000.0, 5000.0, None, "BSC", "completed", "0xdddd…dddd", ()),
    )
    flows = FlowsView(flow_rows, (
        FlowMonth("2026-09", 5000.0, 0.0, 5000.0, 0),
        FlowMonth("2026-10", 3000.0, 0.0, 3000.0, 1),
        FlowMonth("2026-11", 0.0, -1500.0, -1500.0, 0),
    ), ("Binance Pay, P2P, fiat, Convert and sub-account transfers are not collected.",))

    idle = IdleView((
        IdleRow("binance:spot", "USDT", 5000.0, 5000.0, 0.045, 225.0, 18.75, "binance_simple_earn_flexible", ("ESTIMATE",)),
        IdleRow("web3:bsc", "USDT", 2500.0, 2500.0, 0.045, 112.5, 9.375, "binance_simple_earn_flexible",
                ("ESTIMATE", "BENCHMARK_PROXY")),
        IdleRow("web3:ethereum", "USDC", 1500.0, 1500.0, None, None, None, "none", ("ESTIMATE", "BENCHMARK_PROXY")),
    ), 9000.0, 337.5, (
        "Advertised flexible APR is not a realized yield.",
        "Tier caps and subscription limits are not modeled.",
        "Web3 rows are compared with a Binance rate that carries different risk.",
        "Futures margin is excluded.",
    ))

    t0, t1, t2, t3 = _ms(2026, 11, 15, 9), _ms(2026, 11, 22, 9), _ms(2026, 11, 29, 9), _ms(2026, 12, 6, 10, 15)
    nav_b = {t0: 19000.0, t1: 17400.0, t2: 17550.0, t3: binance_total}
    nav_w = {t0: 13800.0, t1: 14000.0, t2: 14300.0, t3: nav - binance_total}
    pts = []
    for t in (t0, t1, t2, t3):
        done = t != t3
        pts.append(NavPoint(t, "binance", nav_b[t], done, 0 if done else 2))
        pts.append(NavPoint(t, "web3", nav_w[t], done, 0 if done else 2))
        pts.append(NavPoint(t, "portfolio", nav_b[t] + nav_w[t], done, 0 if done else 2))
    flow1 = -1500.0
    r1 = (nav_b[t1] - nav_b[t0] - flow1) / (nav_b[t0] + flow1)
    r2 = (nav_b[t2] - nav_b[t1]) / nav_b[t1]
    subs = (SubPeriodReturn("binance", t0, t1, nav_b[t0], nav_b[t1], flow1, r1, True, ()),
            SubPeriodReturn("binance", t1, t2, nav_b[t1], nav_b[t2], 0.0, r2, True, ()))
    twr_b = (1 + r1) * (1 + r2) - 1
    performance = PerformanceView(
        tuple(pts),
        (TwrResult("binance", twr_b, None, t0, t2, 2, 2, None, ()),
         TwrResult("web3", None, None, None, None, 0, 0, "ONCHAIN_FLOWS_NOT_COLLECTED", ()),
         TwrResult("portfolio", None, None, None, None, 0, 0, "ONCHAIN_FLOWS_NOT_COLLECTED", ())),
        subs, 4, False, FLOW_CONVENTION)

    warnings = (
        WarningItem("critical", "PARTIAL_SNAPSHOT", "Latest snapshot is partial",
                    "One LP position could not be read; NAV is a lower bound and the snapshot is excluded from returns.", None),
        WarningItem("warn", "COVERAGE_ERROR", "1 request(s) failed", "rpc:lp_position failed after 5 retries (HTTP 429).", "bsc main"),
        WarningItem("warn", "COVERAGE_TRUNCATED", "History truncated for GET /sapi/v1/capital/withdraw/history all",
                    "Raise max_pages_per_window to fetch the missing window.", None),
        WarningItem("warn", "LP_OUT_OF_RANGE", "WETH/USDC #2002 out of range: earning no fees",
                    "Current pool price is below the position range.", "ethereum cold"),
        WarningItem("warn", "UNKNOWN_TOKEN", "Unknown token FAKEDROP on bsc: do not interact (no approvals, swaps, or links)",
                    "Discovered automatically; never priced.", "bsc main"),
        WarningItem("warn", "STALE_DATA", "Binance history data is 30 h old", "Older than stale_after_hours.", None),
        WarningItem("info", "TOKENIZED_STOCK", "XSTK: tokenized stock, unpriced", "Excluded from NAV.", "bsc main"),
        WarningItem("info", "FUTURES_EXPOSURE", "Open futures: BTCUSDT notional $3,000.00", "Short position.", None),
        WarningItem("info", "CUSTODY", f"{binance_total / nav:.0%} of priced NAV is on one exchange", "Counterparty concentration.", None),
        WarningItem("info", "USDT_ASSUMPTION", "USDT valued at 1 USD (no USD market)", "", None),
        WarningItem("info", "PROXY_NOT_ASSESSED",
                    "Upgradeability of other token contracts was not assessed (only EIP-1967 slots probed)", "", None),
        WarningItem("info", "FLOWS_INCOMPLETE", "Binance Pay, P2P, fiat, Convert and sub-account transfers are not collected",
                    "Binance TWR may be distorted if those products are used.", None),
    )
    counts_w = {"critical": 0, "warn": 0, "info": 0}
    for w in warnings:
        counts_w[w.severity] += 1

    h_ok = _ms(2026, 12, 6, 10, 14)
    freshness = (
        FreshnessItem("Prices", h_ok, 0.0, False, "ok"),
        FreshnessItem("Binance balances", h_ok, 0.0, False, "ok"),
        FreshnessItem("Binance history", _ms(2026, 12, 5, 4, 0), 30.3, True, "ok"),
        FreshnessItem("bsc RPC", _ms(2026, 12, 5, 9, 0), 25.3, True, "error"),
        FreshnessItem("ethereum RPC", h_ok, 0.0, False, "ok"),
    )

    cov = (
        CoverageView("binance_public", "GET /api/v3/ticker/price", "all", "price", "ok", None, None, (), h_ok, 1, 0, 0, 0, 1500),
        CoverageView("binance_signed", "GET /api/v3/account", "spot", "balance", "ok", None, None, (), h_ok, 1, 0, 0, 0, 12),
        CoverageView("binance_signed", "GET /sapi/v1/capital/deposit/hisrec", "all", "history", "ok", _ms(2026, 9, 7),
                     t3, (), h_ok, 13, 0, 0, 0, 3),
        CoverageView("binance_signed", "GET /sapi/v1/capital/withdraw/history", "all", "history", "truncated",
                     _ms(2026, 9, 7), t3, (GapView(_ms(2026, 10, 20), _ms(2026, 10, 27), "TRUNCATED"),), h_ok,
                     12, 0, 0, 1, 1),
        CoverageView("binance_signed", "GET /fapi/v2/account", "usdm", "balance", "ok", None, None, (), h_ok, 1, 0, 0, 0, 2),
        CoverageView("rpc", "rpc:eth_getBalance", "bsc:main", "balance", "ok", None, None, (), h_ok, 1, 0, 0, 0, 1),
        CoverageView("rpc", "rpc:lp_position", "bsc:main", "lp", "error", None, None, (), _ms(2026, 12, 5, 9, 0), 0, 0, 1, 0, 0),
        CoverageView("rpc", "rpc:eth_getBalance", "ethereum:cold", "balance", "ok", None, None, (), h_ok, 1, 0, 0, 0, 1),
        CoverageView("rpc", "rpc:lp_position", "ethereum:cold", "lp", "ok", None, None, (), h_ok, 1, 0, 0, 0, 1),
    )
    quality = DataQualityView(
        cov,
        (ErrorView(h_ok, "rpc", "rpc:lp_position", "bsc:main", "HTTP 429 after 5 retries"),),
        {"holdings_priced": len(priced), "holdings_unpriced": len(unpriced), "ledger_undecoded": 0, "unknown_tokens": 1,
         "discovered_tokens": 1, "normalize_issues": 0, "coverage_errors": 1, "coverage_truncated": 1,
         "coverage_skipped": 0, "coverage_unsupported": 0, "snapshots_total": 4, "snapshots_partial": 1,
         "lp_positions": 2, "lp_out_of_range": 1, "lp_closed": 0},
        ASSUMPTIONS, "0.1.0")

    header = HeaderView(
        title="Portfolio Dashboard", generated_ms=gen, as_of_ms=t3, run_id=run_id, nav_usd=nav, nav_complete=False,
        priced_count=len(priced), unpriced_count=len(unpriced), warning_counts=counts_w, freshness=freshness,
        is_sample=True, masked=True, contract_version=CONTRACT_VERSION)
    return DashboardModel(header, allocation, HoldingsView(priced, unpriced, 0, 0.0), perps, lps, income, flows, idle,
                          performance, warnings, quality)
