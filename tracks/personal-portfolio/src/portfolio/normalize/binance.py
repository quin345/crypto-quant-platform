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
    BalanceRow, DciPositionRow, EarnRate, LedgerLeg, PerpPositionRow, PriceQuote, RawRecord,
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

    elif path.startswith(("/fapi/", "/papi/v1/um/")) and path.endswith("/positionRisk"):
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

    elif path in ("/fapi/v1/income", "/papi/v1/um/income"):
        _items(rec, out, body if isinstance(body, list) else [], lambda r: _income(rec, out, r))

    elif path == "/sapi/v1/simple-earn/flexible/history/rewardsRecord":
        _items(rec, out, body.get("rows", []) if isinstance(body, dict) else [],
               lambda r: _flex_reward(rec, out, r))

    elif path == "/sapi/v1/simple-earn/locked/history/rewardsRecord":
        _items(rec, out, body.get("rows", []) if isinstance(body, dict) else [],
               lambda r: _locked_reward(rec, out, r))

    elif path in ("/fapi/v1/userTrades", "/papi/v1/um/userTrades"):
        _items(rec, out, body if isinstance(body, list) else [], lambda r: _fut_fill(rec, out, r))

    elif path == "/api/v3/myTrades":
        _items(rec, out, body if isinstance(body, list) else [], lambda r: _trade(rec, out, r))

    elif path in _WP_D_DISPATCH:
        _WP_D_DISPATCH[path](rec, out, body)

    elif path in _PASS_PATHS:
        pass
    elif path in _OPTIONAL_PATHS:
        out.issue(rec, "info", "optional Binance product recorded raw with coverage; not normalised")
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
    out.add_leg(rec.run_id, _leg(rec, nkey, 0, ts, "time", acct, base, sgn * q, "trade", "spot",
                                 "principal", "FILLED", **kw))
    out.add_leg(rec.run_id, _leg(rec, nkey, 1, ts, "time", acct, quote, -sgn * qq, "trade",
                                 "spot", "counter", "FILLED", **kw))
    comm = dec(r["commission"]) if r.get("commission") is not None else Decimal(0)
    if comm > 0:
        out.add_leg(rec.run_id, _leg(rec, nkey, 2, ts, "time", acct, str(need(r, "commissionAsset")),
                                     -comm, "fee", "spot_commission", "fee", "FILLED", **kw))


# ====================================================================== SPEC-003 WP-D
# Every field name below is VERIFY (from memory), except the Dual Investment fields, which come
# from the Axioma admin app's reading of /sapi/v1/dci/product/positions on a real account.
_PASS_PATHS = {"/api/v3/time", "/sapi/v1/account/apiRestrictions", "/api/v3/exchangeInfo"}
_OPTIONAL_PATHS = {
    "/sapi/v1/margin/myTrades", "/sapi/v1/margin/borrow-repay", "/sapi/v1/pay/transactions",
    "/sapi/v1/eth-staking/eth/history/stakingHistory",
    "/sapi/v1/eth-staking/eth/history/redemptionHistory",
    "/sapi/v1/eth-staking/eth/history/rewardsHistory",
}
_QUOTES = ("USDT", "USDC", "FDUSD", "BUSD")
_TRANSFER_ACCOUNTS = {          # VERIFY: universal transfer wallet codes -> ledger accounts
    "MAIN": "binance:spot", "FUNDING": "binance:funding", "UMFUTURE": "binance:usdm",
    "CMFUTURE": "binance:coinm", "MARGIN": "binance:margin_cross",
}
_EARN_ACCOUNTS = {"SPOT": "binance:spot", "FUND": "binance:funding", "FUNDING": "binance:funding"}
EARN_FINAL = {"SUCCESS", "PAID", "DONE"}
EARN_PENDING = {"PURCHASING", "REDEEMING", "PROCESSING", "PENDING"}


