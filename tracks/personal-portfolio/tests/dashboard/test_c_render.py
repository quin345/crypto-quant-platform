import dataclasses
import re
from html.parser import HTMLParser

import pytest

from portfolio.dashboard.render import SAMPLE_BANNER, render_dashboard
from portfolio.dashboard.sample import sample_model
from portfolio.types import HoldingView

SECTION_IDS = ["sec-overview", "sec-allocation", "sec-holdings", "sec-lp", "sec-income", "sec-flows", "sec-idle",
               "sec-performance", "sec-risk", "sec-quality"]
FORBIDDEN = [r"<script", r"\son[a-z]+\s*=", r"http://", r"https://", r"\ssrc\s*=", r"<link", r"<img", r"<iframe",
             r"@import", r"url\("]
VOID = {"meta", "br", "hr", "input", "link", "img", "col", "wbr"}


class _Balance(HTMLParser):
    def __init__(self):
        super().__init__()
        self.stack, self.errors = [], []

    def handle_starttag(self, tag, attrs):
        if tag not in VOID:
            self.stack.append(tag)

    def handle_endtag(self, tag):
        if not self.stack or self.stack[-1] != tag:
            self.errors.append((tag, self.stack[-3:]))
        else:
            self.stack.pop()


@pytest.mark.parametrize("variant", ["full", "empty"])
def test_renders_all_sections(variant):
    out = render_dashboard(sample_model(variant))
    assert out.startswith("<!DOCTYPE html>")
    for sid in SECTION_IDS:
        assert f'id="{sid}"' in out
        assert f'href="#{sid}"' in out
    assert "SAMPLE DATA" in out
    assert SAMPLE_BANNER in out
    assert "<title>Portfolio Dashboard (SAMPLE DATA)</title>" in out
    assert out.index(SAMPLE_BANNER) < out.index("<header")


def test_empty_variant_texts():
    out = render_dashboard(sample_model("empty"))
    assert "Insufficient history: 0 snapshot" in out
    assert "No LP positions found for the configured position managers." in out


@pytest.mark.parametrize("variant", ["full", "empty"])
def test_forbidden_content_absent(variant):
    out = render_dashboard(sample_model(variant))
    for pat in FORBIDDEN:
        assert not re.search(pat, out, re.IGNORECASE), pat


def test_head_rules():
    out = render_dashboard(sample_model("full"))
    assert ('<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; '
            'style-src \'unsafe-inline\'; img-src data:">') in out
    assert '<meta name="referrer" content="no-referrer">' in out
    assert '<meta name="robots" content="noindex,nofollow">' in out
    assert '<meta name="viewport"' in out and '<html lang="en">' in out
    assert out.count("<style>") == 1


def test_markup_balanced():
    for v in ("full", "empty"):
        p = _Balance()
        p.feed(render_dashboard(sample_model(v)))
        assert p.errors == [] and p.stack == []


def test_theme_tokens_and_dark_media():
    out = render_dashboard(sample_model("full"))
    assert "@media (prefers-color-scheme: dark)" in out
    light, dark = out.split("@media (prefers-color-scheme: dark)")[:2]
    for token in ("--bg", "--surface", "--ink", "--accent", "--good", "--warn", "--crit", "--c0", "--c9"):
        assert token + ":" in light and token + ":" in dark
    assert "background:var(--bg)" in out


def test_deterministic():
    m = sample_model("full")
    assert render_dashboard(m) == render_dashboard(sample_model("full")) == render_dashboard(m)


def test_unpriced_never_valued():
    out = render_dashboard(sample_model("full"))
    m = sample_model("full")
    start = out.index('id="unpriced-holdings"')
    end = out.index('id="sec-lp"')
    block = out[start:end]
    assert "XSTK" in block and "3.25" in block and "1,250,000" in block
    assert "$" not in block
    assert sum(h.value_usd or 0 for h in m.holdings.priced) == pytest.approx(m.header.nav_usd)
    assert all(h.value_usd is None for h in m.holdings.unpriced)


def test_escaping_everywhere():
    evil = "<img src=x onerror=alert(1)>"
    m = sample_model("full")
    p0 = m.holdings.priced[0]
    priced = (dataclasses.replace(p0, asset=evil, wallet_display=evil, labels=(evil,)),) + m.holdings.priced[1:]
    unpriced = (dataclasses.replace(m.holdings.unpriced[0], asset=evil),)
    lp = dataclasses.replace(m.lps[0], pair=evil, symbol0=evil, token_id=evil)
    alloc = dataclasses.replace(
        m.allocation, by_asset=(dataclasses.replace(m.allocation.by_asset[0], label=evil),) + m.allocation.by_asset[1:])
    header = dataclasses.replace(m.header, title=evil, run_id=evil)
    warn = dataclasses.replace(m.warnings[0], title=evil, detail=evil, subject=evil)
    perf = dataclasses.replace(m.performance, nav_points=(
        dataclasses.replace(m.performance.nav_points[0], perimeter=evil),) + m.performance.nav_points[1:])
    model = dataclasses.replace(
        m, header=header, allocation=alloc, holdings=dataclasses.replace(m.holdings, priced=priced, unpriced=unpriced),
        lps=(lp,) + m.lps[1:], warnings=(warn,) + m.warnings[1:], performance=perf)
    out = render_dashboard(model)
    assert "<img" not in out
    assert "<" not in re.sub(r"<[a-zA-Z/!][^>]*>", "", out)  # no stray angle brackets in text
    assert "&lt;img src=x onerror=alert(1)&gt;" in out
    assert not re.search(r"<[^>]*\sonerror\s*=", out)


