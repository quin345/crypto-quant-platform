"""WP-D normalizers (SPEC-003 section 4; criteria A1, A7, A8, A9). Pure, synthetic, no network."""
import json
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

import pytest
from a_helpers import make_cfg

from portfolio.normalize import normalize_records
from portfolio.types import RawRecord

DCI_FX = Path(__file__).resolve().parents[1] / "collectors/fixtures/dci/positions_masked.json"
T = 1_764_547_200_000


def raw(endpoint, body, *, scope="", params=None, seq=1, run="R1"):
    return RawRecord(run_id=run, seq=seq, source="binance_signed", endpoint=f"GET {endpoint}",
                     scope=scope, kind="history", params=params or {}, window_start_ms=None,
                     window_end_ms=None, fetched_ms=T, status="ok", http_status=200,
                     body_text=json.dumps(body), error=None, raw_ref=f"raw/{run}/binance_signed/{seq:06d}.json",
                     body_sha256="0" * 64)


def norm(*recs):
    b = normalize_records(recs, make_cfg())
    assert not [i for i in b.issues if i.severity == "warn"], b.issues
    return b


def net(legs):
    out = defaultdict(Decimal)
    for l in legs:
        out[l.asset] += Decimal(l.quantity_dec)
    return {a: q for a, q in out.items() if q != 0}


def by_role(legs):
    return {(l.leg_role, l.asset): l for l in legs}


def test_spot_trade_legs_signed_by_side_and_balanced():
    rows = [
        {"id": 1, "orderId": 10, "symbol": "BTCUSDT", "price": "60000", "qty": "0.01", "quoteQty": "600",
         "commission": "0.0005", "commissionAsset": "BNB", "time": T, "isBuyer": True},
        {"id": 2, "orderId": 11, "symbol": "BTCUSDT", "price": "61000", "qty": "0.01", "quoteQty": "610",
         "commission": "0.61", "commissionAsset": "USDT", "time": T + 1, "isBuyer": False},
    ]
    b = norm(raw("/api/v3/myTrades", rows, scope="BTC/USDT"))
    buy = [l for l in b.ledger if l.trade_id == "1"]
    sell = [l for l in b.ledger if l.trade_id == "2"]
    r = by_role(buy)
    assert r[("principal", "BTC")].quantity_dec == "0.01" and r[("counter", "USDT")].quantity_dec == "-600"
    assert r[("fee", "BNB")].quantity_dec == "-0.0005"
    assert {(l.event_type, l.event_subtype) for l in buy if l.leg_role != "fee"} == {("trade", "spot")}
    r = by_role(sell)
    assert r[("principal", "BTC")].quantity_dec == "-0.01" and r[("counter", "USDT")].quantity_dec == "610"
    assert len({l.event_group_id for l in sell}) == 1 and all(l.price_hint == 61000.0 for l in sell)
    assert net([l for l in sell if l.leg_role != "fee"]) == {"BTC": Decimal("-0.01"), "USDT": Decimal("610")}


def test_futures_fill_has_principal_pnl_and_fee_legs():
    rows = [{"id": 7, "orderId": 70, "symbol": "BTCUSDT", "side": "SELL", "buyer": False, "price": "61000",
             "qty": "0.1", "realizedPnl": "12.5", "commission": "-0.61", "commissionAsset": "USDT",
             "time": T},
            {"id": 8, "orderId": 71, "symbol": "BTCUSDT", "side": "BUY", "buyer": True, "price": "60000",
             "qty": "0.1", "realizedPnl": "0", "commission": "0.6", "commissionAsset": "USDT", "time": T + 5}]
    b = norm(raw("/fapi/v1/userTrades", rows, scope="BTCUSDT", params={"symbol": "BTCUSDT"}))
    f7 = by_role([l for l in b.ledger if l.trade_id == "7"])
    assert f7[("principal", "BTCUSDT-PERP")].quantity_dec == "-0.1"
    assert f7[("pnl", "USDT")].quantity_dec == "12.5"
    assert f7[("fee", "USDT")].quantity_dec == "-0.61"            # sign of `commission` does not matter
    assert {(l.event_type, l.event_subtype, l.account) for l in b.ledger} == \
        {("trade", "usdm_fill", "binance:usdm")}
    f8 = [l for l in b.ledger if l.trade_id == "8"]
    assert {l.leg_role for l in f8} == {"principal", "fee"}       # zero pnl: no pnl leg
    assert [l for l in f8 if l.leg_role == "principal"][0].quantity_dec == "0.1"


