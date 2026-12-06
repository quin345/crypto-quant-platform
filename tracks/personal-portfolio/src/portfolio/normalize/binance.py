"""Binance raw records -> normalized rows (SPEC-002 section 5.12.3). Pure."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

from portfolio.normalize.common import (
    NORMALIZER_VERSION, Bad, Out, dec, dec_str, endpoint_path, event_group_id, labels,
    ledger_id, load_body, need, qty, to_int,
)
from portfolio.types import (
    BalanceRow, EarnRate, LedgerLeg, PerpPositionRow, PriceQuote, RawRecord,
)

FLEX_POSITION = "/sapi/v1/simple-earn/flexible/position"
DEPOSIT_FINAL, DEPOSIT_PENDING = {1, 6}, {0, 8}
WITHDRAW_FINAL, WITHDRAW_PENDING, WITHDRAW_NONE = {6}, {0, 2, 4}, {1, 3, 5}

INCOME_MAP: dict[str, tuple[str, str, str]] = {
    "FUNDING_FEE": ("funding", "funding_fee", "funding"),
    "COMMISSION": ("fee", "futures_commission", "fee"),
    "REALIZED_PNL": ("realized_pnl", "realized_pnl", "pnl"),
    "TRANSFER": ("transfer", "futures_transfer", "principal"),
}
INCOME_REWARDS = {"COMMISSION_REBATE", "API_REBATE", "REFERRAL_KICKBACK"}


def flex_assets_ok(recs: list[RawRecord]) -> set[str] | None:
    """Assets in this run's flexible Earn positions, or None unless every such record is ok."""
    flex = [r for r in recs if r.source == "binance_signed" and endpoint_path(r) == FLEX_POSITION]
    if not flex or any(r.status != "ok" for r in flex):
        return None
    assets: set[str] = set()
    for r in flex:
        try:
            for row in load_body(r).get("rows", []):
                if isinstance(row, dict) and isinstance(row.get("asset"), str):
                    assets.add(row["asset"])
        except (Bad, AttributeError):
            return None
    return assets


