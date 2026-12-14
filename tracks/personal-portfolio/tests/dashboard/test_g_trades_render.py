"""WP-G dashboard: Trades and Transactions section (A15), embed cap, masking, escaping, exports."""
import re
import time
from html.parser import HTMLParser

import pytest

from portfolio.config import ConfigError, TradesSettings, load_trades_settings, parse_config, parse_trades_settings
from portfolio.dashboard.render import EMPTY_TRADES_MESSAGE, render_dashboard
from portfolio.dashboard.sample import make_leg, sample_model, sample_price_fn, sample_trades_view
from portfolio.dashboard.trades_js import JS, JS_HASH
from portfolio.model import empty_trades_view
from portfolio.trades import derive, make_view, write_exports

T0 = 1_790_000_000_000
DAY = 86_400_000
WALLET = "web3:ethereum:abc123"
PRICES = {"USDT": 1, "BTC": 64000, "ETH": 3200, "BNB": 600}


def _price(asset, ts):
    from decimal import Decimal
    return Decimal(PRICES[asset]) if asset in PRICES else None


def _view(ledger, *, embed=5000, mask=True, page=50):
    d = derive(ledger, [], _price)
    return make_view(d, embed_limit=embed, page_size=page, mask=mask, is_sample=False, csv_hint="/data/reports/trades_*.csv")


def _render(view):
    return render_dashboard(sample_model("full"), view)


def _trades_html(out):
    return out[out.index('<section id="sec-trades"'):out.index('<section id="sec-idle"')]


def synthetic_ledger(n_events):
    """Deterministic ledger with `n_events` event groups: spot trades, futures fills, gas, transfers pairs."""
    L = []
    for i in range(n_events):
        ts = T0 + i * 60_000
        k = i % 5
        g = f"e{i}"
        if k in (0, 1):
            asset = ("BTC", "ETH")[k]
            q = "0.01" if i % 2 else "-0.01"
            L += [make_leg(g, ts, "binance", "binance:spot", asset, q, "trade", "spot", "principal", order=str(i),
                           symbol=asset + "USDT", hint=float(PRICES[asset])),
                  make_leg(g, ts, "binance", "binance:spot", "USDT", "-6.4" if i % 2 else "6.4", "trade", "spot", "counter",
                           order=str(i), idx=1),
                  make_leg(g, ts, "binance", "binance:spot", "BNB", "-0.0001", "trade", "spot", "fee", order=str(i), idx=2)]
        elif k == 2:
            L += [make_leg(g, ts, "binance", "binance:usdm", "USDT", "0.01", "funding", "usdm_income:FUNDING_FEE", "funding")]
        elif k == 3:
            h = "0x" + format(i, "064x")
            L += [make_leg(g, ts, "binance", "binance:spot", "USDT", "-10", "withdrawal", "onchain", "principal", tx=h),
                  make_leg(g + "d", ts + 1000, "web3", WALLET, "USDT", "10", "transfer", "token", "principal", tx=h,
                           network="ethereum")]
        else:
            L += [make_leg(g, ts, "web3", WALLET, "ETH", "-0.001", "fee", "gas", "fee", network="ethereum",
                           tx="0x" + format(i, "064x"))]
    return L


class _Balance(HTMLParser):
    VOID = {"meta", "br", "hr", "input", "link", "img", "col", "wbr"}

    def __init__(self):
        super().__init__()
        self.stack, self.errors = [], []

    def handle_starttag(self, tag, attrs):
        if tag not in self.VOID:
            self.stack.append(tag)

    def handle_endtag(self, tag):
        if not self.stack or self.stack[-1] != tag:
            self.errors.append(tag)
        else:
            self.stack.pop()


# ------------------------------------------------------------------ sample / demo
def test_sample_section_has_all_panels_filters_and_tables():
    out = render_dashboard(sample_model("full"), sample_trades_view())
    sec = _trades_html(out)
    assert "SAMPLE DATA" in sec
    for h in ("Completeness", "Activity", "Trades", "Transfers", "UNMATCHED_INTERNAL", "Costs", "Realised"):
        assert f"<h3" in sec and h in sec
    for tid in ("activity", "fills", "transfers", "unmatched", "disposals"):
        assert f'id="tt-{tid}"' in sec
    # filter markup: controls hidden until the script runs, filterable columns declared
    assert 'class="flt" hidden' in sec
    for col in ("Venue", "Network", "Type", "Subtype", "Assets"):
        assert re.search(rf'<th scope="col" data-f="sel">{col}</th>', sec)
    assert 'data-f="date">Time</th>' in sec and 'data-f="txt">Tx / order</th>' in sec
    # readable without JavaScript: the rows are real table rows
    act = sec[sec.index('id="tt-activity"'):sec.index('id="tt-fills"')]
    assert act.count("<tr>") > 40
    assert "PARTIAL_HISTORY" in sec and "ANALYTICS_BASIS" in sec and "INFERRED" in sec
    p = _Balance()
    p.feed(out)
    assert p.errors == [] and p.stack == []