def test_convert_legs():
    body = {"list": [{"quoteId": "q1", "orderId": 5, "orderStatus": "SUCCESS", "fromAsset": "USDT",
                      "fromAmount": "100", "toAsset": "ETH", "toAmount": "0.033", "ratio": "0.00033",
                      "createTime": T},
                     {"quoteId": "q2", "orderId": 6, "orderStatus": "FAILED", "fromAsset": "USDT",
                      "fromAmount": "5", "toAsset": "ETH", "toAmount": "0.001", "ratio": "0.0002",
                      "createTime": T}], "moreData": False}
    b = norm(raw("/sapi/v1/convert/tradeFlow", body))
    assert len(b.ledger) == 2
    r = by_role(b.ledger)
    assert r[("principal", "USDT")].quantity_dec == "-100" and r[("counter", "ETH")].quantity_dec == "0.033"
    assert {(l.event_type, l.event_subtype) for l in b.ledger} == {("trade", "convert")}
    assert r[("principal", "USDT")].price_hint == 0.00033
    assert len({l.event_group_id for l in b.ledger}) == 1


def test_dust_assets_out_bnb_in_fee_leg():
    body = {"total": 1, "userAssetDribblets": [{
        "operateTime": T, "totalTransferedAmount": "0.002", "totalServiceChargeAmount": "0.00004",
        "transId": 45178372831,
        "userAssetDribbletDetails": [
            {"transId": 45178372831, "serviceChargeAmount": "0.00001", "amount": "1.5", "operateTime": T,
             "transferedAmount": "0.0005", "fromAsset": "XYZ"},
            {"transId": 45178372831, "serviceChargeAmount": "0.00003", "amount": "9", "operateTime": T,
             "transferedAmount": "0.0015", "fromAsset": "ABC"}]}]}
    b = norm(raw("/sapi/v1/asset/dribblet", body))
    assert {(l.event_type, l.event_subtype) for l in b.ledger} == {("trade", "dust")}
    r = by_role(b.ledger)
    assert r[("counter", "BNB")].quantity_dec == "0.002" and r[("fee", "BNB")].quantity_dec == "-0.00004"
    assert r[("principal", "XYZ")].quantity_dec == "-1.5" and r[("principal", "ABC")].quantity_dec == "-9"
    assert len({l.event_group_id for l in b.ledger}) == 1 and len(b.ledger) == 4
    assert net(b.ledger)["BNB"] == Decimal("0.00196")


def test_universal_transfer_two_legs_one_group():
    body = {"total": 2, "rows": [
        {"asset": "USDT", "amount": "100", "type": "MAIN_UMFUTURE", "status": "CONFIRMED", "tranId": 11,
         "timestamp": T},
        {"asset": "USDT", "amount": "7", "type": "MAIN_UMFUTURE", "status": "FAILURE", "tranId": 12,
         "timestamp": T}]}
    b = norm(raw("/sapi/v1/asset/transfer", body, scope="MAIN_UMFUTURE", params={"type": "MAIN_UMFUTURE"}))
    assert len(b.ledger) == 2 and len({l.event_group_id for l in b.ledger}) == 1
    out, inn = sorted(b.ledger, key=lambda l: l.quantity)
    assert (out.account, out.quantity_dec) == ("binance:spot", "-100")
    assert (inn.account, inn.quantity_dec) == ("binance:usdm", "100")
    assert {(l.event_type, l.event_subtype) for l in b.ledger} == {("transfer", "internal:MAIN_UMFUTURE")}
    assert net(b.ledger) == {}


def test_asset_dividend_reward_leg():
    body = {"rows": [{"id": 1, "amount": "10", "asset": "BHFT", "divTime": T, "enInfo": "BHFT distribution",
                      "tranId": 2968885920}], "total": 1}
    (leg,) = norm(raw("/sapi/v1/asset/assetDividend", body)).ledger
    assert (leg.event_type, leg.event_subtype, leg.leg_role, leg.quantity_dec) == \
        ("reward", "dividend", "reward", "10")


@pytest.mark.parametrize("path,row,src,dst", [
    ("/sapi/v1/simple-earn/flexible/history/subscriptionRecord",
     {"amount": "50", "asset": "USDT", "time": T, "purchaseId": 3, "sourceAccount": "SPOT",
      "status": "SUCCESS"}, ("binance:spot", "-50"), ("binance:earn_flex", "50")),
    ("/sapi/v1/simple-earn/flexible/history/redemptionRecord",
     {"amount": "20", "asset": "USDT", "time": T, "redeemId": 4, "destAccount": "SPOT", "status": "SUCCESS"},
     ("binance:earn_flex", "-20"), ("binance:spot", "20")),
    ("/sapi/v1/simple-earn/locked/history/subscriptionRecord",
     {"amount": "5", "asset": "BNB", "time": T, "purchaseId": 9, "positionId": 99, "sourceAccount": "FUND",
      "status": "SUCCESS"}, ("binance:funding", "-5"), ("binance:earn_locked", "5")),
])
def test_earn_subscribe_and_redeem_legs(path, row, src, dst):
    b = norm(raw(path, {"rows": [row], "total": 1}, scope="flexible"))
    out, inn = b.ledger
    assert (out.account, out.quantity_dec) == src and (inn.account, inn.quantity_dec) == dst
    assert {l.event_type for l in b.ledger} == {"transfer"}
    assert {l.event_subtype for l in b.ledger} == {"earn_subscribe" if "subscription" in path else "earn_redeem"}
    assert net(b.ledger) == {}


