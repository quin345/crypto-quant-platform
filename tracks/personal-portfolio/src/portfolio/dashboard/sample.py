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


# ------------------------------------------------------------------ SPEC-003 WP-G: sample ledger
# Synthetic trades and transactions for `demo` and tests. Every row is invented; hashes and
# addresses are fake. Deterministic: no clock, no randomness.
def make_leg(group: str, ts: int, venue: str, account: str, asset: str, qty: str, event_type: str,
             subtype: str, role: str, *, network: str | None = None, tx: str | None = None,
             order: str | None = None, trade: str | None = None, symbol: str | None = None,
             hint: float | None = None, labels: tuple[str, ...] = (), source: str | None = None,
             counterparty: str | None = None, idx: int = 0, status: str = "ok"):
    """One `LedgerLeg` built to the SPEC-003 section 4 mapping. `qty` is the exact decimal string."""
    from portfolio.types import LedgerLeg
    return LedgerLeg(
        ledger_id=f"{group}:{idx}:{role}:{asset}", event_group_id=group, ts_event=ts, ts_source_field="time",
        ts_ingested=ts, venue=venue, network=network, account=account, asset=asset, quantity=float(qty),
        quantity_dec=qty, event_type=event_type, event_subtype=subtype, leg_role=role, status=status,
        tx_hash=tx, order_id=order, trade_id=trade, symbol=symbol, counterparty=counterparty,
        price_hint=hint, source=source or ("binance_signed" if venue == "binance" else "rpc"),
        source_endpoint="SAMPLE", raw_ref="sample", raw_sha256="", normalizer_version="sample", labels=labels)


SAMPLE_PRICES = {"USDT": "1", "USDC": "1", "BTC": "64000", "ETH": "3200", "BNB": "600", "SOL": "150"}


def sample_price_fn(asset: str, ts: int):
    from decimal import Decimal
    p = SAMPLE_PRICES.get(asset.upper())
    return None if p is None else Decimal(p)


def _hx(n: int) -> str:
    return "0x" + format(n * 7919, "x").rjust(64, "a")[-64:]