def test_partial_and_estimate_chips():
    out = render_dashboard(sample_model("full"))
    for text in ("PARTIAL", "OUT OF RANGE", "IN RANGE", "ESTIMATE", "UNPRICED", "STALE", "FEES_LOWER_BOUND"):
        assert text in out


def test_twr_reason_shown_for_non_computed():
    out = render_dashboard(sample_model("full"))
    assert "ONCHAIN_FLOWS_NOT_COLLECTED" in out
    assert "Insufficient history" not in out


def test_long_table_collapses_into_details():
    m = sample_model("full")
    h = m.holdings.priced[0]
    many = tuple(dataclasses.replace(h, asset=f"T{i:03d}") for i in range(40))
    out = render_dashboard(dataclasses.replace(m, holdings=dataclasses.replace(m.holdings, priced=many)))
    assert "Show 15 more rows" in out
    assert "T024" in out and "T039" in out


def test_unmasked_notice():
    m = sample_model("full")
    out = render_dashboard(dataclasses.replace(m, header=dataclasses.replace(m.header, masked=False)))
    assert "shown in full" in out


def test_sample_types_complete():
    m = sample_model("full")
    assert m.header.is_sample and m.holdings.priced and m.holdings.unpriced and m.perps and len(m.lps) == 2
    assert any(lp.in_range is False and "FEES_LOWER_BOUND" in lp.labels for lp in m.lps)
    assert any(lp.in_range for lp in m.lps)
    assert len(m.performance.nav_points) == 12 and sum(not p.complete for p in m.performance.nav_points) == 3
    assert {t.perimeter: t.reason for t in m.performance.twr}["web3"] == "ONCHAIN_FLOWS_NOT_COLLECTED"
    assert any(c.status == "error" for c in m.quality.coverage) and any(c.gaps for c in m.quality.coverage)
    assert len(m.quality.assumptions) == 9
    assert isinstance(m.holdings.priced[0], HoldingView)
    e = sample_model("empty")
    assert e.header.nav_usd is None and e.performance.insufficient_history and not e.holdings.priced
    with pytest.raises(ValueError):
        sample_model("nope")


def _section(out: str, sid: str) -> str:
    return re.search(rf'<section id="{sid}".*?</section>', out, re.S).group(0)


def test_lp_prices_are_ratios_without_currency_symbol():
    m = sample_model("full")
    lp = dataclasses.replace(m.lps[0], price_lower=0.17378915, price_upper=0.28940216, price_current_info=0.2,
                             price_unit="WBNB per ANTB")
    sec = _section(render_dashboard(dataclasses.replace(m, lps=(lp,) + m.lps[1:])), "sec-lp")
    assert "0.17378915 – 0.28940216" in sec and "WBNB per ANTB" in sec
    assert "$0.17" not in sec and "$0.28" not in sec and "$0.2<" not in sec


def test_lp_single_wallet_drops_wallet_column_and_amounts_one_line_per_token():
    m = sample_model("full")
    w = m.lps[0].wallet_display
    lps = tuple(dataclasses.replace(x, wallet_display=w) for x in m.lps)
    sec = _section(render_dashboard(dataclasses.replace(m, lps=lps)), "sec-lp")
    assert '<th scope="col">Wallet</th>' not in sec and f"Wallet: {w}" in sec
    # mixed wallets keep the column
    sec2 = _section(render_dashboard(dataclasses.replace(
        m, lps=(lps[0], dataclasses.replace(lps[1], wallet_display="other")))), "sec-lp")
    assert '<th scope="col">Wallet</th>' in sec2
    assert '<div class="tw"' in sec and 'overflow-x:auto' in render_dashboard(m)   # narrow screens still scroll


def test_idle_forgone_not_available_when_no_rate():
    m = sample_model("full")
    rows = tuple(dataclasses.replace(r, apr=None, est_annual_usd=None, est_monthly_usd=None, rate_source="none")
                 for r in m.idle.rows)
    idle = dataclasses.replace(m.idle, rows=rows, total_est_annual_usd=None)
    sec = _section(render_dashboard(dataclasses.replace(m, idle=idle)), "sec-idle")
    assert "not available — no reference rate collected" in sec
    assert "yield forgone: <strong>$0.00" not in sec
    assert "ESTIMATE" not in sec.split("yield forgone")[1]


def test_idle_forgone_partial_rows_reports_exclusions():
    m = sample_model("full")
    r0 = m.idle.rows[0]
    rows = (r0, dataclasses.replace(r0, apr=None, est_annual_usd=None, est_monthly_usd=None, rate_source="none"))
    idle = dataclasses.replace(m.idle, rows=rows, total_est_annual_usd=r0.est_annual_usd)
    tail = _section(render_dashboard(dataclasses.replace(m, idle=idle)), "sec-idle").split("yield forgone")[1]
    assert "1 row excluded" in tail and "ESTIMATE" in tail


def test_custody_share_na_when_binance_not_collected_but_zero_kept():
    m = sample_model("full")
    na = _section(render_dashboard(dataclasses.replace(
        m, allocation=dataclasses.replace(m.allocation, custody_share=None))), "sec-allocation")
    assert "n/a (Binance not collected)" in na and "0.00%" not in na.split("custody share")[1]
    zero = _section(render_dashboard(dataclasses.replace(
        m, allocation=dataclasses.replace(m.allocation, custody_share=0.0))), "sec-allocation")
    assert "custody share of priced NAV: <strong>0.00%" in zero


def test_normalizer_version_footer():
    m = sample_model("full")
    q = dataclasses.replace(m.quality, normalizer_version="0.1.0")
    assert "Normalizer 0.1.0 · contract" in render_dashboard(dataclasses.replace(m, quality=q))
    q = dataclasses.replace(m.quality, normalizer_version=None)
    assert "Normalizer — · contract" in render_dashboard(dataclasses.replace(m, quality=q))
