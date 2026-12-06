import dataclasses
import json

import pytest
from a_helpers import ADDR, TXH, bal, cov, full_binance_cov, hold, leg, make_cfg, make_paths, ms, quote

from portfolio import tables
from portfolio.build import run_build
from portfolio.model import build_dashboard_model
from portfolio.raw_store import RawStore
from portfolio.types import (
    ContractCheck, DashboardModel, EarnRate, LpPositionRow, NoDataError, NormalizedBatch,
    NormalizeIssue, PerpPositionRow, RawRecord,
)

NOW = ms(2026, 12, 6, 12)
TS = ms(2026, 12, 6, 10)
TOK0, TOK1 = "0x" + "11" * 20, "0x" + "22" * 20
WALLET = f'[[wallets]]\nlabel = "main"\naddress = "{ADDR}"\nnetworks = ["bsc"]\n'


def cfg_with_wallet(extra=""):
    return make_cfg(WALLET + extra)


def wallet_cov(cfg, run="R1", ts=TS):
    out = [cov(run, "rpc:eth_getBalance", "bsc:main", kind="balance", ts=ts)]
    out += [cov(run, "rpc:erc20_balanceOf", f"bsc:main:{t.address}", kind="balance", ts=ts)
            for t in cfg.networks["bsc"].tokens]
    out += [cov(run, "rpc:lp_enumerate", f"bsc:main:{l.protocol}", kind="lp", ts=ts)
            for l in cfg.networks["bsc"].lp_managers]
    out.append(cov(run, "rpc:lp_position", "bsc:main:pancakeswap_v3:42", kind="lp", ts=ts))
    return out


def lp_row(run="R1", ts=TS, in_range=False, closed=False):
    return LpPositionRow(
        run_id=run, ts_fetched=ts, block_number=1, network="bsc", wallet_label="main", address=ADDR,
        protocol="pancakeswap_v3", position_manager="0x" + "33" * 20, token_id="42", pool="0x" + "44" * 20,
        token0=TOK0, token1=TOK1, symbol0="WBNB", symbol1="USDT", decimals0=18, decimals1=18, fee=500,
        tick_lower=-10, tick_upper=10, tick_current=20, liquidity="1000", sqrt_price_x96="1",
        amount0=0.0, amount1=10.0, fees0=0.1, fees1=0.0, fees_method="collect_static", in_range=in_range,
        price_lower=0.9, price_upper=1.1, price_current=1.2,
        labels=("LP_CLOSED",) if closed else ("OUT_OF_RANGE", "FEES_LOWER_BOUND"), raw_ref="raw/x")