def _rows_of(body: Any, key: str) -> list:
    """Row list of a dict body (null counts as empty), or [] for any other shape."""
    rows = body.get(key) if isinstance(body, dict) else None
    return rows if isinstance(rows, list) else []


def _skip_row(rec: RawRecord, out: Out, what: str, status: Any) -> None:
    out.issue(rec, "info", f"{what} status {str(status)[:30]!r} produces no ledger leg")


def _fut_fill(rec: RawRecord, out: Out, r: Any) -> None:
    """Futures fill: principal (contract quantity), pnl (realizedPnl), fee (commission)."""
    symbol, tid = str(need(r, "symbol")), need(r, "id")
    q = dec(need(r, "qty"))
    ts = to_int(need(r, "time"), "time")
    buyer = r.get("buyer")
    if not isinstance(buyer, bool):
        side = str(need(r, "side")).upper()
        if side not in ("BUY", "SELL"):
            raise Bad(f"bad side {side[:10]!r}")
        buyer = side == "BUY"
    price = float(dec(need(r, "price")))
    nkey = f"fill:{symbol}:{tid}"
    oid = r.get("orderId")
    kw = dict(symbol=symbol, trade_id=str(tid), order_id=str(oid) if oid is not None else None,
              price_hint=price)
    acct = "binance:usdm"
    # Fill fee and pnl legs are event_type trade on purpose: income COMMISSION and REALIZED_PNL rows
    # (fapi/v1/income) are the authority for the wallet; typing these fee/realized_pnl would double count.
    out.add_leg(rec.run_id, _leg(rec, nkey, 0, ts, "time", acct, f"{symbol}-PERP", q if buyer else -q,
                                 "trade", "usdm_fill", "principal", "FILLED", **kw))
    pnl = dec(r["realizedPnl"]) if r.get("realizedPnl") not in (None, "") else Decimal(0)
    comm_asset = str(r.get("commissionAsset") or "")
    if pnl != 0:
        margin = r.get("marginAsset") or next((qa for qa in _QUOTES if symbol.endswith(qa)), None) \
            or comm_asset
        if not margin:
            raise Bad("cannot determine the margin asset of realizedPnl")
        out.add_leg(rec.run_id, _leg(rec, nkey, 1, ts, "time", acct, str(margin), pnl, "trade",
                                     "usdm_fill", "pnl", "FILLED", **kw))
    comm = dec(r["commission"]) if r.get("commission") not in (None, "") else Decimal(0)
    if comm != 0:
        if not comm_asset:
            raise Bad("missing field commissionAsset")
        # Sign of `commission` is inconsistent in Binance docs (VERIFY): a fee is always an outflow.
        out.add_leg(rec.run_id, _leg(rec, nkey, 2, ts, "time", acct, comm_asset, -abs(comm), "trade",
                                     "usdm_fill", "fee", "FILLED", **kw))


def _convert(rec: RawRecord, out: Out, body: Any) -> None:
    def f(r):
        status = need(r, "orderStatus")
        if str(status).upper() != "SUCCESS":
            return _skip_row(rec, out, "convert", status)
        fa, ta = str(need(r, "fromAsset")), str(need(r, "toAsset"))
        fq, tq = dec(need(r, "fromAmount")), dec(need(r, "toAmount"))
        ts = to_int(need(r, "createTime"), "createTime")
        oid = r.get("orderId") or r.get("quoteId")
        if oid is None:
            raise Bad("missing field orderId")
        nkey = f"convert:{oid}"
        # Implicit spread: `ratio` (to per from) is only a hint; no spread leg (SPEC-001 4.3).
        ratio = float(dec(r["ratio"])) if r.get("ratio") not in (None, "") else None
        kw = dict(order_id=str(oid), price_hint=ratio, symbol=f"{fa}{ta}")
        out.add_leg(rec.run_id, _leg(rec, nkey, 0, ts, "createTime", "binance:spot", fa, -fq, "trade",
                                     "convert", "principal", str(status), **kw))
        out.add_leg(rec.run_id, _leg(rec, nkey, 1, ts, "createTime", "binance:spot", ta, tq, "trade",
                                     "convert", "counter", str(status), **kw))
    _items(rec, out, _rows_of(body, "list"), f)


