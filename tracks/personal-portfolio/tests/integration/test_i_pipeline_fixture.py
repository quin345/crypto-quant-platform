"""Lead integration test (SPEC-002 section 7.4 item 1): fixtures -> collect -> RawStore -> build ->
model -> HTML. Reuses the WP-B fake transport / config builders from tests/collectors/conftest.py."""
from __future__ import annotations

import importlib.util
import logging
import re
import sys
from pathlib import Path

import pytest

from portfolio.build import run_build
from portfolio.collect import run_collect
from portfolio.dashboard.render import render_dashboard
from portfolio.logutil import setup_logging
from portfolio.model import build_dashboard_model
from portfolio.paths import assert_safe_data_root, resolve_paths
from portfolio.raw_store import RawStore

_CONF = Path(__file__).resolve().parents[1] / "collectors" / "conftest.py"
_spec = importlib.util.spec_from_file_location("_wpb_kit", _CONF)
kitmod = importlib.util.module_from_spec(_spec)
sys.modules["_wpb_kit"] = kitmod
_spec.loader.exec_module(kitmod)

RUN_ID = "20251201T000000Z"
SECTION_IDS = ("sec-overview", "sec-allocation", "sec-holdings", "sec-lp", "sec-income",
               "sec-flows", "sec-idle", "sec-performance", "sec-risk", "sec-quality")
ADDR_RE = re.compile(r"0x[0-9a-fA-F]{40}")


def _trades_override(query, n):
    return None if query.get("symbol") == "BTCUSDT" else (200, {}, [])


@pytest.fixture(scope="module")
def pipe(tmp_path_factory):
    root = tmp_path_factory.mktemp("portfolio-data")
    paths = resolve_paths(data_root=root)
    assert_safe_data_root(paths)
    cfg = kitmod.make_cfg()
    assert cfg.general.mask_addresses is True
    creds = kitmod.BinanceCredentials(kitmod.API_KEY, kitmod.SECRET)
    setup_logging(paths, RUN_ID, redact=[kitmod.API_KEY, kitmod.SECRET])
    try:
        transport = kitmod.FakeTransport(
            rpc_files=("01_lp_v5", "02_wallet", "90_generic"),
            binance_overrides={("GET", "/api/v3/myTrades"): _trades_override})
        store = RawStore(paths.raw)
        summary = run_collect(cfg, store, RUN_ID, creds, now_ms=kitmod.NOW, transport=transport,
                              sleep=lambda s: None)
        build = run_build(cfg, paths)
        model = build_dashboard_model(cfg, paths, now_ms=kitmod.NOW)
        html = render_dashboard(model)
        (paths.reports / "dashboard.html").write_text(html, encoding="utf-8")
        logging.getLogger("portfolio").info("integration run done")
    finally:
        root_logger = logging.getLogger()
        for h in list(root_logger.handlers):
            if isinstance(h, logging.FileHandler) or getattr(h, "_portfolio", False):
                root_logger.removeHandler(h)
                h.close()
        for h in list(logging.getLogger("portfolio").handlers):
            logging.getLogger("portfolio").removeHandler(h)
            h.close()
    return paths, cfg, summary, build, model, html


def test_collect_clean(pipe):
    _, _, summary, build, _, _ = pipe
    assert summary.aborted_sources == () and summary.errors == ()
    assert build.latest_run_id == RUN_ID
    assert build.latest_snapshot_complete is True
    assert build.coverage_errors == 0


def _binance_nav(model):
    return sum(h.value_usd for h in model.holdings.priced if h.venue == "binance")


def test_binance_nav_exact(pipe):
    _, _, _, _, model, _ = pipe
    expected = 0.01 * 60000 + 50 + 100 + 1.5 * 600 + 200 - 3.5
    assert expected == pytest.approx(1846.5, abs=1e-9)
    assert _binance_nav(model) == pytest.approx(1846.5, abs=1e-9)
    pts = [p for p in model.performance.nav_points if p.perimeter == "binance"]
    assert pts, "no binance nav point"
    assert pts[-1].nav_usd == pytest.approx(1846.5, abs=1e-9)
    assert pts[-1].complete is True


def test_ldo_unpriced_and_snapshot_complete(pipe):
    _, _, _, _, model, _ = pipe
    ldo = [h for h in model.holdings.unpriced if h.asset == "LDO"]
    assert ldo and all(h.value_usd is None for h in ldo)
    assert not [h for h in model.holdings.priced if h.asset == "LDO"]
    assert model.header.nav_complete is True
    assert "PARTIAL_SNAPSHOT" not in {l for h in (*model.holdings.priced, *model.holdings.unpriced)
                                      for l in h.labels}


def _all_files(root: Path):
    return [p for p in root.rglob("*") if p.is_file()]


def test_ac4_no_secret_anywhere(pipe):
    paths, *_ = pipe
    files = _all_files(paths.root)
    kinds = {p.relative_to(paths.root).parts[0] for p in files}
    assert {"raw", "normalized", "snapshots", "reports", "logs"} <= kinds
    needles = [kitmod.API_KEY.encode(), kitmod.SECRET.encode()]
    for p in files:
        data = p.read_bytes()
        for n in needles:
            assert n not in data, f"secret found in {p.relative_to(paths.root)}"


def test_ac5_html_masked_and_sections(pipe):
    _, cfg, _, _, model, html = pipe
    assert model.header.masked is True
    assert html.strip()
    for sid in SECTION_IDS:
        assert f'id="{sid}"' in html, sid
    full = {w.address.lower() for w in cfg.wallets}
    assert full
    found = {m.lower() for m in ADDR_RE.findall(html)}
    assert not (found & full)
    for a in full:
        assert a not in html.lower()