def batch(cfg, run="R1", ts=TS, *, with_wallet=True) -> NormalizedBatch:
    bals = [
        bal(run, ts, "binance:spot", "USDT", 1000.0),
        bal(run, ts, "binance:spot", "BTC", 0.01),
        bal(run, ts, "binance:spot", "LDO", 5.0),
        bal(run, ts, "binance:earn_locked", "BNB", 1.5),
        bal(run, ts, "binance:usdm", "USDT", 200.0),
        bal(run, ts, "binance:usdm", "USDT", -3.5, kind="unrealized_pnl"),
    ]
    covs = full_binance_cov(run, ts)
    covs += [cov(run, "GET /sapi/v1/capital/deposit/hisrec", "all", kind="history", ws=ts - 90 * 86_400_000,
                 we=ts, ts=ts, rows=1),
             cov(run, "GET /sapi/v1/capital/withdraw/history", "all", kind="history", ws=ts - 90 * 86_400_000,
                 we=ts, ts=ts, rows=0),
             cov(run, "GET /api/v3/myTrades", "BTC/USDT", "error", kind="history", ts=ts, error="HTTP 400")]
    lps, checks = [], []
    if with_wallet:
        bals += [
            bal(run, ts, "web3:bsc:main", "BNB", 2.0, venue="web3", kind="native", network="bsc",
                wallet="main", address=ADDR, asset_id="native:56"),
            bal(run, ts, "web3:bsc:main", "JUNK", 9.0, venue="web3", network="bsc", wallet="main",
                address=ADDR, price_symbol=None, asset_id="evm:56:0x" + "55" * 20, labels=("UNKNOWN_TOKEN",)),
            bal(run, ts, "web3:bsc:main:lp", "USDT", 10.0, venue="web3", kind="lp_underlying", network="bsc",
                wallet="main", address=ADDR, price_symbol="USDT", asset_id=f"evm:56:{TOK1}",
                ref="pancakeswap_v3:42", labels=("LP_SIDE", "OUT_OF_RANGE")),
            bal(run, ts, "web3:bsc:main:lp", "WBNB", 0.1, venue="web3", kind="lp_fees", network="bsc",
                wallet="main", address=ADDR, price_symbol="BNB", asset_id=f"evm:56:{TOK0}",
                ref="pancakeswap_v3:42", labels=("LP_SIDE", "OUT_OF_RANGE")),
        ]
        covs += wallet_cov(cfg, run, ts)
        lps = [lp_row(run, ts)]
        checks = [ContractCheck(run, "bsc", "0x" + "55" * 20, "JUNK", "eip1967_proxy", None, "raw/x")]
    return NormalizedBatch(
        ledger=(leg("deposit", "onchain", "USDT", 50.0, ts - 86_400_000, tx=TXH, network="ETH", status="1"),
                leg("funding", "funding_fee", "USDT", -0.5, ts - 1000, role="funding", account="binance:usdm")),
        balances=tuple(bals),
        lp_positions=tuple(lps),
        perp_positions=(PerpPositionRow(run, ts, "BTCUSDT", "BOTH", -0.002, 60000.0, 58250.0, -3.5, -116.5, 3.0,
                                        None, "USDT", "raw/x"),
                        PerpPositionRow(run, ts, "ETHUSDT", "BOTH", 0.0, None, None, None, None, None, None, "USDT", "raw/x")),
        prices=(quote(run, "BTCUSDT", 60000.0, ts=ts), quote(run, "BNBUSDT", 600.0, ts=ts),
                quote(run, "USDCUSDT", 0.9998, ts=ts)),
        earn_rates=(EarnRate(run, ts, "USDT", "USDT001", 0.05, True, None, "raw/x"),),
        coverage=tuple(covs), contract_checks=tuple(checks),
        issues=(NormalizeIssue(run, "raw/x", "GET /x", "warn", "bad field"),))


def fake_norm(b):
    return lambda records, cfg: b


def strings(obj):
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, (tuple, list)):
        for x in obj:
            yield from strings(x)
    elif isinstance(obj, dict):
        for k, v in obj.items():
            yield from strings(k)
            yield from strings(v)
    elif dataclasses.is_dataclass(obj):
        for f in dataclasses.fields(obj):
            yield from strings(getattr(obj, f.name))


def table_hashes(paths):
    out = {}
    for name, spec in tables.TABLES.items():
        out[name] = tables.content_hash(tables.read_table(paths.normalized, name), spec.sort_key)
    for rid, rows in tables.read_snapshots(paths.snapshots).items():
        out[f"snap:{rid}"] = tables.content_hash(rows, tables.HOLDINGS_SORT_KEY)
    return out


# ------------------------------------------------------------------ build
def test_build_idempotent_and_snapshot_written_once(tmp_path):
    cfg, paths = cfg_with_wallet(), make_paths(tmp_path)
    store = RawStore(paths.raw)
    store.write(RawRecord("R1", 1, "binance_public", "e", "s", "meta", {}, None, None, 1, "ok", 200, "{}", None))
    seen = []

    def norm(records, c):
        seen.extend(records)
        return batch(cfg)

    s1 = run_build(cfg, paths, normalizer=norm)
    assert len(seen) == 1 and seen[0].run_id == "R1"                      # records came from RawStore
    assert s1.latest_run_id == "R1" and s1.snapshots_written == ("R1",)
    assert s1.latest_snapshot_complete is True and s1.coverage_errors == 1 and s1.normalize_issues == 1
    assert s1.ledger_rows == 2 and s1.balance_rows == 10
    h1 = table_hashes(paths)
    assert len(h1) == 10 and (paths.normalized / "coverage.parquet").exists()
    snap_file = paths.snapshots / "holdings" / "R1.parquet"
    m = snap_file.stat().st_mtime_ns
    s2 = run_build(cfg, paths, normalizer=norm)
    assert table_hashes(paths) == h1                                       # AC10
    assert s2.snapshots_written == () and s2.latest_snapshot_complete is True
    assert snap_file.stat().st_mtime_ns == m
    s3 = run_build(cfg, paths, rebuild_snapshots=True, normalizer=norm)
    assert s3.snapshots_written == ("R1",) and table_hashes(paths) == h1


