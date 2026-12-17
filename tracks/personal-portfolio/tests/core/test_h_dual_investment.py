"""Dual Investment positions: normalized table, totals, export and dashboard panel (moved from the Axioma admin app)."""
import csv
import dataclasses
import json
from decimal import Decimal
from pathlib import Path

from portfolio import tables
from portfolio.dashboard.render import render_dashboard
from portfolio.dashboard.sample import sample_coverage, sample_dci_positions, sample_ledger, sample_model, \
    sample_price_fn, sample_trades_view
from portfolio.metrics.dual import build_positions, totals
from portfolio.trades import derive, write_exports

from portfolio.normalize import normalize_records

from test_d_binance_normalize import make_cfg, norm, raw

FX = Path(__file__).resolve().parents[1] / "collectors/fixtures/dci/positions_masked.json"
PATH = "/sapi/v1/dci/product/positions"


def batch(change=None):
    body = json.loads(FX.read_text())["body"]
    if change:
        change(body["list"])
    return norm(raw(PATH, body, scope="all"))


def by_id(b):
    return {p.position_id: p for p in build_positions(b.dci_positions)}


def test_every_position_is_kept_with_its_outcome(tmp_path):
    b = batch()
    ps = by_id(b)
    assert len(ps) == 3
    back = ps["900000001"]                                      # settled, paid back in the invest coin
    assert (back.status, back.option_type, back.exercised) == ("settled", "CALL", False)
    assert back.apr_pct == 120 and back.strike_price == 70000
    assert back.est_interest == Decimal("0.98630137")           # 100 x 1.2 x 3 / 365
    assert back.realised_interest == Decimal("0.3288")
    ex = ps["900000002"]                                        # exercised: paid in the target coin, no interest figure
    assert ex.exercised is True and ex.settle_asset == "ETH" and ex.realised_interest is None
    act = ps["900000003"]
    assert act.status == "active" and act.exercised is None and act.settle_amount is None
    assert build_positions(b.dci_positions)[0].position_id == "900000003"       # active first
    tables.write_table(tmp_path, "dci_positions", list(b.dci_positions))
    assert sorted(tables.read_table(tmp_path, "dci_positions"), key=lambda r: r.position_id) == \
        sorted(b.dci_positions, key=lambda r: r.position_id)


def test_totals_never_add_different_coins():
    t = {x.invest_coin: x for x in totals(build_positions(batch().dci_positions))}
    assert set(t) == {"USDT", "BTC"}
    u = t["USDT"]
    assert (u.positions, u.invested, u.active, u.settled) == (2, 160, 0, 160)
    assert (u.exercised, u.not_exercised, u.realised_interest) == (1, 1, Decimal("0.3288"))
    assert u.weighted_apr_pct == Decimal("108.75")              # (120 x 100 + 90 x 60) / 160
    assert t["BTC"].active == Decimal("0.01")


def test_failed_purchase_is_listed_but_not_counted():
    b = batch(lambda rows: rows[2].update(purchaseStatus="PURCHASE_FAIL"))
    assert by_id(b)["900000003"].status == "purchase_fail"
    assert "BTC" not in {x.invest_coin for x in totals(build_positions(b.dci_positions))}


def test_newest_read_wins():
    old = batch().dci_positions
    new = [dataclasses.replace(r, run_id="z", ts_fetched=r.ts_fetched + 1, status="SETTLED") for r in old
           if r.position_id == "900000003"]
    ps = build_positions([*new, *old])
    assert len(ps) == 3 and {p.status for p in ps} == {"settled"}


def test_bad_display_field_keeps_the_ledger_legs():
    good = batch()
    body = json.loads(FX.read_text())["body"]
    body["list"][0]["apr"] = "n/a"
    bad = normalize_records([raw(PATH, body, scope="all")], make_cfg())
    assert len(bad.ledger) == len(good.ledger) and len(bad.dci_positions) == 2
    assert any("not listed" in i.message for i in bad.issues)


def test_panel_and_export(tmp_path):
    html = render_dashboard(sample_model(), sample_trades_view())
    panel = html[html.index("<h3>Dual Investment</h3>"):html.index("<h3>Transfers</h3>")]
    for s in ("sample-3", "Weighted APR", "75.00", "0.02004932 ETH", 'data-f="sel">Exercised'):
        assert s in panel
    d = derive(sample_ledger(), sample_coverage(), sample_price_fn, dci_positions=sample_dci_positions())
    write_exports(d, tmp_path)
    with open(tmp_path / "trades_dual_investment.csv", newline="") as fh:
        assert len(list(csv.DictReader(fh))) == 4
    none = derive(sample_ledger(), sample_coverage(), sample_price_fn)
    assert none.dual == []