def _dust(rec: RawRecord, out: Out, body: Any) -> None:
    def f(r):
        tid = need(r, "transId")
        ts = to_int(need(r, "operateTime"), "operateTime")
        details = need(r, "userAssetDribbletDetails")
        if not isinstance(details, list) or not details:
            raise Bad("no dribblet details")
        rows = sorted(details, key=lambda d: (str(d.get("fromAsset")), str(d.get("amount")))) \
            if all(isinstance(d, dict) for d in details) else None
        if rows is None:
            raise Bad("bad dribblet detail")
        nkey = f"dust:{tid}"
        got = sum((dec(need(d, "transferedAmount")) for d in rows), Decimal(0))
        fee = sum((dec(d["serviceChargeAmount"]) if d.get("serviceChargeAmount") not in (None, "")
                   else Decimal(0) for d in rows), Decimal(0))
        kw = dict(trade_id=str(tid))
        acct = "binance:spot"
        # transferedAmount is taken as gross BNB (fee = about 2 % of it, VERIFY): +BNB, -fee in BNB.
        out.add_leg(rec.run_id, _leg(rec, nkey, 0, ts, "operateTime", acct, "BNB", got, "trade", "dust",
                                     "counter", "DONE", **kw))
        if fee > 0:
            out.add_leg(rec.run_id, _leg(rec, nkey, 1, ts, "operateTime", acct, "BNB", -fee, "trade",
                                         "dust", "fee", "DONE", **kw))
        for i, d in enumerate(rows):
            out.add_leg(rec.run_id, _leg(rec, nkey, 2 + i, ts, "operateTime", acct,
                                         str(need(d, "fromAsset")), -dec(need(d, "amount")), "trade",
                                         "dust", "principal", "DONE", **kw))
    _items(rec, out, _rows_of(body, "userAssetDribblets"), f)


def _wallet_acct(code: str) -> str:
    try:
        return _TRANSFER_ACCOUNTS[code]
    except KeyError:
        raise Bad(f"unknown wallet code {code[:20]!r}") from None


def _transfer(rec: RawRecord, out: Out, body: Any) -> None:
    def f(r):
        ttype = str(r.get("type") or rec.params.get("type") or rec.scope or "")
        src, _, dst = ttype.partition("_")
        if not dst:
            raise Bad(f"bad transfer type {ttype[:30]!r}")
        status = need(r, "status")
        if str(status).upper() != "CONFIRMED":
            return _skip_row(rec, out, "transfer", status)
        asset, amount = str(need(r, "asset")), dec(need(r, "amount"))
        ts = to_int(need(r, "timestamp"), "timestamp")
        tid = r.get("tranId")
        nkey = f"transfer:{tid}" if tid is not None else f"transfer:{ttype}:{asset}:{amount}:{ts}"
        sub = f"internal:{ttype}"
        out.add_leg(rec.run_id, _leg(rec, nkey, 0, ts, "timestamp", _wallet_acct(src), asset, -amount,
                                     "transfer", sub, "principal", "CONFIRMED"))
        out.add_leg(rec.run_id, _leg(rec, nkey, 1, ts, "timestamp", _wallet_acct(dst), asset, amount,
                                     "transfer", sub, "counter", "CONFIRMED"))
    _items(rec, out, _rows_of(body, "rows"), f)