def _parse_utc(s: Any) -> int:
    try:
        dt = datetime.strptime(str(s), "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
    except ValueError:
        raise Bad(f"bad timestamp {str(s)[:30]!r}") from None
    return int(dt.timestamp() * 1000)


def _bal(rec: RawRecord, account: str, asset: str, q: Decimal, lab: tuple[str, ...] = (),
         kind: str = "token") -> BalanceRow:
    f, s = qty(q)
    return BalanceRow(
        run_id=rec.run_id, ts_fetched=rec.fetched_ms, venue="binance", account=account,
        network=None, wallet_label=None, address=None, asset=asset, asset_id=f"binance:{asset}",
        asset_kind=kind, price_symbol=asset, quantity=f, quantity_dec=s, position_ref=None,
        labels=lab, source_endpoint=rec.endpoint, raw_ref=rec.raw_ref)


def _leg(rec: RawRecord, nkey: str, idx: int, ts: int, ts_field: str, account: str, asset: str,
         q: Decimal, etype: str, subtype: str, role: str, status: str, *, tx_hash: str | None = None,
         order_id: str | None = None, trade_id: str | None = None, symbol: str | None = None,
         counterparty: str | None = None, price_hint: float | None = None,
         lab: tuple[str, ...] = ()) -> LedgerLeg:
    f, s = qty(q)
    return LedgerLeg(
        ledger_id=ledger_id(rec.endpoint, nkey, idx), event_group_id=event_group_id(rec.endpoint, nkey),
        ts_event=ts, ts_source_field=ts_field, ts_ingested=rec.fetched_ms, venue="binance",
        network=None, account=account, asset=asset, quantity=f, quantity_dec=s, event_type=etype,
        event_subtype=subtype, leg_role=role, status=status, tx_hash=tx_hash, order_id=order_id,
        trade_id=trade_id, symbol=symbol, counterparty=counterparty, price_hint=price_hint,
        source=rec.source, source_endpoint=rec.endpoint, raw_ref=rec.raw_ref,
        raw_sha256=rec.body_sha256, normalizer_version=NORMALIZER_VERSION, labels=lab)


def _items(rec: RawRecord, out: Out, items: Any, fn) -> None:
    """Apply fn to every item; a malformed item yields a warn issue and is skipped."""
    for it in items:
        try:
            fn(it)
        except Bad as exc:
            out.issue(rec, "warn", str(exc))


def normalize_binance(rec: RawRecord, body: Any, out: Out, flex_assets: set[str] | None) -> None:
    """body: parsed JSON of an ok record. Appends rows to `out`."""
    path = endpoint_path(rec)
    run = rec.run_id

    if path == "/api/v3/ticker/price":
        def f(r):
            sym = need(r, "symbol")
            price = dec(need(r, "price"))
            out.prices.append(PriceQuote(run, str(sym), rec.fetched_ms, float(price),
                                         "binance_ticker", rec.raw_ref))
        _items(rec, out, body if isinstance(body, list) else [], f)

    elif path == "/api/v3/klines":
        def f(r):
            if not isinstance(r, list) or len(r) < 5:
                raise Bad("bad kline row")
            out.prices.append(PriceQuote(run, rec.scope, to_int(r[0], "openTime"),
                                         float(dec(r[4])), "binance_kline_1d", rec.raw_ref))
        _items(rec, out, body if isinstance(body, list) else [], f)

    elif path == "/api/v3/account":
        def f(r):
            asset = str(need(r, "asset"))
            q = dec(need(r, "free")) + dec(need(r, "locked"))
            if q == 0:
                return
            lab: tuple[str, ...] = ()
            if flex_assets is not None:
                # Never strip by prefix alone: LDO is a real token. Only LD<X> with X in Earn.
                if asset.startswith("LD") and asset[2:] in flex_assets:
                    return
            elif asset.startswith("LD") and len(asset) > 2:
                lab = labels("LD_SHADOW_KEPT")
            out.balances.append(_bal(rec, "binance:spot", asset, q, lab))
        _items(rec, out, need(body, "balances") if isinstance(body, dict) else [], f)

    elif path == "/sapi/v1/asset/get-funding-asset":
        def f(r):
            q = sum((dec(need(r, k)) for k in ("free", "locked", "freeze", "withdrawing")), Decimal(0))
            if q != 0:
                out.balances.append(_bal(rec, "binance:funding", str(need(r, "asset")), q))
        _items(rec, out, body if isinstance(body, list) else [], f)

    elif path in (FLEX_POSITION, "/sapi/v1/simple-earn/locked/position"):
        flex = path == FLEX_POSITION

        def f(r):
            q = dec(need(r, "totalAmount" if flex else "amount"))
            if q != 0:
                out.balances.append(_bal(rec, "binance:earn_flex" if flex else "binance:earn_locked",
                                         str(need(r, "asset")), q))
        _items(rec, out, body.get("rows", []) if isinstance(body, dict) else [], f)

    elif path == "/sapi/v1/simple-earn/flexible/list":
        def f(r):
            apr = float(dec(need(r, "latestAnnualPercentageRate")))
            cp = need(r, "canPurchase")
            can = cp if isinstance(cp, bool) else str(cp).lower() == "true"
            tiers = r.get("tierAnnualPercentageRate")
            out.earn_rates.append(EarnRate(
                run, rec.fetched_ms, str(need(r, "asset")), str(need(r, "productId")), apr, can,
                json.dumps(tiers, sort_keys=True) if tiers is not None else None, rec.raw_ref))
        _items(rec, out, body.get("rows", []) if isinstance(body, dict) else [], f)

    elif path.startswith("/fapi/") and path.endswith("/account"):
        def f(r):
            asset = str(need(r, "asset"))
            wb = dec(need(r, "walletBalance"))
            if wb != 0:
                out.balances.append(_bal(rec, "binance:usdm", asset, wb))
            up = dec(r["unrealizedProfit"]) if r.get("unrealizedProfit") is not None else Decimal(0)
            if up != 0:
                out.balances.append(_bal(rec, "binance:usdm", asset, up, kind="unrealized_pnl"))
        _items(rec, out, body.get("assets", []) if isinstance(body, dict) else [], f)

    elif path.startswith("/fapi/") and path.endswith("/positionRisk"):
        def opt(r, k, zero_none=False):
            v = r.get(k)
            if v is None or v == "":
                return None
            x = float(dec(v))
            return None if (zero_none and x == 0) else x

        def f(r):
            amt = dec(need(r, "positionAmt"))
            if amt == 0:
                return
            out.perp_positions.append(PerpPositionRow(
                run, rec.fetched_ms, str(need(r, "symbol")), str(r.get("positionSide") or "BOTH"),
                float(amt), opt(r, "entryPrice"), opt(r, "markPrice"), opt(r, "unRealizedProfit"),
                opt(r, "notional"), opt(r, "leverage"),
                # SPEC-002 ambiguity: Binance reports liquidationPrice "0" when not applicable; mapped to None.
                opt(r, "liquidationPrice", zero_none=True),
                str(r["marginAsset"]) if r.get("marginAsset") else None, rec.raw_ref))
        _items(rec, out, body if isinstance(body, list) else [], f)

    elif path == "/sapi/v1/capital/deposit/hisrec":
        _items(rec, out, body if isinstance(body, list) else [], lambda r: _deposit(rec, out, r))

    elif path == "/sapi/v1/capital/withdraw/history":
        _items(rec, out, body if isinstance(body, list) else [], lambda r: _withdrawal(rec, out, r))

    elif path == "/fapi/v1/income":
        _items(rec, out, body if isinstance(body, list) else [], lambda r: _income(rec, out, r))

    elif path == "/sapi/v1/simple-earn/flexible/history/rewardsRecord":
        _items(rec, out, body.get("rows", []) if isinstance(body, dict) else [],
               lambda r: _flex_reward(rec, out, r))

    elif path == "/sapi/v1/simple-earn/locked/history/rewardsRecord":
        _items(rec, out, body.get("rows", []) if isinstance(body, dict) else [],
               lambda r: _locked_reward(rec, out, r))

    elif path == "/api/v3/myTrades":
        _items(rec, out, body if isinstance(body, list) else [], lambda r: _trade(rec, out, r))

    elif path == "/api/v3/time":
        pass
    else:
        out.issue(rec, "warn", f"unknown binance endpoint {path}")


def _wallet_account(r: dict) -> str:
    wt = r.get("walletType")
    if wt is None or str(wt) == "0":
        return "binance:spot"
    if str(wt) == "1":
        return "binance:funding"
    raise Bad(f"unknown walletType {str(wt)[:10]!r}")


def _deposit(rec: RawRecord, out: Out, r: Any) -> None:
    status = to_int(need(r, "status"), "status")
    asset, amount_s = str(need(r, "coin")), need(r, "amount")
    amount = dec(amount_s)
    ts = to_int(need(r, "insertTime"), "insertTime")
    if status in DEPOSIT_FINAL:
        lab: tuple[str, ...] = ()
    elif status in DEPOSIT_PENDING:
        lab = labels("NOT_FINAL")
    else:
        out.issue(rec, "info", f"deposit status {status} produces no ledger leg")
        return
    did, txid = r.get("id"), r.get("txId")
    nkey = f"deposit:{did}" if did else f"deposit:{txid}{asset}{amount_s}{ts}"
    out.add_leg(rec.run_id, _leg(rec, nkey, 0, ts, "insertTime", _wallet_account(r), asset, amount,
                                 "deposit", "onchain", "principal", str(status),
                                 tx_hash=str(txid) if txid else None, lab=lab))


def _withdrawal(rec: RawRecord, out: Out, r: Any) -> None:
    status = to_int(need(r, "status"), "status")
    asset = str(need(r, "coin"))
    # VERIFY: whether `amount` excludes transactionFee. Taken as excluding (principal = amount).
    amount = dec(need(r, "amount"))
    fee = dec(r["transactionFee"]) if r.get("transactionFee") is not None else Decimal(0)
    if status in WITHDRAW_FINAL:
        lab: tuple[str, ...] = ()
    elif status in WITHDRAW_PENDING:
        lab = labels("NOT_FINAL")
    elif status in WITHDRAW_NONE:
        return
    else:
        out.issue(rec, "info", f"withdrawal status {status} produces no ledger leg")
        return
    if r.get("completeTime"):
        ts, tsf = _parse_utc(r["completeTime"]), "completeTime"
    else:
        ts, tsf = _parse_utc(need(r, "applyTime")), "applyTime"
    nkey = f"withdraw:{need(r, 'id')}"
    txid, addr = r.get("txId"), r.get("address")
    common = dict(tx_hash=str(txid) if txid else None, counterparty=str(addr) if addr else None,
                  lab=lab)
    acct = _wallet_account(r)
    out.add_leg(rec.run_id, _leg(rec, nkey, 0, ts, tsf, acct, asset, -amount, "withdrawal",
                                 "onchain", "principal", str(status), **common))
    if fee > 0:
        out.add_leg(rec.run_id, _leg(rec, nkey, 1, ts, tsf, acct, asset, -fee, "fee", "withdraw_fee",
                                     "fee", str(status), **common))


def _income(rec: RawRecord, out: Out, r: Any) -> None:
    itype = str(need(r, "incomeType"))
    asset, ts = str(need(r, "asset")), to_int(need(r, "time"), "time")
    q = dec(need(r, "income"))
    symbol = r.get("symbol") or ""
    nkey = f"income:{r.get('tranId')}:{itype}:{asset}:{ts}:{symbol}"
    lab: tuple[str, ...] = ()
    if itype in INCOME_MAP:
        etype, sub, role = INCOME_MAP[itype]
    elif itype in INCOME_REWARDS:
        etype, sub, role = "reward", itype.lower(), "reward"
    else:
        etype, sub, role, lab = "unknown", itype.lower(), "principal", labels("UNDECODED")
    tid = r.get("tradeId")
    out.add_leg(rec.run_id, _leg(rec, nkey, 0, ts, "time", "binance:usdm", asset, q, etype, sub, role,
                                 "income", symbol=str(symbol) or None,
                                 trade_id=str(tid) if tid not in (None, "") else None, lab=lab))


def _flex_reward(rec: RawRecord, out: Out, r: Any) -> None:
    asset, ts = str(need(r, "asset")), to_int(need(r, "time"), "time")
    rewards = need(r, "rewards")
    typ = str(r.get("type") or rec.params.get("type") or "")
    nkey = f"earn_flex:{typ}:{asset}:{ts}:{r.get('projectId')}:{rewards}"
    out.add_leg(rec.run_id, _leg(rec, nkey, 0, ts, "time", "binance:earn_flex", asset, dec(rewards),
                                 "interest", f"earn_flex_{typ.lower()}", "reward", "reward"))


def _locked_reward(rec: RawRecord, out: Out, r: Any) -> None:
    asset, ts = str(need(r, "asset")), to_int(need(r, "time"), "time")
    amount = need(r, "amount")
    nkey = f"earn_locked:{r.get('positionId')}:{ts}:{asset}:{amount}"
    out.add_leg(rec.run_id, _leg(rec, nkey, 0, ts, "time", "binance:earn_locked", asset, dec(amount),
                                 "interest", "earn_locked", "reward", "reward"))


def _trade(rec: RawRecord, out: Out, r: Any) -> None:
    if "/" not in rec.scope:
        raise Bad("trade scope is not BASE/QUOTE")
    base, quote = rec.scope.split("/", 1)
    tid = need(r, "id")
    symbol = str(need(r, "symbol"))
    q, qq = dec(need(r, "qty")), dec(need(r, "quoteQty"))
    ts = to_int(need(r, "time"), "time")
    buyer = need(r, "isBuyer")
    buyer = buyer if isinstance(buyer, bool) else str(buyer).lower() == "true"
    price = float(dec(need(r, "price")))
    nkey = f"trade:{symbol}:{tid}"
    oid = r.get("orderId")
    kw = dict(symbol=symbol, trade_id=str(tid), order_id=str(oid) if oid is not None else None,
              price_hint=price)
    sgn = 1 if buyer else -1
    acct = "binance:spot"
    out.add_leg(rec.run_id, _leg(rec, nkey, 0, ts, "time", acct, base, sgn * q, "trade", "spot_trade",
                                 "principal", "FILLED", **kw))
    out.add_leg(rec.run_id, _leg(rec, nkey, 1, ts, "time", acct, quote, -sgn * qq, "trade",
                                 "spot_trade", "counter", "FILLED", **kw))
    comm = dec(r["commission"]) if r.get("commission") is not None else Decimal(0)
    if comm > 0:
        out.add_leg(rec.run_id, _leg(rec, nkey, 2, ts, "time", acct, str(need(r, "commissionAsset")),
                                     -comm, "fee", "spot_commission", "fee", "FILLED", **kw))