def sample_ledger() -> list:
    """About 70 event groups across Aug-Dec 2026: spot, futures, convert, dust, earn, transfers
    (one matched by hash, one inferred, two unmatched), wallet gas and swaps, an unpriced asset."""
    L: list = []
    spot, usdm = "binance:spot", "binance:usdm"
    wallet = "web3:ethereum:9f3c1a"
    n = 0
    day = 86_400_000
    t0 = _ms(2026, 8, 20, 9, 30)

    def trade(ts, base, side, qty, px, quote="USDT", fee_bnb="0.0004"):
        nonlocal n
        n += 1
        g = f"spot-{n}"
        sym = base + quote
        sgn = 1 if side == "BUY" else -1
        from decimal import Decimal
        qd, pd = Decimal(qty), Decimal(px)
        L.extend([
            make_leg(g, ts, "binance", spot, base, f"{sgn * qd:f}", "trade", "spot", "principal", order=str(7000 + n),
                     trade=str(9000 + n), symbol=sym, hint=float(pd)),
            make_leg(g, ts, "binance", spot, quote, f"{-sgn * qd * pd:f}", "trade", "spot", "counter", order=str(7000 + n),
                     trade=str(9000 + n), symbol=sym, idx=1),
            make_leg(g, ts, "binance", spot, "BNB", f"-{fee_bnb}", "trade", "spot", "fee", order=str(7000 + n),
                     trade=str(9000 + n), symbol=sym, idx=2)])

    # spot: BTC and ETH accumulation, partial sales
    for k in range(6):
        trade(t0 + k * 9 * day, "BTC", "BUY", "0.0" + str(10 + k), str(60000 + k * 900))
    for k in range(5):
        trade(t0 + (k * 11 + 2) * day, "ETH", "BUY", "0." + str(5 + k), str(3000 + k * 70))
    trade(t0 + 62 * day, "BTC", "SELL", "0.045", "66100")
    trade(t0 + 70 * day, "ETH", "SELL", "1.2", "3350")
    trade(t0 + 75 * day, "SOL", "BUY", "12", "148")
    trade(t0 + 80 * day, "SOL", "SELL", "5", "155")
    # a token with no market: stays UNPRICED, excluded from the FIFO result and counted
    n += 1
    L.extend([
        make_leg(f"spot-{n}", t0 + 40 * day, "binance", spot, "XSTK", "250", "trade", "spot", "principal",
                 order=str(7000 + n), symbol="XSTKUSDT", hint=0.8),
        make_leg(f"spot-{n}", t0 + 40 * day, "binance", spot, "USDT", "-200", "trade", "spot", "counter",
                 order=str(7000 + n), symbol="XSTKUSDT", idx=1)])
    # convert and dust
    L.extend([
        make_leg("convert-1", t0 + 30 * day, "binance", spot, "ETH", "0.1", "trade", "convert", "principal", hint=3180.0),
        make_leg("convert-1", t0 + 30 * day, "binance", spot, "USDT", "-318", "trade", "convert", "counter", idx=1)])
    L.extend([
        make_leg("dust-1", t0 + 45 * day, "binance", spot, "ADA", "-3.1", "trade", "dust", "principal"),
        make_leg("dust-1", t0 + 45 * day, "binance", spot, "DOGE", "-41", "trade", "dust", "principal", idx=1),
        make_leg("dust-1", t0 + 45 * day, "binance", spot, "BNB", "0.0042", "trade", "dust", "counter", idx=2),
        make_leg("dust-1", t0 + 45 * day, "binance", spot, "BNB", "-0.0001", "trade", "dust", "fee", idx=3)])
    # earn
    for k in range(4):
        L.append(make_leg(f"earn-{k}", t0 + (20 + k * 18) * day, "binance", "binance:earn_flex", "USDT",
                          f"0.{40 + k}", "reward", "earn_reward", "reward"))
    # futures: fills with realised PnL (income rows are authoritative), commission and funding
    for k in range(8):
        ts = t0 + (35 + k * 5) * day
        side = "" if k % 2 == 0 else "-"
        g = f"fut-{k}"
        L.extend([
            make_leg(g, ts, "binance", usdm, "BTCUSDT-PERP", f"{side}0.05", "trade", "usdm_fill", "principal",
                     trade=str(5000 + k), symbol="BTCUSDT", hint=63000.0 + k * 400),
            make_leg(g, ts, "binance", usdm, "USDT", ("0" if k % 2 == 0 else f"{(k - 3) * 11}.25"), "trade", "usdm_fill",
                     "pnl", trade=str(5000 + k), symbol="BTCUSDT", idx=1),
            make_leg(g, ts, "binance", usdm, "USDT", "-1.26", "trade", "usdm_fill", "fee", trade=str(5000 + k),
                     symbol="BTCUSDT", idx=2)])
        if k % 2 == 1:
            L.append(make_leg(f"inc-pnl-{k}", ts, "binance", usdm, "USDT", f"{(k - 3) * 11}.25", "realized_pnl",
                              "usdm_income:REALIZED_PNL", "pnl", symbol="BTCUSDT"))
    for k in range(10):
        L.append(make_leg(f"fund-{k}", t0 + (36 + k * 8) * day, "binance", usdm, "USDT",
                          ("-" if k % 3 else "") + f"0.{12 + k}", "funding", "usdm_income:FUNDING_FEE", "funding"))
    # transfers: matched by hash (withdrawal -> wallet), wallet -> Binance, inferred, unmatched
    h1, h2 = _hx(11), _hx(12)
    L.extend([
        make_leg("wd-1", t0 + 50 * day, "binance", spot, "USDT", "-1500", "withdrawal", "onchain", "principal",
                 network="ETH", tx=h1, counterparty="0x" + "ab" * 20),
        make_leg("wd-1", t0 + 50 * day, "binance", spot, "USDT", "-1", "fee", "withdraw_fee", "fee", network="ETH",
                 tx=h1, idx=1),
        make_leg("w3-dep-1", t0 + 50 * day + 600_000, "web3", wallet, "USDT", "1500", "transfer", "token", "principal",
                 network="ethereum", tx=h1, counterparty="binance")])
    L.extend([
        make_leg("w3-out-1", t0 + 66 * day, "web3", wallet, "ETH", "-0.8", "transfer", "native", "principal",
                 network="ethereum", tx=h2),
        make_leg("w3-out-1", t0 + 66 * day, "web3", wallet, "ETH", "-0.00091", "fee", "gas", "fee", network="ethereum",
                 tx=h2, idx=1),
        make_leg("dep-1", t0 + 66 * day + 900_000, "binance", spot, "ETH", "0.8", "deposit", "onchain", "principal",
                 network="ETH", tx=h2)])
    L.extend([      # no usable hash on the wallet side: paired by time and amount, flagged INFERRED
        make_leg("wd-2", t0 + 72 * day, "binance", spot, "USDC", "-500", "withdrawal", "onchain", "principal",
                 network="ETH", tx=_hx(13)),
        make_leg("w3-dep-2", t0 + 72 * day + 1_200_000, "web3", wallet, "USDC", "499.9", "transfer", "token", "principal",
                 network="ethereum", tx=_hx(14))])
    L.append(make_leg("wd-3", t0 + 77 * day, "binance", spot, "BTC", "-0.02", "withdrawal", "onchain", "principal",
                      network="BTC", tx="sample-btc-tx-0003"))
    L.append(make_leg("w3-dep-3", t0 + 79 * day, "web3", wallet, "USDT", "220", "transfer", "token", "principal",
                      network="ethereum", tx=_hx(15)))
    L.append(make_leg("fiat-1", t0 + 2 * day, "binance", spot, "EUR", "1000", "deposit", "fiat", "principal"))
    # wallet: swap, gas on a failed call, spam airdrop
    h3 = _hx(16)
    L.extend([
        make_leg("w3-swap-1", t0 + 55 * day, "web3", wallet, "USDT", "-400", "swap", "dex_swap", "principal", network="ethereum",
                 tx=h3, labels=("INFERRED",)),
        make_leg("w3-swap-1", t0 + 55 * day, "web3", wallet, "ETH", "0.125", "swap", "dex_swap", "counter", network="ethereum",
                 tx=h3, labels=("INFERRED",), idx=1),
        make_leg("w3-swap-1", t0 + 55 * day, "web3", wallet, "ETH", "-0.0031", "fee", "gas", "fee", network="ethereum",
                 tx=h3, idx=2)])
    L.append(make_leg("w3-fail-1", t0 + 58 * day, "web3", wallet, "ETH", "-0.0007", "fee", "gas", "fee", network="ethereum",
                      tx=_hx(17), status="failed", labels=("UNDECODED",)))
    L.append(make_leg("w3-spam-1", t0 + 60 * day, "web3", wallet, "FREE<b>DROP</b>", "100000", "transfer", "token",
                      "principal", network="ethereum", tx=_hx(18), labels=("SPAM",)))
    return L