def _dividend(rec: RawRecord, out: Out, body: Any) -> None:
    def f(r):
        asset, amount = str(need(r, "asset")), dec(need(r, "amount"))
        ts = to_int(need(r, "divTime"), "divTime")
        key = r.get("tranId") if r.get("tranId") is not None else r.get("id")
        nkey = f"dividend:{key}" if key is not None else f"dividend:{asset}:{amount}:{ts}"
        out.add_leg(rec.run_id, _leg(rec, nkey, 0, ts, "divTime", "binance:spot", asset, amount,
                                     "reward", "dividend", "reward", "reward"))
    _items(rec, out, _rows_of(body, "rows"), f)


def _earn_move(rec: RawRecord, out: Out, body: Any) -> None:
    path = endpoint_path(rec)
    locked = "/locked/" in path
    sub_rec = path.endswith("subscriptionRecord")
    earn_acct = "binance:earn_locked" if locked else "binance:earn_flex"

    def f(r):
        status = str(need(r, "status")).upper()
        if status in EARN_FINAL:
            lab: tuple[str, ...] = ()
        elif status in EARN_PENDING:
            lab = labels("NOT_FINAL")
        else:
            return _skip_row(rec, out, "earn", status)
        asset, amount = str(need(r, "asset")), dec(need(r, "amount"))
        ts = to_int(need(r, "time"), "time")
        kind = ("locked" if locked else "flex") + ("_sub" if sub_rec else "_redeem")
        idk = "purchaseId" if sub_rec else "redeemId"
        key = r.get(idk) if r.get(idk) is not None else r.get("positionId")
        nkey = f"earn_{kind}:{key}" if key is not None else f"earn_{kind}:{asset}:{amount}:{ts}"
        other = _EARN_ACCOUNTS.get(str(r.get("sourceAccount" if sub_rec else "destAccount") or "SPOT")
                                   .upper())
        if other is None:
            raise Bad("unknown earn source/destination account")
        if sub_rec:
            legs = ((other, -amount, "principal"), (earn_acct, amount, "counter"))
            sub = "earn_subscribe"
        else:
            legs = ((earn_acct, -amount, "principal"), (other, amount, "counter"))
            sub = "earn_redeem"
        for i, (acct, q, role) in enumerate(legs):
            out.add_leg(rec.run_id, _leg(rec, nkey, i, ts, "time", acct, asset, q, "transfer", sub,
                                         role, status, lab=lab))
    _items(rec, out, _rows_of(body, "rows"), f)


def _decx(v: Any) -> Decimal:
    """dec() that also accepts a JSON float (the Dual Investment payload type is VERIFY)."""
    return dec(repr(v)) if isinstance(v, float) else dec(v)


def _ms_field(r: dict, key: str) -> int:
    return to_int(need(r, key), key)


def _dci_position(rec: RawRecord, r: dict) -> DciPositionRow:
    """The position itself, whatever its status (the ledger legs below cover only the money movements)."""
    def num(key: str) -> str | None:
        return None if r.get(key) in (None, "") else dec_str(_decx(r[key]))

    def ms(key: str) -> int | None:
        return None if r.get(key) in (None, "") else to_int(r[key], key)

    def text(key: str) -> str | None:
        return None if r.get(key) in (None, "") else str(r[key])

    days, exercised = r.get("duration"), r.get("isExercised")
    return DciPositionRow(
        run_id=rec.run_id, ts_fetched=rec.fetched_ms, position_id=str(need(r, "id")),
        status=str(need(r, "purchaseStatus")), option_type=text("optionType"),
        invest_coin=str(need(r, "investCoin")), target_coin=text("exercisedCoin"),
        strike_price=num("strikePrice"), amount=dec_str(_decx(need(r, "subscriptionAmount"))),
        apr=num("apr"), duration_days=None if days in (None, "") else to_int(days, "duration"),
        ts_subscription=ms("subscriptionTime"), ts_purchase_end=ms("purchaseEndTime"),
        ts_settle=ms("settleDate"), is_exercised=exercised if isinstance(exercised, bool) else None,
        settle_price=num("settlePrice"), settle_asset=text("settleAsset"),
        settle_amount=num("settleAmount"), raw_ref=rec.raw_ref)


