"""WP-G derived tables: matching (A13), FIFO realised result (A14), activity, fills, costs."""
from decimal import Decimal as D

from portfolio.dashboard.sample import make_leg
from portfolio.metrics.activity import build_activity
from portfolio.metrics.costs import build_costs
from portfolio.metrics.fills import build_fills, totals_by_symbol
from portfolio.metrics.match import match_internal
from portfolio.metrics.realized import build_realized

HOUR = 3_600_000
DAY = 24 * HOUR
T0 = 1_790_000_000_000
TX1 = "0x" + "11" * 32
TX2 = "0x" + "22" * 32
WALLET = "web3:ethereum:abc123"


def _wd(group, ts, asset, qty, tx, *, venue="binance", account="binance:spot"):
    return make_leg(group, ts, venue, account, asset, qty, "withdrawal", "onchain", "principal", tx=tx, network="ETH")


def _dep(group, ts, asset, qty, tx):
    return make_leg(group, ts, "web3", WALLET, asset, qty, "transfer", "token", "principal", tx=tx, network="ethereum")


# ------------------------------------------------------------------ A13
def test_a13_same_tx_hash_forms_one_internal_pair():
    ledger = [_wd("wd", T0, "USDT", "-100", TX1), _dep("dep", T0 + 5 * HOUR, "USDT", "100", TX1.upper().replace("0X", "0x"))]
    res = match_internal(ledger)
    assert len(res.pairs) == 1 and res.unmatched == ()
    p = res.pairs[0]
    assert p.method == "TX_HASH" and p.flags == () and p.amount_out == D(100) == p.amount_in
    assert res.internal_ids == {"wd": p.internal_match_id, "dep": p.internal_match_id}
    assert len(p.internal_match_id) == 16
    # deterministic
    assert match_internal(list(reversed(ledger))).pairs[0].internal_match_id == p.internal_match_id


def test_a13_wallet_to_binance_deposit_matches_by_hash():
    ledger = [
        make_leg("out", T0, "web3", WALLET, "ETH", "-1.5", "transfer", "native", "principal", tx=TX1),
        make_leg("in", T0 + HOUR, "binance", "binance:spot", "ETH", "1.5", "deposit", "onchain", "principal", tx=TX1)]
    (p,) = match_internal(ledger).pairs
    assert p.out_leg.venue == "web3" and p.in_leg.venue == "binance"


def test_a13_mismatch_is_unmatched_internal():
    ledger = [_wd("wd", T0, "USDT", "-100", TX1), _dep("dep", T0 + HOUR, "USDT", "37", TX2)]
    res = match_internal(ledger)
    assert res.pairs == () and res.internal_ids == {}
    assert {m.leg.event_group_id for m in res.unmatched} == {"wd", "dep"}


def test_a13_fallback_time_amount_is_inferred_and_bounded():
    near = [_wd("wd", T0, "USDC", "-500", TX1), _dep("dep", T0 + HOUR, "USDC", "499.9", TX2)]
    (p,) = match_internal(near).pairs
    assert p.method == "TIME_AMOUNT" and p.flags == ("INFERRED",)
    far = [_wd("wd", T0, "USDC", "-500", TX1), _dep("dep", T0 + 5 * HOUR, "USDC", "499.9", TX2)]
    assert match_internal(far).pairs == ()
    off = [_wd("wd", T0, "USDC", "-500", TX1), _dep("dep", T0 + HOUR, "USDC", "450", TX2)]
    assert match_internal(off).pairs == ()
    other_asset = [_wd("wd", T0, "USDC", "-500", TX1), _dep("dep", T0 + HOUR, "USDT", "500", TX2)]
    assert len(match_internal(other_asset).unmatched) == 2


def test_a13_internal_binance_moves_fiat_and_spam_are_not_movements():
    ledger = [
        make_leg("t", T0, "binance", "binance:spot", "USDT", "-5", "transfer", "internal:MAIN_FUNDING", "principal"),
        make_leg("f", T0, "binance", "binance:spot", "EUR", "10", "deposit", "fiat", "principal"),
        make_leg("s", T0, "web3", WALLET, "SCAM", "9", "transfer", "token", "principal", labels=("SPAM",))]
    res = match_internal(ledger)
    assert [m.leg.event_group_id for m in res.movements] == ["f"]      # fiat listed, not matchable
    assert res.unmatched == ()


# ------------------------------------------------------------------ A14
def _trade(group, ts, base, qty, quote, quote_qty, hint=None):
    return [make_leg(group, ts, "binance", "binance:spot", base, qty, "trade", "spot", "principal", hint=hint),
            make_leg(group, ts, "binance", "binance:spot", quote, quote_qty, "trade", "spot", "counter", idx=1)]