def test_build_ledger_dedup_and_partial_snapshot(tmp_path):
    cfg, paths = make_cfg(), make_paths(tmp_path)
    b = batch(cfg, with_wallet=False)
    d1 = b.ledger[0]
    d2 = dataclasses.replace(d1, ts_ingested=99, raw_ref="raw/newer")
    b = dataclasses.replace(b, ledger=(d1, d2),
                            coverage=tuple(c for c in b.coverage if "fapi" not in c.endpoint))
    RawStore(paths.raw).write(RawRecord("R1", 1, "binance_public", "e", "s", "meta", {}, None, None, 1, "ok", 200, "", None))
    s = run_build(cfg, paths, normalizer=fake_norm(b))
    assert s.ledger_rows == 1 and s.latest_snapshot_complete is False
    assert tables.read_table(paths.normalized, "ledger")[0].raw_ref == "raw/newer"
    rows = tables.read_snapshots(paths.snapshots)["R1"]
    assert all("PARTIAL_SNAPSHOT" in r.labels and not r.snapshot_complete for r in rows)


def test_build_empty_store(tmp_path):
    paths = make_paths(tmp_path)
    s = run_build(make_cfg(), paths, normalizer=fake_norm(NormalizedBatch()))
    assert s.latest_run_id is None and s.snapshots_written == () and s.latest_snapshot_complete is None
    assert (paths.normalized / "coverage.parquet").exists()


# ------------------------------------------------------------------ model
def built(tmp_path, cfg):
    paths = make_paths(tmp_path)
    run_build(cfg, paths, normalizer=fake_norm(batch(cfg)))
    return paths


def test_model_no_data(tmp_path):
    with pytest.raises(NoDataError):
        build_dashboard_model(make_cfg(), make_paths(tmp_path), now_ms=NOW)


def test_model_masked_hides_every_configured_address_ac5(tmp_path):
    cfg = cfg_with_wallet()
    m = build_dashboard_model(cfg, built(tmp_path, cfg), now_ms=NOW)
    assert isinstance(m, DashboardModel) and m.header.masked
    allstr = list(strings(m))
    assert allstr
    assert not any(ADDR in s or ADDR.upper() in s.upper() for s in allstr)
    assert not any(TXH in s for s in allstr)
    assert any("0xabab…abab" in s for s in allstr)              # masked form shown
    h = [x for x in m.holdings.priced + m.holdings.unpriced if x.wallet_display]
    assert all(x.wallet_display == "main (0xabab…abab)" for x in h)
    assert m.flows.rows[0].tx_display == TXH[:6] + "…" + TXH[-4:]


def test_model_unmasked_shows_addresses(tmp_path):
    cfg = cfg_with_wallet("\n")
    cfg = dataclasses.replace(cfg, general=dataclasses.replace(cfg.general, mask_addresses=False))
    m = build_dashboard_model(cfg, built(tmp_path, cfg), now_ms=NOW)
    assert not m.header.masked
    allstr = list(strings(m))
    assert any(ADDR in s for s in allstr) and any(TXH in s for s in allstr)
    assert m.lps[0].wallet_display == f"main ({ADDR})"