def test_sample_internal_pair_is_one_line_and_unmatched_listed():
    sec = _trades_html(render_dashboard(sample_model("full"), sample_trades_view()))
    tr = sec[sec.index('id="tt-transfers"'):sec.index('id="unmatched-internal"')]
    assert tr.count("<td>internal</td>") + tr.count("chip-accent") >= 3
    un = sec[sec.index('id="tt-unmatched"'):]
    assert "UNMATCHED_INTERNAL" in un


def test_script_is_inline_hash_pinned_and_offline():
    out = render_dashboard(sample_model("full"), sample_trades_view())
    assert f"script-src '{JS_HASH}'" in out
    assert out.count("<script>") == 1 and f"<script>{JS}</script>" in out
    assert "default-src 'none'" in out
    for bad in ("http://", "https://", "fetch(", "XMLHttpRequest", "import(", "eval(", "WebSocket", "sendBeacon",
                "<link", "<img", "<iframe", "@import", "url("):
        assert bad not in out, bad
    assert not re.search(r"\son[a-z]+\s*=", out) and not re.search(r"\ssrc\s*=", out)


def test_no_ledger_shows_empty_state_without_script():
    for tv in (None, empty_trades_view()):
        out = render_dashboard(sample_model("full"), tv)
        assert 'id="sec-trades"' in out and EMPTY_TRADES_MESSAGE in out
        assert "<script" not in out and "script-src" not in out
        assert "no scripts, no network access" in out
    assert out == render_dashboard(sample_model("full"), None)


# ------------------------------------------------------------------ A15
def test_a15_fifty_thousand_events_render_fast_and_small():
    ledger = synthetic_ledger(50_000)
    t = time.perf_counter()
    view = _view(ledger)
    out = _render(view)
    elapsed = time.perf_counter() - t
    assert elapsed < 10, f"{elapsed:.1f}s"
    assert len(out.encode("utf-8")) < 10 * 1024 * 1024, len(out)
    assert view.activity_total == 50_000 + 10_000          # withdrawal groups plus their wallet-side groups
    assert len(view.activity) == 5000 and len(view.fills) == 5000
    sec = _trades_html(out)
    assert "Showing the newest 5,000 of 60,000 rows; 55,000 older rows are not embedded" in sec
    assert "/data/reports/trades_*.csv" in sec
    assert sec.count("<tr>") > 10_000 and 'data-f="sel"' in sec and "<script>" in out
    # aggregates cover everything, not only the embedded rows
    assert sum(t.fills for t in view.fill_totals) == view.fills_total == 20_000
    assert len(view.transfers) == 5000 and view.transfers_total == 10_000


def test_embed_cap_message_and_zero_cap():
    ledger = synthetic_ledger(100)
    view = _view(ledger, embed=7)
    sec = _trades_html(_render(view))
    assert len(view.activity) == 7 and view.activity_total == 120
    assert "Showing the newest 7 of 120 rows; 113 older rows are not embedded" in sec
    assert "Full table (CSV and Parquet): /data/reports/trades_*.csv" in sec
    assert "All 3 rows are embedded" not in sec
    newest = max(r.ts_ms for r in view.activity)
    assert newest == max(r.ts_ms for r in derive(ledger, [], _price).activity)
    # a table that fits says so
    small = _trades_html(_render(_view(synthetic_ledger(5))))
    assert "rows are embedded" in small and "older row" not in small


# ------------------------------------------------------------------ masking and escaping
def test_addresses_and_hashes_masked_by_default():
    h = "0x" + "ab" * 32
    addr = "0x" + "cd" * 20
    ledger = [make_leg("w", T0, "binance", "binance:spot", "USDT", "-5", "withdrawal", "onchain", "principal", tx=h,
                       counterparty=addr),
              make_leg("t", T0 + 1, "web3", WALLET, "ETH", "1", "transfer", "native", "principal", network="ethereum",
                       tx="0x" + "ef" * 32, labels=(f"note {addr}",))]
    masked = _render(_view(ledger, mask=True))
    assert h not in masked and addr not in masked and "ef" * 32 not in masked
    assert h[:6] + "…" + h[-4:] in masked
    full = _render(_view(ledger, mask=False))
    assert h in full and "ef" * 32 in full