def _dci(rec: RawRecord, out: Out, body: Any) -> None:
    """Dual Investment position -> subscription legs, and (SETTLED only) settlement legs.
    Fields as read by the Axioma app: id, investCoin, exercisedCoin, subscriptionAmount, subscriptionTime,
    purchaseStatus, isExercised, settlePrice, settleAsset, settleAmount, settleDate, strikePrice."""
    def f(r):
        status = str(need(r, "purchaseStatus"))
        try:
            out.dci_positions.append(_dci_position(rec, r))
        except Bad as exc:              # a bad display field must not cost us the ledger legs
            out.issue(rec, "warn", f"dual investment position not listed: {exc}")
        if status not in ("PURCHASE_SUCCESS", "SETTLED"):
            return _skip_row(rec, out, "dual investment", status)
        pid = need(r, "id")
        coin, amount = str(need(r, "investCoin")), _decx(need(r, "subscriptionAmount"))
        ts = _ms_field(r, "subscriptionTime")
        kw = dict(order_id=str(pid), counterparty="binance")
        nkey = f"dci_sub:{pid}"
        out.add_leg(rec.run_id, _leg(rec, nkey, 0, ts, "subscriptionTime", "binance:spot", coin, -amount,
                                     "transfer", "dci_subscribe", "principal", status, **kw))
        out.add_leg(rec.run_id, _leg(rec, nkey, 1, ts, "subscriptionTime", "binance:dci", coin, amount,
                                     "transfer", "dci_subscribe", "counter", status, **kw))
        if status != "SETTLED":
            return
        sasset, samount = r.get("settleAsset"), r.get("settleAmount")
        if not sasset or samount in (None, ""):
            raise Bad("settled position without settleAsset/settleAmount")
        sasset, samount = str(sasset), _decx(samount)
        sts = _ms_field(r, "settleDate")
        exercised = r.get("isExercised")
        lab: tuple[str, ...] = ()
        if not isinstance(exercised, bool):
            exercised, lab = sasset != coin, labels("INFERRED")
        skey = f"dci_settle:{pid}"
        if not exercised and sasset == coin:
            # Returned in the invest coin: principal back, the surplus is interest.
            out.add_leg(rec.run_id, _leg(rec, skey, 0, sts, "settleDate", "binance:dci", coin, -amount,
                                         "transfer", "dci_settle", "principal", status, lab=lab, **kw))
            out.add_leg(rec.run_id, _leg(rec, skey, 1, sts, "settleDate", "binance:spot", coin, amount,
                                         "transfer", "dci_settle", "counter", status, lab=lab, **kw))
            if samount != amount:
                out.add_leg(rec.run_id, _leg(rec, f"dci_interest:{pid}", 0, sts, "settleDate",
                                             "binance:spot", coin, samount - amount, "interest",
                                             "dci_interest", "reward", status, lab=lab, **kw))
        else:
            # Exercised: the product pays in the target coin; implicit conversion at settlePrice.
            hint = None
            try:
                hint = float(dec(r["settlePrice"])) if r.get("settlePrice") not in (None, "") else None
            except Bad:
                hint = None
            out.add_leg(rec.run_id, _leg(rec, skey, 0, sts, "settleDate", "binance:dci", coin, -amount,
                                         "transfer", "dci_settle", "principal", status, lab=lab,
                                         price_hint=hint, **kw))
            out.add_leg(rec.run_id, _leg(rec, skey, 1, sts, "settleDate", "binance:spot", sasset,
                                         samount, "transfer", "dci_settle", "counter", status, lab=lab,
                                         price_hint=hint, **kw))
    _items(rec, out, _rows_of(body, "list"), f)