def test_dual_investment_masked_fixture_subscription_and_settlement_legs():
    body = json.loads(DCI_FX.read_text())["body"]
    b = norm(raw("/sapi/v1/dci/product/positions", body, scope="all"))
    by_sub = defaultdict(list)
    for l in b.ledger:
        by_sub[l.event_subtype].append(l)
    assert len(by_sub["dci_subscribe"]) == 6          # three positions x two legs (active one included)
    assert len(by_sub["dci_settle"]) == 4             # two settled positions x two legs
    (interest,) = by_sub["dci_interest"]
    assert (interest.event_type, interest.asset, interest.quantity_dec, interest.leg_role) == \
        ("interest", "USDT", "0.3288", "reward")
    # not exercised: principal returns in the invest coin and the legs balance
    s1 = [l for l in by_sub["dci_settle"] if l.order_id == "900000001"]
    assert net(s1) == {}
    # exercised: the target coin is delivered at settlePrice
    s2 = by_role([l for l in by_sub["dci_settle"] if l.order_id == "900000002"])
    assert s2[("principal", "USDT")].quantity_dec == "-60" and s2[("counter", "ETH")].quantity_dec == "0.0203389"
    assert s2[("counter", "ETH")].price_hint == 2950.0
    sub = [l for l in by_sub["dci_subscribe"] if l.order_id == "900000003"]
    assert net(sub) == {} and {l.account for l in sub} == {"binance:spot", "binance:dci"}
    assert all(l.event_type == "transfer" for l in by_sub["dci_subscribe"] + by_sub["dci_settle"])
    # an unsettled position has no settlement legs
    assert not [l for l in by_sub["dci_settle"] if l.order_id == "900000003"]


def test_fiat_order_and_payment():
    orders = {"code": "000000", "message": "success", "success": True, "total": 1, "data": [
        {"orderNo": "F1", "fiatCurrency": "EUR", "indicatedAmount": "100", "amount": "99", "totalFee": "1",
         "method": "BankTransfer", "status": "Successful", "createTime": T, "updateTime": T}]}
    pay = {"code": "000000", "success": True, "total": 1, "data": [
        {"orderNo": "P1", "sourceAmount": "50", "fiatCurrency": "EUR", "obtainAmount": "0.001",
         "cryptoCurrency": "BTC", "totalFee": "0.5", "price": "50000", "status": "Completed",
         "createTime": T, "updateTime": T}]}
    b = norm(raw("/sapi/v1/fiat/orders", orders, scope="deposit", params={"transactionType": 0}, seq=1),
             raw("/sapi/v1/fiat/payments", pay, scope="buy", params={"transactionType": 0}, seq=2))
    dep = [l for l in b.ledger if l.order_id == "F1"]
    assert {(l.event_type, l.event_subtype) for l in dep if l.leg_role == "principal"} == \
        {("deposit", "fiat_deposit")}
    assert net(dep) == {"EUR": Decimal("99")}
    buy = by_role([l for l in b.ledger if l.order_id == "P1"])
    assert buy[("principal", "BTC")].quantity_dec == "0.001" and buy[("counter", "EUR")].quantity_dec == "-50"
    assert buy[("fee", "EUR")].quantity_dec == "-0.5" and buy[("fee", "EUR")].event_subtype == "fiat_buy"


def test_a1_renormalising_gives_identical_ids_and_no_duplicates():
    spot = [{"id": 1, "orderId": 10, "symbol": "BTCUSDT", "price": "1", "qty": "1", "quoteQty": "1",
             "commission": "0.1", "commissionAsset": "BNB", "time": T, "isBuyer": True}]
    dci = json.loads(DCI_FX.read_text())["body"]
    recs = [raw("/api/v3/myTrades", spot, scope="BTC/USDT", seq=1),
            raw("/sapi/v1/dci/product/positions", dci, seq=2),
            # the same event seen again through an overlapping page of another run
            raw("/api/v3/myTrades", spot, scope="BTC/USDT", seq=3)]
    a = normalize_records(recs, make_cfg())
    b = normalize_records(list(reversed(recs)), make_cfg())
    ids = [l.ledger_id for l in a.ledger]
    assert len(ids) == len(set(ids)) and set(ids) == {l.ledger_id for l in b.ledger}
    assert len([l for l in a.ledger if l.event_subtype == "spot"]) == 2     # seq 3 deduplicated


def test_malformed_wp_d_rows_become_issues_not_crashes():
    b = normalize_records([raw("/sapi/v1/convert/tradeFlow", {"list": [{"orderStatus": "SUCCESS"}]}),
                           raw("/sapi/v1/asset/dribblet", {"userAssetDribblets": [{"transId": 1}]}, seq=2)],
                          make_cfg())
    assert not b.ledger and len([i for i in b.issues if i.severity == "warn"]) == 2
    assert len(b.coverage) == 2
