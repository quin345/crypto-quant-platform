"""LP-V5 composite decode through collect_onchain -> normalize_records."""
import json

import pytest

from portfolio.collect import run_collect
from portfolio.normalize import normalize_records


def run(kit, *, rpc_extra=(), cfg=None, files=None, wallets_ok=True):
    cfg = cfg or kit.make_cfg()
    t = kit.FakeTransport(rpc_files=files if files is not None else kit.ALL_RPC, rpc_extra=rpc_extra)
    sink = kit.MemorySink()
    summary = run_collect(cfg, sink, "R1", None, exchange=False, onchain=True, now_ms=kit.NOW,
                          transport=t, sleep=lambda s: None)
    return t, cfg, sink, summary, normalize_records(sink.records, cfg)


def lp_balances(batch):
    return {(b.asset_kind, b.asset): b for b in batch.balances if b.account.endswith(":lp")}


def test_lp_v5_full_decode(kit):
    _, _, sink, _, batch = run(kit)
    (row,) = batch.lp_positions
    assert row.token0 == kit.USDT_BSC and row.token1 == kit.WBNB and row.fee == 500
    assert (row.tick_lower, row.tick_upper, row.tick_current) == (-66000, -62000, -63973)
    assert row.liquidity == str(10 ** 20) and row.sqrt_price_x96 == "3234476190304153087556629471"
    assert row.in_range is True and row.fees_method == "collect_static"
    assert row.token_id == "42" and row.block_number == 0x2faf080
    assert row.pool == kit.POOL and (row.symbol0, row.symbol1) == ("USDT", "WBNB")
    assert (row.decimals0, row.decimals1) == (18, 18)
    assert row.amount0 == pytest.approx(230.03863328735770, rel=1e-12)
    assert row.amount1 == pytest.approx(0.39355758261767166, rel=1e-12)
    assert row.price_lower == pytest.approx(0.00136081700314474, rel=1e-12)
    assert row.price_upper == pytest.approx(0.00203005981536578, rel=1e-12)
    assert row.price_current == pytest.approx(0.00166666666666666, rel=1e-12)
    assert row.fees0 == pytest.approx(0.2, rel=1e-15) and row.fees1 == pytest.approx(0.0003, rel=1e-15)
    assert row.labels == ()
    bal = lp_balances(batch)
    assert len(bal) == 4
    u0, u1 = bal[("lp_underlying", "USDT")], bal[("lp_underlying", "WBNB")]
    f0, f1 = bal[("lp_fees", "USDT")], bal[("lp_fees", "WBNB")]
    assert u0.quantity == pytest.approx(row.amount0) and u1.quantity == pytest.approx(row.amount1)
    assert (f0.quantity_dec, f1.quantity_dec) == ("0.2", "0.0003")
    for b in bal.values():
        assert b.account == "web3:bsc:main:lp" and b.position_ref == "pancakeswap_v3:42"
        assert "LP_SIDE" in b.labels and "OUT_OF_RANGE" not in b.labels
        assert b.asset_id == f"evm:56:{b.asset_id.split(':')[-1]}" and b.address == kit.WALLET
    assert u0.price_symbol == "USDT" and u1.price_symbol == "BNB"
    # the lp_position raw record is composite and its collect call is a static eth_call from the owner
    rec = [r for r in sink.records if r.endpoint == "rpc:lp_position"][0]
    body = json.loads(rec.body_text)
    assert set(body["calls"]) == {"positions", "getPool", "slot0", "collect"} and body["block"] == 0x2faf080
    assert rec.params["token_id"] == "42" and rec.params["factory"] == kit.FACTORY


def test_collect_revert_falls_back_to_tokens_owed(kit):
    _, _, _, _, batch = run(kit, files=["collect_revert", *kit.ALL_RPC])
    (row,) = batch.lp_positions
    assert row.fees_method == "tokens_owed" and "FEES_LOWER_BOUND" in row.labels
    assert row.fees0 == pytest.approx(0.123) and row.fees1 == pytest.approx(0.000456)
    fees = [b for b in batch.balances if b.asset_kind == "lp_fees"]
    assert {b.quantity_dec for b in fees} == {"0.123", "0.000456"}
    assert all("FEES_LOWER_BOUND" in b.labels for b in fees)



def _positions_hex(kit, *, liquidity, owed0, owed1):
    base = kit.load_rpc("01_lp_v5")[2]["response"]["result"]
    words = [base[2 + 64 * i: 2 + 64 * (i + 1)] for i in range(12)]
    words[7], words[10], words[11] = (format(x, "064x") for x in (liquidity, owed0, owed1))
    return "0x" + "".join(words)