def test_a14_fifo_hand_computed_to_1e9():
    # buy 1 BTC @100, buy 1 BTC @200, sell 1.5 @300  -> cost 100 + 0.5*200 = 200, proceeds 450, result 250
    ledger = (_trade("b1", T0, "BTC", "1", "USDT", "-100", 100.0)
              + _trade("b2", T0 + DAY, "BTC", "1", "USDT", "-200", 200.0)
              + _trade("s1", T0 + 2 * DAY, "BTC", "-1.5", "USDT", "450", 300.0))
    # ETH priced from the table only: buy 2 @10, sell 1 @15 -> +5; remaining 1 @10 stays open
    prices = {"USDT": D(1), "ETH": None}

    def price_fn(asset, ts):
        if asset == "ETH":
            return D(10) if ts < T0 + DAY else D(15)
        return prices.get(asset)
    ledger += (_trade("e1", T0, "ETH", "2", "USDT", "-20") + _trade("e2", T0 + 2 * DAY, "ETH", "-1", "USDT", "15"))
    res = build_realized(ledger, price_fn)
    btc = [d for d in res.disposals if d.asset == "BTC"]
    assert len(btc) == 1
    assert abs(float(btc[0].result_usd) - 250.0) < 1e-9
    assert btc[0].proceeds_usd == D(450) and btc[0].cost_usd == D(200)
    (eth,) = [d for d in res.disposals if d.asset == "ETH"]
    assert abs(float(eth.result_usd) - 5.0) < 1e-9
    assert abs(float(res.spot_total_usd) - 255.0) < 1e-9
    assert dict((a, (u, c)) for a, u, c in res.open_lots) == {"BTC": (D("0.5"), D(100)), "ETH": (D(1), D(10))}
    assert res.unpriced_assets == () and res.uncovered == ()
    assert res.basis == "ANALYTICS_BASIS" and all(r.basis == "ANALYTICS_BASIS" for r in res.rows)
    months = [r for r in res.rows if r.category == "spot_fifo"]
    assert sum(r.amount for r in months) == D(255)


def test_a14_unpriced_assets_are_excluded_and_counted_not_guessed():
    ledger = (_trade("b1", T0, "BTC", "1", "USDT", "-100", 100.0)
              + _trade("s1", T0 + DAY, "BTC", "-1", "USDT", "130", 130.0)
              + _trade("z1", T0, "ZZZ", "10", "QQQ", "-5")                    # no hint, no price: both unpriced
              + _trade("z2", T0 + DAY, "ZZZ", "-10", "QQQ", "9"))
    res = build_realized(ledger, lambda a, ts: D(1) if a == "USDT" else None)
    # BTC priced by hint x USDT; ZZZ and QQQ excluded and counted
    assert res.unpriced_assets == ("QQQ", "ZZZ")
    assert res.unpriced_legs == 4
    assert {d.asset for d in res.disposals} == {"BTC"}
    assert res.spot_total_usd == D(30)


def test_a14_sale_without_lot_is_uncovered_not_guessed():
    ledger = _trade("s1", T0, "BTC", "-2", "USDT", "260", 130.0) + _trade("b", T0 - DAY, "BTC", "0.5", "USDT", "-50", 100.0)
    res = build_realized(ledger, lambda a, ts: D(1) if a == "USDT" else None)
    (d,) = res.disposals
    assert d.quantity == D("0.5") and d.uncovered_quantity == D("1.5")
    assert d.cost_usd == D(50) and d.result_usd == D("0.5") * 130 - 50
    assert res.uncovered == (("BTC", D("1.5")),)


def test_futures_income_is_authority_funding_separate():
    fill = [make_leg("f1", T0, "binance", "binance:usdm", "BTCUSDT-PERP", "0.1", "trade", "usdm_fill", "principal"),
            make_leg("f1", T0, "binance", "binance:usdm", "USDT", "7.5", "trade", "usdm_fill", "pnl", idx=1)]
    income = [make_leg("i1", T0, "binance", "binance:usdm", "USDT", "7.5", "realized_pnl", "usdm_income:REALIZED_PNL", "pnl")]
    fund = [make_leg("u1", T0, "binance", "binance:usdm", "USDT", "-0.25", "funding", "usdm_income:FUNDING_FEE", "funding")]
    rows = {(r.category, r.source): r for r in build_realized(fill + income + fund, lambda a, t: D(1)).rows}
    assert rows[("futures_realized", "income")].amount == D("7.5")
    assert ("futures_realized", "fills") not in rows                       # not double counted
    assert rows[("funding", "ledger")].amount == D("-0.25")
    only_fill = {(r.category, r.source) for r in build_realized(fill, lambda a, t: D(1)).rows}
    assert only_fill == {("futures_realized", "fills")}


# ------------------------------------------------------------------ activity, fills, costs
def _spot_buy(group="g1", ts=T0):
    return [make_leg(group, ts, "binance", "binance:spot", "BTC", "0.01", "trade", "spot", "principal", order="77",
                     symbol="BTCUSDT", hint=60000.0),
            make_leg(group, ts, "binance", "binance:spot", "USDT", "-600", "trade", "spot", "counter", order="77", idx=1),
            make_leg(group, ts, "binance", "binance:spot", "BNB", "-0.0005", "trade", "spot", "fee", order="77", idx=2)]


