"""Portfolio Margin accounts: USD-M futures through the papi host (verified live 2026-12-14). Offline fixtures only."""
import json

from portfolio.collect import run_collect
from portfolio.normalize import normalize_records
from portfolio.snapshot import completeness
from portfolio.types import BinanceHistoryConfig

READ_ONLY = {"ipRestrict": True, "enableReading": True, "enableWithdrawals": False, "enableInternalTransfer": False,
             "enableMargin": False, "enableFutures": False, "permitsUniversalTransfer": False,
             "enableVanillaOptions": False, "enableSpotAndMarginTrading": False}
RESTR = ("GET", "/sapi/v1/account/apiRestrictions")


def fixtures(kit):
    pos = [{"symbol": "OPENAIUSDT", "positionAmt": "0.01", "entryPrice": "1300", "markPrice": "1371.6",
            "unRealizedProfit": "0.7", "positionSide": "BOTH", "leverage": "2", "liquidationPrice": "0"}]
    income = [{"symbol": "OPENAIUSDT", "incomeType": "REALIZED_PNL", "income": "1.5", "asset": "USDT",
               "time": kit.NOW - 5000, "info": "", "tranId": 11, "tradeId": "5"},
              {"symbol": "OPENAIUSDT", "incomeType": "COMMISSION", "income": "-0.01", "asset": "USDT",
               "time": kit.NOW - 5000, "info": "", "tranId": 12, "tradeId": "5"}]
    trades = [{"symbol": "OPENAIUSDT", "id": 5, "orderId": 50, "side": "BUY", "buyer": True, "price": "1371.65",
               "qty": "0.01", "realizedPnl": "1.5", "quoteQty": "13.7", "commission": "0.01",
               "commissionAsset": "USDT", "time": kit.NOW - 5000, "maker": False, "positionSide": "BOTH"}]
    return {RESTR: lambda q, n: (200, {}, READ_ONLY),
            ("GET", "/papi/v1/um/positionRisk"): lambda q, n: (200, {}, pos),
            ("GET", "/papi/v1/um/income"): lambda q, n: (200, {}, income if n == 1 else []),
            ("GET", "/papi/v1/um/userTrades"): lambda q, n: (200, {}, trades if n == 1 else [])}


def run(kit, transport, **bkw):
    cfg = kit.make_cfg(networks={}, wallets=(), binance=kit.make_binance_cfg(
        history=BinanceHistoryConfig(history_start="2025-12-01"), **bkw))
    sink = kit.MemorySink()
    run_collect(cfg, sink, "R1", kit.creds, onchain=False, now_ms=kit.NOW, transport=transport,
                sleep=lambda s: None)
    return cfg, sink


def paths(t):
    return [c[1] for c in t.binance_calls]


def test_portfolio_margin_futures_use_papi_and_never_fapi(kit):
    t = kit.FakeTransport(binance_overrides=fixtures(kit))
    cfg, sink = run(kit, t, portfolio_margin=True)
    called = paths(t)
    assert not any(p.startswith("/fapi/") for p in called)
    assert "/papi/v1/um/positionRisk" in called and "/papi/v1/um/income" in called
    assert "/papi/v1/um/userTrades" in called
    trades_req = [r for r in sink.by(endpoint="GET /papi/v1/um/userTrades")]
    assert trades_req and {r.scope for r in trades_req} == {"OPENAIUSDT"}      # symbol learnt from the position/income
    assert all(r.status == "ok" for r in trades_req if r.status != "skipped")


def test_portfolio_margin_rows_normalize_like_classic_futures(kit):
    t = kit.FakeTransport(binance_overrides=fixtures(kit))
    cfg, sink = run(kit, t, portfolio_margin=True)
    b = normalize_records(sink.records, cfg)
    fills = [l for l in b.ledger if l.event_subtype == "usdm_fill"]
    assert {l.leg_role for l in fills} == {"principal", "pnl", "fee"}
    assert {l.symbol for l in fills if l.symbol} <= {"OPENAIUSDT"}
    income = {(l.event_type, l.event_subtype) for l in b.ledger if l.event_subtype != "usdm_fill"}
    assert {("realized_pnl", "realized_pnl"), ("fee", "futures_commission")} <= income
    assert any(p.symbol == "OPENAIUSDT" for p in b.perp_positions)
    assert not b.issues or all(i.severity == "info" for i in b.issues)


def test_classic_mode_is_unchanged_and_never_touches_papi(kit):
    t = kit.FakeTransport(binance_overrides={RESTR: lambda q, n: (200, {}, READ_ONLY)})
    run(kit, t, portfolio_margin=False)
    assert not any(p.startswith("/papi/") for p in paths(t))
    assert any(p.startswith("/fapi/") for p in paths(t))


def test_snapshot_completeness_needs_papi_positions_in_portfolio_margin_mode(kit):
    t = kit.FakeTransport(binance_overrides=fixtures(kit))
    cfg, sink = run(kit, t, portfolio_margin=True)
    cov = normalize_records(sink.records, cfg).coverage
    complete, missing = completeness(cfg, cov)
    assert "binance futures" not in missing
    broken = [c for c in cov if c.endpoint != "GET /papi/v1/um/positionRisk"]
    assert "binance futures" in completeness(cfg, broken)[1]