def sample_coverage() -> list:
    from portfolio.types import CoverageRow
    t0 = _ms(2026, 8, 20)
    now = _ms(2026, 12, 6, 10, 15)

    def c(source, endpoint, scope, start, end, status, rows):
        return CoverageRow("20261206T101500Z", source, endpoint, scope, "history", start, end, status, rows,
                           200, None, now, "sample")
    day = 86_400_000
    return [
        c("binance_signed", "GET /api/v3/myTrades", "BTCUSDT", t0, t0 + 30 * day, "ok", 6),
        c("binance_signed", "GET /api/v3/myTrades", "BTCUSDT", t0 + 30 * day, t0 + 60 * day, "ok", 2),
        c("binance_signed", "GET /sapi/v1/capital/withdraw/history", "all", t0, t0 + 90 * day, "ok", 3),
        c("binance_signed", "GET /fapi/v1/userTrades", "BTCUSDT", t0, t0 + 7 * day, "empty", 0),
        c("rpc", "etherscan:txlist", "ethereum", t0 + 40 * day, t0 + 90 * day, "ok", 7),
        c("rpc", "etherscan:txlist", "ethereum", t0, t0 + 40 * day, "truncated", 10000),
    ]


def sample_dci_positions() -> list:
    from portfolio.types import DciPositionRow
    now, day = _ms(2026, 12, 6, 10, 15), 86_400_000

    def p(pid, status, kind, invest, target, strike, amount, apr, days, ago, exercised=None, price=None, asset=None,
          paid=None):
        ts = now - ago * day
        return DciPositionRow("20261206T101500Z", now, pid, status, kind, invest, target, strike, amount, apr, days, ts,
                              ts, ts + days * day, exercised, price, asset, paid, "sample")
    return [
        p("sample-1", "SETTLED", "PUT", "USDT", "BTC", "58000", "100", "1.2", 3, 20, False, "61200", "USDT", "100.98"),
        p("sample-2", "SETTLED", "PUT", "USDT", "ETH", "3000", "60", "0.9", 1, 12, True, "2950", "ETH", "0.02004932"),
        p("sample-3", "PURCHASE_SUCCESS", "CALL", "BTC", "USDT", "72000", "0.01", "0.8", 7, 2),
        p("sample-4", "PURCHASE_SUCCESS", "PUT", "USDT", "BTC", "57000", "150", "0.75", 5, 1),
    ]


def sample_trades_view():
    """Trades and Transactions view over the sample ledger (is_sample=True, masked)."""
    from portfolio.trades import derive, make_view
    d = derive(sample_ledger(), sample_coverage(), sample_price_fn, dci_positions=sample_dci_positions())
    return make_view(d, embed_limit=5000, page_size=25, mask=True, is_sample=True, csv_hint="")