def test_hostile_asset_and_labels_are_escaped():
    evil = '<img src=x onerror=alert(1)>'
    ledger = [make_leg("g", T0, "binance", "binance:spot", evil, "5", "trade", "spot", "principal", order=evil,
                       symbol=evil, labels=(evil,)),
              make_leg("g", T0, "binance", "binance:spot", "USDT", "-5", "trade", "spot", "counter", idx=1),
              make_leg("w", T0, "web3", WALLET, evil, "-1", "withdrawal", "onchain", "principal", tx=evil, network=evil)]
    out = _render(_view(ledger))
    sec = _trades_html(out)
    body = sec.replace(f"<script>{JS}</script>", "")
    assert "<img" not in out and "&lt;img src=x onerror=alert(1)&gt;" in sec
    assert not re.search(r"<[^>]*\sonerror\s*=", out)
    assert "<" not in re.sub(r"<[a-zA-Z/!][^>]*>", "", body)
    p = _Balance()
    p.feed(out)
    assert p.errors == [] and p.stack == []


# ------------------------------------------------------------------ exports and data-root path
def test_write_exports_full_tables_csv_and_parquet(tmp_path):
    import csv

    import polars as pl
    d = derive(synthetic_ledger(60), [], _price)
    files = write_exports(d, tmp_path)
    names = {f.name for f in files}
    assert {"trades_activity.csv", "trades_activity.parquet", "trades_fills.csv", "trades_costs.csv",
            "trades_realized.csv", "trades_transfers.csv"} <= names
    with open(tmp_path / "trades_activity.csv", newline="") as fh:
        rows = list(csv.DictReader(fh))
    assert len(rows) == len(d.activity) == 72              # 60 groups + 12 wallet-side groups, uncapped
    assert rows[0]["event_group_id"] == d.activity[0].event_group_id
    assert pl.read_parquet(tmp_path / "trades_fills.parquet").height == len(d.fills)
    assert all((tmp_path / n).stat().st_mode & 0o777 == 0o600 for n in names)
    # full values in local files: tx hashes are not masked there
    assert any(len(r["tx_hash"]) == 66 for r in rows if r["tx_hash"])


def test_build_for_paths_reads_ledger_table_and_respects_config(tmp_path):
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))
    from a_helpers import make_cfg, make_paths

    from portfolio import tables
    from portfolio.trades import build_for_paths
    paths = make_paths(tmp_path)
    cfg = make_cfg()
    view, derived = build_for_paths(cfg, paths)
    assert not view.has_data and derived is None                          # no ledger table: empty state
    tables.write_table(paths.normalized, "ledger", synthetic_ledger(40))
    paths.config_file.write_text("schema_version = 1\n[trades]\nactivity_embed_rows = 5\n")
    view, derived = build_for_paths(cfg, paths)
    assert view.has_data and len(view.activity) == 5 and view.activity_total == len(derived.activity) > 5
    assert view.csv_hint.endswith("trades_*.csv") and view.masked is True


# ------------------------------------------------------------------ config
def test_trades_settings_defaults_and_validation(tmp_path):
    assert parse_trades_settings("") == TradesSettings() and TradesSettings().activity_embed_rows == 5000
    s = parse_trades_settings("[trades]\nactivity_embed_rows = 12\npage_size = 10\n")
    assert (s.activity_embed_rows, s.page_size) == (12, 10)
    for bad in ("activity_embed_rows = -1", "page_size = 0", "bogus = 1", 'activity_embed_rows = "x"'):
        with pytest.raises(ConfigError):
            parse_trades_settings(f"[trades]\n{bad}\n")
    cfg = parse_config("schema_version = 1\n[trades]\nactivity_embed_rows = 3\n")        # accepted by the main parser
    assert cfg.schema_version == 1
    with pytest.raises(ConfigError):
        parse_config("schema_version = 1\n[trades]\nbogus = 1\n")
    from types import SimpleNamespace
    assert load_trades_settings(SimpleNamespace(config_file=tmp_path / "missing.toml")) == TradesSettings()
