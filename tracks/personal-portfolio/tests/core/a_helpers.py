"""Builders for WP-A tests (synthetic data only)."""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from portfolio.config import parse_config
from portfolio.types import (
    BalanceRow, CoverageRow, HoldingSnapshotRow, LedgerLeg, Paths, PriceQuote,
)

DAY = 86_400_000
ADDR = "0x" + "ab" * 20
TOKEN = "0x" + "cd" * 20
TXH = "0x" + "ef" * 32


def ms(y, mo, d, h=0, mi=0) -> int:
    return int(datetime(y, mo, d, h, mi, tzinfo=timezone.utc).timestamp() * 1000)


def make_cfg(extra: str = ""):
    """Config from defaults plus TOML appended after `schema_version = 1`."""
    return parse_config("schema_version = 1\n" + extra)


def make_paths(root: Path) -> Paths:
    for d in ("raw", "normalized", "snapshots", "reports", "logs"):
        (root / d).mkdir(parents=True, exist_ok=True)
    return Paths(root=root, config_file=root / "config.toml", env_file=root / ".env",
                 raw=root / "raw", normalized=root / "normalized", snapshots=root / "snapshots",
                 reports=root / "reports", logs=root / "logs")


def bal(run="R1", ts=1000, account="binance:spot", asset="USDT", qty=1.0, *, venue="binance",
        kind="token", price_symbol="__same__", network=None, wallet=None, address=None,
        asset_id=None, ref=None, labels=()) -> BalanceRow:
    return BalanceRow(
        run_id=run, ts_fetched=ts, venue=venue, account=account, network=network,
        wallet_label=wallet, address=address, asset=asset,
        asset_id=asset_id or f"binance:{asset}", asset_kind=kind,
        price_symbol=asset if price_symbol == "__same__" else price_symbol, quantity=qty,
        quantity_dec=format(qty, "f").rstrip("0").rstrip(".") or "0", position_ref=ref,
        labels=tuple(labels), source_endpoint="test", raw_ref="raw/x")


def quote(run="R1", symbol="BTCUSDT", price=60000.0, *, source="binance_ticker", ts=1000) -> PriceQuote:
    return PriceQuote(run, symbol, ts, price, source, "raw/x")


def cov(run="R1", endpoint="GET /api/v3/ticker/price", scope="all", status="ok", *, source=None,
        kind="price", ws=None, we=None, ts=1000, rows=1, error=None) -> CoverageRow:
    if source is None:
        source = "rpc" if endpoint.startswith("rpc:") else (
            "binance_public" if "/api/v3/ticker" in endpoint or "klines" in endpoint
            else "binance_signed")
    return CoverageRow(run, source, endpoint, scope, kind, ws, we, status, rows, 200, error, ts, "raw/x")


def full_binance_cov(run="R1", ts=1000, *, futures=True, earn=True, status="ok"):
    out = [cov(run, "GET /api/v3/ticker/price", ts=ts),
           cov(run, "GET /api/v3/account", "spot", kind="balance", ts=ts),
           cov(run, "POST /sapi/v1/asset/get-funding-asset", "funding", kind="balance", ts=ts)]
    if earn:
        out += [cov(run, "GET /sapi/v1/simple-earn/flexible/position", "earn_flex", kind="balance", ts=ts),
                cov(run, "GET /sapi/v1/simple-earn/locked/position", "earn_locked", kind="balance", ts=ts)]
    if futures:
        out.append(cov(run, "GET /fapi/v3/account", "usdm", kind="balance", ts=ts, status=status))
    return out


def leg(event_type, subtype, asset, qty, ts, *, role="principal", venue="binance", account="binance:spot",
        group=None, status="ok", labels=(), tx=None, network=None, ingested=1) -> LedgerLeg:
    lid = f"{event_type}-{subtype}-{asset}-{ts}-{qty}-{role}"
    return LedgerLeg(
        ledger_id=lid, event_group_id=group or lid, ts_event=ts, ts_source_field="time",
        ts_ingested=ingested, venue=venue, network=network, account=account, asset=asset,
        quantity=qty, quantity_dec=repr(qty), event_type=event_type, event_subtype=subtype,
        leg_role=role, status=status, tx_hash=tx, order_id=None, trade_id=None, symbol=None,
        counterparty=None, price_hint=None, source="binance_signed", source_endpoint="test",
        raw_ref="raw/x", raw_sha256="", normalizer_version="0.1.0", labels=tuple(labels))


def hold(run, ts, complete, asset, qty, value, *, account="binance:spot", venue="binance",
         kind="token", cls="stablecoin", ref=None, labels=(), network=None, wallet=None,
         address=None, price_symbol="__same__", asset_id=None) -> HoldingSnapshotRow:
    return HoldingSnapshotRow(
        run_id=run, ts_snapshot=ts, snapshot_complete=complete, venue=venue, account=account,
        network=network, wallet_label=wallet, address=address, asset=asset,
        asset_id=asset_id or f"binance:{asset}", asset_kind=kind,
        asset_class="unpriced" if value is None else cls,
        price_symbol=asset if price_symbol == "__same__" else price_symbol, quantity=qty,
        quantity_dec=repr(qty), price_usd=None if value is None else value / qty if qty else 1.0,
        value_usd=value, price_source="none" if value is None else "binance_ticker",
        position_ref=ref, labels=tuple(labels))