def test_zero_liquidity_is_closed(kit):
    extra = [kit.rpc_entry("eth_call", _positions_hex(kit, liquidity=0, owed0=0, owed1=0),
                           to=kit.PM, data_prefix="0x99fbab88")]
    _, _, sink, _, batch = run(kit, rpc_extra=extra)
    (row,) = batch.lp_positions
    assert "LP_CLOSED" in row.labels and row.fees_method == "none"
    assert row.amount0 == 0.0 and row.amount1 == 0.0
    assert not [b for b in batch.balances if b.account.endswith(":lp")]
    body = json.loads([r for r in sink.records if r.endpoint == "rpc:lp_position"][0].body_text)
    assert "collect" not in body["calls"]          # not simulated when nothing can be owed


def test_missing_slot0_is_undecoded(kit):
    extra = [kit.rpc_entry("eth_call", error={"code": 3, "message": "execution reverted"},
                           to=kit.POOL, data_prefix="0x3850c7bd")]
    _, _, _, _, batch = run(kit, rpc_extra=extra)
    (row,) = batch.lp_positions
    assert "UNDECODED" in row.labels and row.amount0 is None and row.amount1 is None
    assert row.tick_current is None and row.in_range is None
    assert not [b for b in batch.balances if b.account.endswith(":lp")]
    assert any("slot0" in i.message for i in batch.issues)


def test_out_of_range_labels(kit):
    # price far above the range: tick far above tick_upper
    above = "0x" + format(2 ** 96 * 2, "064x") + format(60000, "064x") + "00" * 32 * 5
    extra = [kit.rpc_entry("eth_call", above, to=kit.POOL, data_prefix="0x3850c7bd")]
    _, _, _, _, batch = run(kit, rpc_extra=extra)
    (row,) = batch.lp_positions
    assert row.in_range is False and "OUT_OF_RANGE" in row.labels
    bal = lp_balances(batch)
    assert ("lp_underlying", "USDT") not in bal           # zero side produces no row
    assert "OUT_OF_RANGE" in bal[("lp_underlying", "WBNB")].labels


def test_onchain_metadata_for_unconfigured_tokens(kit):
    net = kit.make_network(tokens=())
    cfg = kit.make_cfg(networks={"bsc": net})
    extra = [
        kit.rpc_entry("eth_call", "0x" + format(32, "064x") + format(4, "064x") + "55534454".ljust(64, "0"),
                      to=kit.USDT_BSC, data_prefix="0x95d89b41"),
        kit.rpc_entry("eth_call", "0x" + format(32, "064x") + format(4, "064x") + "57424e42".ljust(64, "0"),
                      to=kit.WBNB, data_prefix="0x95d89b41"),
    ]
    _, _, sink, _, batch = run(kit, cfg=cfg, rpc_extra=extra)
    (row,) = batch.lp_positions
    assert (row.symbol0, row.symbol1, row.decimals0, row.decimals1) == ("USDT", "WBNB", 18, 18)
    assert "ONCHAIN_METADATA" in row.labels
    bal = [b for b in batch.balances if b.account.endswith(":lp")]
    assert len(bal) == 4 and all("ONCHAIN_METADATA" in b.labels and b.price_symbol is None for b in bal)
    body = json.loads([r for r in sink.records if r.endpoint == "rpc:lp_position"][0].body_text)
    assert {"token0_symbol", "token0_decimals", "token1_symbol", "token1_decimals"} <= set(body["calls"])


def test_enumerate_truncated_when_over_max_positions(kit):
    net = kit.make_network(lp_managers=(kit.make_network().lp_managers[0].__class__(
        "pancakeswap_v3", kit.PM, kit.FACTORY, 1),))
    cfg = kit.make_cfg(networks={"bsc": net})
    extra = [kit.rpc_entry("eth_call", "0x" + format(3, "064x"), to=kit.PM, data_prefix="0x70a08231")]
    _, _, sink, _, batch = run(kit, cfg=cfg, rpc_extra=extra)
    enum = [r for r in sink.records if r.endpoint == "rpc:lp_enumerate"]
    assert len(enum) == 1 and enum[0].truncated
    assert len([r for r in sink.records if r.endpoint == "rpc:lp_position"]) == 1
    (cov,) = [c for c in batch.coverage if c.endpoint == "rpc:lp_enumerate"]
    assert cov.status == "truncated" and cov.rows == 1


def test_no_positions_is_empty_coverage(kit):
    extra = [kit.rpc_entry("eth_call", "0x" + "0" * 64, to=kit.PM, data_prefix="0x70a08231")]
    _, _, sink, _, batch = run(kit, rpc_extra=extra)
    assert not batch.lp_positions
    (cov,) = [c for c in batch.coverage if c.endpoint == "rpc:lp_enumerate"]
    assert cov.status == "empty" and cov.rows == 0