def test_activity_one_line_per_group_newest_first_with_flags():
    ledger = (_spot_buy("old", T0) + _spot_buy("new", T0 + DAY)
              + [make_leg("w", T0 + 2 * DAY, "web3", WALLET, "ETH", "1", "transfer", "native", "principal", network="ethereum",
                          tx=TX1, labels=("SPAM", "INFERRED"))])
    rows = build_activity(ledger, internal_ids={"w": "m1"}, unmatched_groups={"new"})
    assert [r.event_group_id for r in rows] == ["w", "new", "old"]
    new = rows[1]
    assert new.assets == ("BTC", "USDT", "BNB") and new.order_id == "77" and new.venue == "binance"
    assert new.event_type == "trade" and new.event_subtype == "spot"
    assert ("BNB", D("-0.0005"), "fee") in new.legs
    assert new.flags == ("UNMATCHED_INTERNAL",)
    assert rows[0].flags == ("INFERRED", "SPAM") and rows[0].internal_match_id == "m1" and rows[0].tx_hash == TX1
    assert rows[0].network == "ethereum"


def test_fills_side_price_value_fee():
    fills = build_fills(_spot_buy() + [
        make_leg("s", T0 + DAY, "binance", "binance:spot", "BTC", "-0.004", "trade", "spot", "principal", symbol="BTCUSDT"),
        make_leg("s", T0 + DAY, "binance", "binance:spot", "USDT", "260", "trade", "spot", "counter", idx=1),
        make_leg("s", T0 + DAY, "binance", "binance:spot", "USDT", "-0.26", "trade", "spot", "fee", idx=2)])
    sell, buy = fills
    assert (buy.side, buy.quantity, buy.price, buy.quote_asset, buy.quote_value) == ("BUY", D("0.01"), D(60000), "USDT", D(600))
    assert buy.fees == (("BNB", D("0.0005")),) and buy.symbol == "BTCUSDT" and buy.order_id == "77"
    assert (sell.side, sell.quantity, sell.price, sell.quote_value) == ("SELL", D("0.004"), D(65000), D(260))
    assert sell.fees == (("USDT", D("0.26")),)
    (t,) = totals_by_symbol(fills)
    assert (t.symbol, t.fills, t.buy_quantity, t.sell_quantity, t.quote_value) == ("BTCUSDT", 2, D("0.01"), D("0.004"), D(860))
    assert t.fee_by_asset == (("BNB", D("0.0005")), ("USDT", D("0.26")))


def test_fills_futures_fill_and_dust_and_non_trades_skipped():
    ledger = [
        make_leg("f", T0, "binance", "binance:usdm", "BTCUSDT-PERP", "-0.1", "trade", "usdm_fill", "principal",
                 symbol="BTCUSDT", hint=60000.0),
        make_leg("f", T0, "binance", "binance:usdm", "USDT", "-1.2", "trade", "usdm_fill", "fee", idx=1),
        make_leg("d", T0, "binance", "binance:spot", "ADA", "-3", "trade", "dust", "principal"),
        make_leg("d", T0, "binance", "binance:spot", "DOGE", "-9", "trade", "dust", "principal", idx=1),
        make_leg("d", T0, "binance", "binance:spot", "BNB", "0.01", "trade", "dust", "counter", idx=2),
        make_leg("x", T0, "binance", "binance:spot", "USDT", "5", "reward", "earn_reward", "reward")]
    fills = build_fills(ledger)
    fut = [f for f in fills if f.subtype == "usdm_fill"][0]
    assert fut.side == "SELL" and fut.quote_value == D(6000) and fut.quote_asset == "USDT" and fut.fees == (("USDT", D("1.2")),)
    dust = [f for f in fills if f.subtype == "dust"]
    assert {f.base_asset for f in dust} == {"ADA", "DOGE"} and all(f.side == "SELL" for f in dust)
    assert len(fills) == 3


def test_costs_by_month_venue_asset_and_share():
    ledger = _spot_buy("t1", T0) + [
        make_leg("w", T0, "binance", "binance:spot", "USDT", "-100", "withdrawal", "onchain", "principal"),
        make_leg("w", T0, "binance", "binance:spot", "USDT", "-1", "fee", "withdraw_fee", "fee", idx=1),
        make_leg("g", T0, "web3", WALLET, "ETH", "-0.002", "fee", "gas", "fee", network="ethereum"),
        make_leg("g2", T0, "web3", WALLET, "WEIRD", "-5", "fee", "gas", "fee", network="ethereum")]
    price = {"USDT": D(1), "BNB": D(600), "ETH": D(3000)}
    res = build_costs(ledger, build_fills(ledger), lambda a, ts: price.get(a))
    by = {(r.venue, r.asset, r.category): r for r in res.rows}
    assert by[("binance", "BNB", "trading_fee")].usd == D("0.3")
    assert by[("binance", "USDT", "withdrawal_fee")].amount == D(1)
    assert by[("web3", "ETH", "gas")].usd == D(6)
    weird = by[("web3", "WEIRD", "gas")]
    assert weird.amount == D(5) and weird.usd is None and weird.unpriced_count == 1     # kept, not valued
    (share,) = [s for s in res.shares if s.venue == "binance"]
    assert share.trading_fees_usd == D("0.3") and share.traded_usd == D(600)
    assert share.share == D("0.3") / D(600) and share.unpriced_trades == 0