def test_model_contents(tmp_path):
    cfg = cfg_with_wallet()
    m = build_dashboard_model(cfg, built(tmp_path, cfg), now_ms=NOW)
    h = m.header
    # NAV: 1000 + 600 + 900 + 200 - 3.5 + 1200 (2 BNB) + 10 (LP USDT) + 60 (LP fee 0.1 BNB) ; LDO/JUNK unpriced
    expected = 1000 + 600 + 900 + 200 - 3.5 + 1200 + 10 + 60
    assert h.nav_usd == pytest.approx(expected) and h.nav_complete
    assert (h.priced_count, h.unpriced_count) == (8, 2) and h.as_of_ms == TS and h.run_id == "R1"
    assert h.title == "Portfolio Dashboard" and h.generated_ms == NOW and not h.is_sample
    assert set(h.warning_counts) == {"info", "warn", "critical"}
    assert [f.source for f in h.freshness][:3] == ["Prices", "Binance balances", "Binance history"]
    # holdings
    assert [x.asset for x in m.holdings.unpriced] == ["LDO", "JUNK"] or {x.asset for x in m.holdings.unpriced} == {"LDO", "JUNK"}
    vals = [x.value_usd for x in m.holdings.priced]
    assert vals == sorted(vals, reverse=True)
    assert any(x.asset_kind == "unrealized_pnl" and x.value_usd == -3.5 for x in m.holdings.priced)
    assert sum(x.share for x in m.holdings.priced) == pytest.approx(1.0)
    # allocation
    a = m.allocation
    assert sum(s.value_usd for s in a.by_location) == pytest.approx(expected)
    assert {s.key for s in a.by_location} >= {"binance:spot", "web3:bsc", "binance:usdm"}
    assert [s.key for s in a.by_class] == ["stablecoin", "volatile"]
    assert sum(s.value_usd for s in a.by_asset) == pytest.approx(expected)
    assert a.unpriced_count == 2 and a.custody_share == pytest.approx((expected - 1200 - 10 - 60) / expected)
    # LP
    (lp,) = m.lps
    assert lp.pair == "WBNB/USDT" and lp.fee_tier_pct == 0.05 and lp.price_unit == "USDT per WBNB"
    assert lp.value_usd == pytest.approx(10.0)          # WBNB amount0 == 0 counts as priced zero
    assert lp.fees_value_usd == pytest.approx(60.0)     # USDT fees1 == 0 counts as priced
    assert lp.in_range is False and "FEES_LOWER_BOUND" in lp.labels
    # perps
    (p,) = m.perps
    assert p.side == "SHORT" and p.notional_usd == pytest.approx(116.5) and p.unrealized_pnl_usd == pytest.approx(-3.5)
    # income / flows / idle / perf / quality
    assert [(r.category, r.asset) for r in m.income.rows] == [("funding_fee", "USDT")]
    assert len(m.flows.rows) == 1 and m.flows.rows[0].kind == "deposit" and m.flows.rows[0].value_usd is None \
        or m.flows.rows[0].value_usd == 50.0
    assert m.idle.rows and m.idle.rows[0].est_annual_usd == pytest.approx(50.0)
    assert m.performance.insufficient_history and m.performance.snapshot_count == 1
    q = m.quality
    assert set(q.counts) == set(__import__("portfolio.metrics.quality", fromlist=["x"]).COUNT_KEYS)
    assert q.counts["coverage_errors"] == 1 and q.counts["snapshots_total"] == 1
    assert q.counts["lp_positions"] == 1 and q.counts["lp_out_of_range"] == 1 and q.counts["unknown_tokens"] == 1
    assert len(q.assumptions) >= 6 and q.normalizer_version == "0.1.0"
    from portfolio.mask import mask_text
    assert {(c.source, c.endpoint, c.scope) for c in q.coverage} == {
        (c.source, c.endpoint, mask_text(c.scope)) for c in tables.read_table(tmp_path / "normalized", "coverage")}
    assert [e.endpoint for e in q.errors] == ["GET /api/v3/myTrades"]
    cats = {w.category for w in m.warnings}
    assert {"COVERAGE_ERROR", "UNKNOWN_TOKEN", "LP_OUT_OF_RANGE", "FUTURES_EXPOSURE", "LOCKED_EARN",
            "PROXY", "PROXY_NOT_ASSESSED", "FLOWS_INCOMPLETE", "USDT_ASSUMPTION"} <= cats
    sev = [w.severity for w in m.warnings]
    assert sev == sorted(sev, key=["critical", "warn", "info"].index)
    assert h.warning_counts["warn"] == sev.count("warn")