def _fiat(rec: RawRecord, out: Out, body: Any) -> None:
    """/fiat/orders: deposit (transactionType 0) / withdrawal (1). /fiat/payments: buy (0) / sell (1).
    Amount semantics (net vs gross of totalFee) are VERIFY. Fiat sits in binance:spot (no fiat account)."""
    path = endpoint_path(rec)
    orders = path.endswith("/orders")
    ttype = str(rec.params.get("transactionType", ""))
    if ttype not in ("0", "1"):
        raise Bad("missing transactionType in request params")
    deposit_or_buy = ttype == "0"
    acct = "binance:spot"

    def f(r):
        status = str(need(r, "status"))
        if status.lower() not in ("successful", "completed"):
            return _skip_row(rec, out, "fiat", status)
        ono = str(need(r, "orderNo"))
        fiat = str(need(r, "fiatCurrency"))
        fee = dec(r["totalFee"]) if r.get("totalFee") not in (None, "") else Decimal(0)
        ts = to_int(need(r, "createTime"), "createTime")
        if orders:
            nkey = f"fiat_order:{ono}"
            if deposit_or_buy:
                gross = dec(r["indicatedAmount"]) if r.get("indicatedAmount") not in (None, "") \
                    else dec(need(r, "amount")) + fee
                out.add_leg(rec.run_id, _leg(rec, nkey, 0, ts, "createTime", acct, fiat, gross, "deposit",
                                             "fiat_deposit", "principal", status, order_id=ono))
                if fee > 0:
                    out.add_leg(rec.run_id, _leg(rec, nkey, 1, ts, "createTime", acct, fiat, -fee, "trade",
                                                 "fiat_deposit", "fee", status, order_id=ono))
            else:
                out.add_leg(rec.run_id, _leg(rec, nkey, 0, ts, "createTime", acct, fiat,
                                             -dec(need(r, "amount")), "withdrawal", "fiat", "principal",
                                             status, order_id=ono))
                if fee > 0:
                    out.add_leg(rec.run_id, _leg(rec, nkey, 1, ts, "createTime", acct, fiat, -fee, "fee",
                                                 "fiat_fee", "fee", status, order_id=ono))
            return
        crypto = str(need(r, "cryptoCurrency"))
        src, got = dec(need(r, "sourceAmount")), dec(need(r, "obtainAmount"))
        nkey = f"fiat_payment:{ono}"
        sgn = 1 if deposit_or_buy else -1
        sub = "fiat_buy" if deposit_or_buy else "fiat_sell"
        price = float(dec(r["price"])) if r.get("price") not in (None, "") else None
        kw = dict(order_id=ono, price_hint=price, symbol=f"{crypto}{fiat}")
        out.add_leg(rec.run_id, _leg(rec, nkey, 0, ts, "createTime", acct, crypto, sgn * got, "trade", sub,
                                     "principal", status, **kw))
        out.add_leg(rec.run_id, _leg(rec, nkey, 1, ts, "createTime", acct, fiat, -sgn * src, "trade", sub,
                                     "counter", status, **kw))
        if fee > 0:
            out.add_leg(rec.run_id, _leg(rec, nkey, 2, ts, "createTime", acct, fiat, -fee, "trade", sub,
                                         "fee", status, **kw))
    _items(rec, out, _rows_of(body, "data"), f)


_WP_D_DISPATCH = {
    "/sapi/v1/convert/tradeFlow": _convert,
    "/sapi/v1/asset/dribblet": _dust,
    "/sapi/v1/asset/transfer": _transfer,
    "/sapi/v1/asset/assetDividend": _dividend,
    "/sapi/v1/simple-earn/flexible/history/subscriptionRecord": _earn_move,
    "/sapi/v1/simple-earn/flexible/history/redemptionRecord": _earn_move,
    "/sapi/v1/simple-earn/locked/history/subscriptionRecord": _earn_move,
    "/sapi/v1/simple-earn/locked/history/redemptionRecord": _earn_move,
    "/sapi/v1/dci/product/positions": _dci,
    "/sapi/v1/fiat/orders": _fiat,
    "/sapi/v1/fiat/payments": _fiat,
}
