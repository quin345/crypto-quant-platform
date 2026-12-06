import pytest
from a_helpers import DAY, make_cfg, quote

from portfolio.pricing import asset_class, build_price_book, price_holding
from portfolio.types import Label, PriceSource

CFG = make_cfg().pricing


def book(*quotes, run="R1", cfg=CFG):
    return build_price_book(quotes, cfg, run)


def test_usdt_par_assumed_label():
    pv = book().usdt_usd()
    assert pv.price_usd == 1.0 and pv.source == PriceSource.USDT_PAR_ASSUMED
    assert pv.labels == (Label.USDT_USD_ASSUMED.value,)
    assert book().price("USDT") == pv


def test_usdt_usd_market_used_when_present():
    b = book(quote(symbol="USDTUSD", price=0.9995))
    pv = b.usdt_usd()
    assert pv.price_usd == 0.9995 and pv.source == PriceSource.BINANCE_TICKER and pv.labels == ()
    b2 = book(quote(symbol="USDTUSD", price=0.9995), quote(symbol="BTCUSDT", price=60000))
    assert b2.price("BTC").price_usd == pytest.approx(60000 * 0.9995)


def test_cross_through_usdt():
    b = book(quote(symbol="USDCUSDT", price=0.9998), quote(symbol="BTCUSDT", price=60000))
    pv = b.price("USDC")
    assert pv.price_usd == pytest.approx(0.9998) and pv.source == PriceSource.BINANCE_TICKER
    assert pv.labels == (Label.USDT_USD_ASSUMED.value,)      # labels of usdt_usd propagate
    assert b.price("btc").price_usd == 60000                  # case-insensitive


def test_missing_market_is_unpriced_no_inverse_no_similarity():
    b = book(quote(symbol="USDTBTC", price=1 / 60000), quote(symbol="BTCUSDC", price=60000))
    for s in ("BTC", "DOGE", "", "USDC"):
        pv = b.price(s)
        assert pv.price_usd is None and pv.source == PriceSource.NONE
        assert pv.labels == (Label.UNPRICED.value,)


def test_bad_prices_are_ignored():
    b = book(quote(symbol="BTCUSDT", price=0.0), quote(symbol="ETHUSDT", price=float("nan")))
    assert b.price("BTC").price_usd is None and b.price("ETH").price_usd is None


def test_ticker_only_this_run():
    old = quote(run="R0", symbol="BTCUSDT", price=1.0)
    new = quote(run="R1", symbol="ETHUSDT", price=2.0)
    b = book(old, new)
    assert b.price("BTC").price_usd is None and b.price("ETH").price_usd == 2.0


def test_price_symbol_none_unpriced():
    pv = price_holding(book(quote()), None, ())
    assert pv.price_usd is None and Label.UNPRICED.value in pv.labels


@pytest.mark.parametrize("label", ["UNKNOWN_TOKEN", "SPAM", "TOKENIZED_STOCK", "DISCOVERED"])
def test_blocked_labels_unpriced_even_if_symbol_matches(label):   # AC7
    b = book(quote(symbol="BTCUSDT", price=60000))
    for sym in ("USDT", "BTC"):
        pv = price_holding(b, sym, (label,))
        assert pv.price_usd is None and pv.source == PriceSource.NONE
        assert pv.labels == (Label.UNPRICED.value,)
    assert price_holding(b, "BTC", ()).price_usd == 60000


def test_kline_lookup_by_day_and_latest_run_wins():
    d = 20_000 * DAY
    k = lambda run, sym, day, p: quote(run=run, symbol=sym, price=p, source="binance_kline_1d", ts=day * DAY)
    b = book(k("R0", "ETHUSDT", 20_000, 3000.0), k("R0", "ETHUSDT", 20_001, 3100.0),
             k("R1", "ETHUSDT", 20_000, 3050.0), k("R2", "ETHUSDT", 20_002, 1.0), run="R1")
    assert b.kline_close_usd("ETH", d).price_usd == 3050.0                 # R1 beats R0
    assert b.kline_close_usd("ETH", d).source == PriceSource.BINANCE_KLINE_1D
    assert b.kline_close_usd("ETH", d + 12345).price_usd == 3050.0         # any ms of that day
    assert b.kline_close_usd("ETH", d + DAY).price_usd == 3100.0
    assert b.kline_close_usd("ETH", d + 5 * DAY).price_usd is None          # missing day
    assert b.kline_close_usd("BTC", d).price_usd is None
    assert b.kline_close_usd("USDT", d) == b.usdt_usd()
    assert b.kline_close_usd("ETH", d).labels == (Label.USDT_USD_ASSUMED.value,)


def test_pool_implied_never_valued():
    assert PriceSource.POOL_IMPLIED not in {book(quote()).price(s).source for s in ("BTC", "X")}


def test_asset_class():
    assert asset_class("USDC", True, CFG) == "stablecoin"
    assert asset_class("usdt", True, CFG) == "stablecoin"
    assert asset_class("BTC", True, CFG) == "volatile"
    assert asset_class("USDC", False, CFG) == "unpriced"
    assert asset_class(None, False, CFG) == "unpriced"