def test_model_dust_collapse_and_no_snapshot(tmp_path):
    cfg = make_cfg("[general]\ndust_usd = 1.0\n")
    paths = make_paths(tmp_path)
    b = batch(cfg, with_wallet=False)
    b = dataclasses.replace(b, balances=b.balances + (bal("R1", TS, "binance:spot", "DOGE", 1.0),),
                            prices=b.prices + (quote("R1", "DOGEUSDT", 0.5, ts=TS),))
    run_build(cfg, paths, normalizer=fake_norm(b))
    m = build_dashboard_model(cfg, paths, now_ms=NOW)
    assert m.holdings.dust_hidden_count == 1 and m.holdings.dust_hidden_value_usd == pytest.approx(0.5)
    assert all(x.asset != "DOGE" for x in m.holdings.priced)

    # coverage but no balances at all -> no snapshot, nav None
    paths2 = make_paths(tmp_path / "b")
    only_cov = NormalizedBatch(coverage=(cov("R1", "GET /api/v3/ticker/price", "all", "error"),))
    run_build(cfg, paths2, normalizer=fake_norm(only_cov))
    m2 = build_dashboard_model(cfg, paths2, now_ms=NOW)
    assert m2.header.nav_usd is None and not m2.header.nav_complete and m2.holdings.priced == ()
    assert m2.performance.insufficient_history and m2.allocation.by_asset == ()
    assert m2.header.warning_counts["critical"] == 0
    assert any(w.category == "COVERAGE_ERROR" for w in m2.warnings)


def test_model_partial_snapshot_labeled(tmp_path):
    cfg = make_cfg()
    paths = make_paths(tmp_path)
    b = batch(cfg, with_wallet=False)
    b = dataclasses.replace(b, coverage=tuple(c for c in b.coverage if "fapi" not in c.endpoint))
    run_build(cfg, paths, normalizer=fake_norm(b))
    m = build_dashboard_model(cfg, paths, now_ms=NOW)
    assert not m.header.nav_complete
    assert m.warnings[0].category == "PARTIAL_SNAPSHOT" and m.warnings[0].severity == "critical"
    assert "binance futures" in m.warnings[0].detail
    assert all("PARTIAL_SNAPSHOT" in x.labels for x in m.holdings.priced)
    assert m.header.warning_counts["critical"] == 1


def test_two_runs_twr_available(tmp_path):
    cfg = make_cfg()
    paths = make_paths(tmp_path)
    t0, t1 = ms(2026, 11, 1), ms(2026, 11, 30)
    b0, b1 = batch(cfg, "R1", t0, with_wallet=False), batch(cfg, "R2", t1, with_wallet=False)
    big = dataclasses.replace(b1, balances=tuple(
        dataclasses.replace(x, quantity=x.quantity * 1.1, quantity_dec=repr(x.quantity * 1.1)) for x in b1.balances))
    both = NormalizedBatch(
        ledger=b0.ledger[1:], balances=b0.balances + big.balances, prices=b0.prices + big.prices,
        coverage=b0.coverage + big.coverage, perp_positions=big.perp_positions)
    run_build(cfg, paths, normalizer=fake_norm(both))
    m = build_dashboard_model(cfg, paths, now_ms=NOW)
    assert m.performance.snapshot_count == 2 and not m.performance.insufficient_history
    t = {x.perimeter: x for x in m.performance.twr}["binance"]
    assert t.reason is None and t.twr == pytest.approx(0.1, rel=1e-9)
    assert m.header.as_of_ms == t1 and m.header.run_id == "R2"


def test_allocation_custody_share_none_when_binance_not_in_scope():
    from portfolio.model import _allocation
    rows = [hold("R1", 1, True, "USDT", 10.0, 10.0)]
    assert _allocation(rows, 10.0, 5, binance_in_scope=False).custody_share is None
    assert _allocation(rows, 10.0, 5, binance_in_scope=True).custody_share == pytest.approx(1.0)
    web3 = [hold("R1", 1, True, "USDT", 10.0, 10.0, account="web3:bsc:main", venue="web3")]
    assert _allocation(web3, 10.0, 5, binance_in_scope=True).custody_share == 0.0   # 0% valid when in scope


def test_model_normalizer_version_without_ledger(tmp_path):
    from portfolio.normalize import NORMALIZER_VERSION
    cfg = make_cfg()
    paths = make_paths(tmp_path)
    only_cov = NormalizedBatch(coverage=(cov("R1", "GET /api/v3/ticker/price", "all", "ok"),))
    run_build(cfg, paths, normalizer=fake_norm(only_cov))
    m = build_dashboard_model(cfg, paths, now_ms=NOW)
    assert m.quality.normalizer_version == NORMALIZER_VERSION    # no ledger rows: constant, not None
