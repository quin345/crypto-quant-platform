from a_helpers import ADDR, bal, cov, full_binance_cov, make_cfg, quote

from portfolio.snapshot import build_snapshot, completeness, location_key, location_name


def snap(cfg, balances, coverage, prices):
    return build_snapshot(cfg, "R1", balances, coverage, prices)


def test_complete_snapshot_prices_and_ts():
    cfg = make_cfg()
    bals = [bal(ts=10, asset="USDT", qty=100), bal(ts=20, asset="BTC", qty=0.01),
            bal(ts=5, asset="LDO", qty=5, price_symbol="LDO")]
    rows = snap(cfg, bals, full_binance_cov(), [quote(symbol="BTCUSDT", price=60000)])
    assert all(r.ts_snapshot == 20 and r.snapshot_complete for r in rows)
    by = {r.asset: r for r in rows}
    assert by["USDT"].value_usd == 100 and by["USDT"].asset_class == "stablecoin"
    assert by["USDT"].price_source == "usdt_par_assumed" and "USDT_USD_ASSUMED" in by["USDT"].labels
    assert by["BTC"].value_usd == 600 and by["BTC"].asset_class == "volatile"
    assert by["LDO"].value_usd is None and by["LDO"].asset_class == "unpriced"      # no market
    assert "UNPRICED" in by["LDO"].labels and by["LDO"].price_source == "none"
    assert all("PARTIAL_SNAPSHOT" not in r.labels for r in rows)
    assert [r.asset_id for r in rows] == sorted(r.asset_id for r in rows)


def test_unknown_token_never_adds_to_value():
    cfg = make_cfg()
    rows = snap(cfg, [bal(asset="USDT", qty=1e6, labels=("UNKNOWN_TOKEN",), account="web3:bsc:w", venue="web3")],
                full_binance_cov(), [])
    assert rows[0].value_usd is None and "UNPRICED" in rows[0].labels


def test_missing_futures_row_is_partial_when_enabled_only_then():
    cov_no_fut = full_binance_cov(futures=False)
    b = [bal(asset="USDT", qty=1)]
    rows = snap(make_cfg(), b, cov_no_fut, [])
    assert not rows[0].snapshot_complete and "PARTIAL_SNAPSHOT" in rows[0].labels
    cfg_off = make_cfg("[binance]\nfutures_enabled = false\n")
    rows = snap(cfg_off, b, cov_no_fut, [])
    assert rows[0].snapshot_complete and "PARTIAL_SNAPSHOT" not in rows[0].labels


def test_futures_fallback_v2_row_counts():
    c = full_binance_cov(futures=False) + [cov("R1", "GET /fapi/v3/account", "usdm", "error", kind="balance"),
                                           cov("R1", "GET /fapi/v2/account", "usdm", "ok", kind="balance")]
    assert completeness(make_cfg(), c) == (True, [])


def test_each_group_required():
    cfg = make_cfg()
    base = full_binance_cov()
    assert completeness(cfg, base)[0]
    for i, c in enumerate(base):
        missing = base[:i] + base[i + 1:]
        assert not completeness(cfg, missing)[0], c.endpoint
        bad = base[:i] + [cov(c.run_id, c.endpoint, c.scope, "error", kind=c.kind)] + base[i + 1:]
        assert not completeness(cfg, bad)[0], c.endpoint
    for st in ("truncated", "skipped", "unsupported"):
        bad = [cov("R1", c.endpoint, c.scope, st, kind=c.kind) if c.scope == "spot" else c for c in base]
        assert not completeness(cfg, bad)[0]
    ok_empty = [cov("R1", c.endpoint, c.scope, "empty", kind=c.kind) for c in base]
    assert completeness(cfg, ok_empty)[0]


def test_binance_disabled_and_earn_disabled():
    only_prices = [cov("R1", "GET /api/v3/ticker/price")]
    assert completeness(make_cfg("[binance]\nenabled = false\n"), only_prices)[0]
    assert not completeness(make_cfg(), only_prices)[0]
    no_earn = full_binance_cov(earn=False)
    assert not completeness(make_cfg(), no_earn)[0]
    assert completeness(make_cfg("[binance]\nearn_enabled = false\n"), no_earn)[0]
    assert not completeness(make_cfg("[binance]\nenabled = false\n"), [])[0]       # prices always


WALLET = f'[[wallets]]\nlabel = "main"\naddress = "{ADDR}"\nnetworks = ["bsc"]\n'


def wallet_cov(cfg, *, skip=None, status_for=None):
    net = cfg.networks["bsc"]
    out = [cov("R1", "rpc:eth_getBalance", "bsc:main", kind="balance")]
    for t in net.tokens:
        out.append(cov("R1", "rpc:erc20_balanceOf", f"bsc:main:{t.address}", kind="balance"))
    for lp in net.lp_managers:
        out.append(cov("R1", "rpc:lp_enumerate", f"bsc:main:{lp.protocol}", kind="lp"))
    out = [c for c in out if c.scope != skip]
    if status_for:
        out = [cov("R1", c.endpoint, c.scope, "error", kind=c.kind) if c.scope == status_for else c for c in out]
    return out


def test_wallet_groups():
    cfg = make_cfg("[binance]\nenabled = false\n" + WALLET)
    base = [cov("R1", "GET /api/v3/ticker/price")]
    assert completeness(cfg, base + wallet_cov(cfg))[0]
    assert not completeness(cfg, base)[0]                                   # nothing fetched
    assert not completeness(cfg, base + wallet_cov(cfg, skip="bsc:main"))[0]
    tok = cfg.networks["bsc"].tokens[0].address
    assert not completeness(cfg, base + wallet_cov(cfg, skip=f"bsc:main:{tok}"))[0]
    assert not completeness(cfg, base + wallet_cov(cfg, status_for=f"bsc:main:{tok}"))[0]
    assert not completeness(cfg, base + wallet_cov(cfg, status_for="bsc:main:uniswap_v3"))[0]
    pos = cov("R1", "rpc:lp_position", "bsc:main:uniswap_v3:7", "error", kind="lp")
    assert not completeness(cfg, base + wallet_cov(cfg) + [pos])[0]
    # discovered token rows are not in config -> a failure there does not matter
    extra = cov("R1", "rpc:erc20_balanceOf", "bsc:main:0x" + "9" * 40, "error", kind="balance")
    assert completeness(cfg, base + wallet_cov(cfg) + [extra])[0]
    ok, missing = completeness(cfg, base)
    assert missing == ["main@bsc"]


def test_other_runs_ignored_and_empty_run():
    cfg = make_cfg()
    other = full_binance_cov("R0")
    rows = build_snapshot(cfg, "R1", [bal(run="R1")], other, [])
    assert not rows[0].snapshot_complete          # coverage of R0 does not count for R1
    assert build_snapshot(cfg, "R1", [], full_binance_cov(), []) == []


def test_location_names():
    assert location_name("binance:spot") == "Binance Spot"
    assert location_name("binance:usdm") == "Binance USDⓈ-M Futures"
    assert location_name("web3:bsc:main") == "bsc · main"
    assert location_name("web3:bsc:main:lp") == "bsc · main · LP"
    assert location_key("web3:bsc:main:lp") == ("web3:bsc", "bsc")
    assert location_key("binance:earn_flex") == ("binance:earn_flex", "Binance Earn Flexible")
