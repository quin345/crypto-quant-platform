"""DashboardModel -> one self-contained HTML document (SPEC-002 section 5.15).

Pure: no clock, no randomness, no I/O. Formatting and chart-shaping only; no metrics are
computed here. Every model string passes through html.escape(quote=True); pre-built markup
is carried in `Raw` so it cannot be confused with model text.
"""
from __future__ import annotations

import html
import re
from decimal import Decimal
from typing import TYPE_CHECKING, Iterable, Sequence

from portfolio.dashboard import fmt, svg
from portfolio.dashboard.style import CSS
from portfolio.dashboard.trades_js import JS, JS_HASH, TRADES_CSS
from portfolio.types import (
    AllocationSlice, CoverageView, DashboardModel, GapView, HoldingView, LpView,
)

if TYPE_CHECKING:  # the Trades view is additive and optional; no import cost for plain renders
    from portfolio.model import TradesView

CSP = "default-src 'none'; style-src 'unsafe-inline'; img-src data:"
SAMPLE_BANNER = "SAMPLE DATA — synthetic numbers, not a real portfolio"
DASH = fmt.DASH
ROW_LIMIT = 25
EMPTY_TRADES_MESSAGE = ("No trades or transactions ledger found. Run `collect` and `build` with the history "
                        "collectors enabled; until then this section stays empty.")

SECTIONS = (
    ("sec-overview", "Overview"),
    ("sec-allocation", "Allocation"),
    ("sec-holdings", "Holdings"),
    ("sec-lp", "Liquidity positions"),
    ("sec-income", "Income and costs"),
    ("sec-flows", "Flows"),
    ("sec-trades", "Trades and transactions"),
    ("sec-idle", "Idle capital"),
    ("sec-performance", "Performance"),
    ("sec-risk", "Risk and warnings"),
    ("sec-quality", "Data quality"),
)


class Raw(str):
    """Trusted markup built in this module. Model strings are never wrapped in Raw unescaped."""


def e(s: object) -> str:
    return html.escape(str(s), quote=True)


def _cell(c: object) -> str:
    return str(c) if isinstance(c, Raw) else e(c)


def chip(text: str, kind: str = "neutral") -> Raw:
    k = re.sub(r"[^a-z]", "", kind)
    return Raw(f'<span class="chip chip-{k}">{e(text)}</span>')


def label_chips(labels: Iterable[str], skip: Iterable[str] = ()) -> Raw:
    skip_set = set(skip)
    out = []
    for lab in labels:
        if lab in skip_set:
            continue
        cls = re.sub(r"[^A-Za-z0-9_]", "", lab)
        out.append(f'<span class="lbl lbl-{cls}">{e(lab)}</span>')
    return Raw("".join(out))


def _slug(s: str) -> str:
    return re.sub(r"[^a-z]", "", s)


def swatch(i: int) -> Raw:
    return Raw(f'<span class="sw c{i % 10}" aria-hidden="true"></span>')


def table(headers: Sequence[str], rows: Sequence[Sequence[object]], *, num: Iterable[int] = (),
          caption: str = "", nowrap: Iterable[int] = (), limit: int = ROW_LIMIT) -> str:
    """Table in a scroll container; rows beyond `limit` go into a <details> with the same header."""
    numset, nwset = set(num), set(nowrap)

    def one(rs: Sequence[Sequence[object]], cap: str) -> str:
        head = "".join(
            '<th scope="col"' + (' class="n"' if i in numset else "") + f">{e(h)}</th>"
            for i, h in enumerate(headers))
        body = []
        for r in rs:
            tds = []
            for i, c in enumerate(r):
                cls = "n" if i in numset else ("nw" if i in nwset else "")
                attr = f' class="{cls}"' if cls else ""
                tds.append(f"<td{attr}>{_cell(c)}</td>")
            body.append("<tr>" + "".join(tds) + "</tr>")
        cap_html = f"<caption>{e(cap)}</caption>" if cap else ""
        label = e(cap or "table")
        return (f'<div class="tw" tabindex="0" role="region" aria-label="{label}"><table>{cap_html}'
                f"<thead><tr>{head}</tr></thead><tbody>{''.join(body)}</tbody></table></div>")

    if len(rows) <= limit:
        return one(rows, caption)
    rest = len(rows) - limit
    return (one(rows[:limit], caption)
            + f"<details><summary>Show {rest} more row{'s' if rest != 1 else ''}</summary>"
            + one(rows[limit:], "") + "</details>")


def empty(msg: str) -> str:
    return f'<p class="empty">{e(msg)}</p>'


def notes(items: Sequence[str]) -> str:
    return "".join(f'<p class="note">{e(n)}</p>' for n in items)


def section(sid: str, title: str, body: str) -> str:
    n = [s for s, _ in SECTIONS].index(sid) + 1
    return (f'<section id="{sid}" aria-labelledby="{sid}-h"><h2 id="{sid}-h"><span class="sn">{n:02d}</span>'
            f"{e(title)}</h2>{body}</section>")


def tile(key: str, value: object, sub: object = "") -> str:
    sub_html = f'<div class="s">{_cell(sub)}</div>' if sub != "" else ""
    return f'<div class="tile"><div class="k">{e(key)}</div><div class="v">{_cell(value)}</div>{sub_html}</div>'


def signed_cls(v: float | None) -> str:
    if v is None or v == 0:
        return ""
    return "pos" if v > 0 else "negv"


# ------------------------------------------------------------------ sections
def _overview(m: DashboardModel) -> str:
    h = m.header
    nav_val = Raw(e(fmt.usd(h.nav_usd)) + ("" if h.nav_usd is None or h.nav_complete
                                           else " " + chip("PARTIAL", "warn")))
    nav_sub = ("No snapshot yet" if h.nav_usd is None else
               f"Priced holdings only; {h.unpriced_count} unpriced excluded")
    wc = h.warning_counts
    n_crit, n_warn, n_info = wc.get("critical", 0), wc.get("warn", 0), wc.get("info", 0)
    warn_val = Raw('<a href="#sec-risk">'
                   + str(chip(f"{n_crit} critical", "crit" if n_crit else "neutral"))
                   + str(chip(f"{n_warn} warn", "warn" if n_warn else "neutral"))
                   + str(chip(f"{n_info} info")) + "</a>")
    tiles = (
        tile("Net asset value", nav_val, nav_sub)
        + tile("Holdings", f"{h.priced_count} / {h.unpriced_count}", "priced / unpriced")
        + tile("As of", fmt.ts(h.as_of_ms), f"Run {h.run_id}" if h.run_id else "No run recorded")
        + tile("Warnings", warn_val, "see Risk and warnings")
    )
    meta = (f'<p class="small muted">Generated {e(fmt.ts(h.generated_ms))} · '
            f"contract {e(h.contract_version)}</p>")
    if h.freshness:
        fr_rows = []
        for f in h.freshness:
            status_kind = {"ok": "good", "error": "crit"}.get(f.status, "neutral")
            st = Raw(str(chip(f.status.replace("_", " "), status_kind)) + (str(chip("STALE", "warn")) if f.stale else ""))
            fr_rows.append([f.source, fmt.ts(f.last_success_ms), fmt.age(f.age_hours), st])
        fresh = "<h3>Data freshness</h3>" + table(
            ["Source", "Last success", "Age", "Status"], fr_rows, num=[2], caption="Freshness per source group",
            nowrap=[1])
    else:
        fresh = "<h3>Data freshness</h3>" + empty("No freshness information recorded.")
    mask = ("Addresses and transaction hashes are masked in this report." if h.masked else
            "Addresses and transaction hashes are shown in full. Do not share this file.")
    kind = "" if h.masked else " warn"
    return section("sec-overview", "Overview", f'<div class="tiles">{tiles}</div>{meta}{fresh}'
                   f'<p class="note{kind}">{e(mask)}</p>')


def _slice_table(slices: Sequence[AllocationSlice], name: str) -> str:
    rows = [[swatch(i), s.label, fmt.usd(s.value_usd), fmt.pct(s.share)] for i, s in enumerate(slices)]
    return table(["", name, "Value", "Share"], rows, num=[2, 3], caption=f"Allocation by {name.lower()}")


def _allocation(m: DashboardModel) -> str:
    a = m.allocation
    if not (a.by_class or a.by_location or a.by_asset):
        body = empty("No priced holdings to allocate.")
    else:
        cls_blk = (f"<div><h3>By class</h3>"
                   f'<div class="chartbox">{svg.donut([(s.label, s.value_usd) for s in a.by_class], title="Allocation by class")}</div>'
                   f"{_slice_table(a.by_class, 'Class')}"
                   + ('<p class="small muted">Slices with value of zero or less are not drawn in the ring; see table.</p>'
                      if any(s.value_usd <= 0 for s in a.by_class) else "") + "</div>")
        loc_blk = (f"<div><h3>By location</h3>"
                   f'<div class="chartbox">{svg.hbar([(s.label, s.value_usd) for s in a.by_location], title="Allocation by location", width=440)}</div>'
                   f"{_slice_table(a.by_location, 'Location')}</div>")
        ast_blk = (f"<div><h3>By asset</h3>"
                   f'<div class="chartbox">{svg.hbar([(s.label, s.value_usd) for s in a.by_asset], title="Allocation by asset", width=440)}</div>'
                   f"{_slice_table(a.by_asset, 'Asset')}</div>")
        body = f'<div class="grid2">{cls_blk}{loc_blk}{ast_blk}</div>'
    extra = ""
    if a.custody_share is not None:
        extra += f'<p>Binance custody share of priced NAV: <strong>{e(fmt.pct(a.custody_share))}</strong></p>'
    elif a.by_class or a.by_location or a.by_asset:
        extra += '<p>Binance custody share of priced NAV: <strong>n/a (Binance not collected)</strong></p>'
    if a.unpriced_count:
        extra += (f'<p class="note warn">{a.unpriced_count} unpriced holding{"s" if a.unpriced_count != 1 else ""} '
                  "excluded from every figure on this page; they are listed with quantities under Holdings.</p>")
    return section("sec-allocation", "Allocation", body + extra)


def _holding_rows(hs: Sequence[HoldingView]) -> list[list[object]]:
    return [[x.location, x.wallet_display or x.account, x.asset, x.asset_kind, fmt.qty(x.quantity),
             fmt.price(x.price_usd), fmt.usd(x.value_usd), fmt.pct(x.share), x.price_source,
             label_chips(x.labels)] for x in hs]


def _holdings(m: DashboardModel) -> str:
    hv = m.holdings
    parts = ["<h3>Priced holdings</h3>"]
    if hv.priced:
        parts.append(table(["Location", "Wallet", "Asset", "Kind", "Qty", "Price", "Value", "Share", "Source", "Labels"],
                           _holding_rows(hv.priced), num=[4, 5, 6, 7], caption="Priced holdings, largest first",
                           nowrap=[0]))
    else:
        parts.append(empty("No priced holdings."))
    if hv.dust_hidden_count:
        parts.append(f'<p class="small muted">{hv.dust_hidden_count} dust holding'
                     f'{"s" if hv.dust_hidden_count != 1 else ""} hidden, combined {e(fmt.usd(hv.dust_hidden_value_usd))} '
                     "(included in NAV).</p>")
    parts.append("<h3>Open futures</h3>")
    if m.perps:
        rows = [[p.symbol, p.side, fmt.qty(p.position_amt), fmt.price(p.entry_price), fmt.price(p.mark_price),
                 fmt.usd(p.notional_usd), Raw(f'<span class="{signed_cls(p.unrealized_pnl_usd)}">{e(fmt.usd(p.unrealized_pnl_usd))}</span>'),
                 DASH if p.leverage is None else f"{p.leverage:g}x", fmt.price(p.liquidation_price)] for p in m.perps]
        parts.append(table(["Symbol", "Side", "Position", "Entry", "Mark", "Notional", "Unrealized PnL", "Leverage",
                            "Liquidation"], rows, num=[2, 3, 4, 5, 6, 7, 8], caption="Open USD-M futures positions"))
    else:
        parts.append(empty("No open futures positions."))
    parts.append('<h3 id="unpriced-holdings">Unpriced holdings</h3>')
    if hv.unpriced:
        parts.append('<p class="small muted">Quantities only. These holdings are excluded from NAV, allocation and every '
                     "total, and are never shown as zero value.</p>")
        rows = [[x.location, x.wallet_display or x.account, x.asset, x.asset_kind, fmt.qty(x.quantity),
                 Raw(str(chip("UNPRICED", "warn")) + str(label_chips(x.labels, skip=["UNPRICED"])))] for x in hv.unpriced]
        parts.append(table(["Location", "Wallet", "Asset", "Kind", "Quantity", "Labels"], rows, num=[4],
                           caption="Unpriced holdings (quantity only)", nowrap=[0]))
    else:
        parts.append(empty("No unpriced holdings."))
    return section("sec-holdings", "Holdings", "".join(parts))


def _lp_row(lp: LpView, with_wallet: bool = True) -> list[object]:
    if lp.in_range is True:
        status: Raw = chip("IN RANGE", "good")
    elif lp.in_range is False:
        status = chip("OUT OF RANGE", "warn")
    else:
        status = chip("RANGE UNKNOWN")
    rng = Raw(f"{e(fmt.ratio(lp.price_lower))} – {e(fmt.ratio(lp.price_upper))}"
              f'<br><span class="muted">{e(lp.price_unit)}</span>')
    amounts = Raw(f"{e(fmt.qty(lp.amount0))} {e(lp.symbol0)}<br>{e(fmt.qty(lp.amount1))} {e(lp.symbol1)}")
    fees = Raw(f"{e(fmt.qty(lp.fees0))} {e(lp.symbol0)}<br>{e(fmt.qty(lp.fees1))} {e(lp.symbol1)}<br>"
               f"{e(fmt.usd(lp.fees_value_usd))}<br>"
               f'<span class="muted">{e(lp.fees_method)}</span>')
    first = [Raw(f"{e(lp.pair)}<br>" + f'<span class="muted">fee {lp.fee_tier_pct:g}%</span>'),
             Raw(f"{e(lp.protocol)}<br>" + f'<span class="muted">{e(lp.network)}</span>')]
    if with_wallet:
        first.append(lp.wallet_display)
    return first + ["#" + lp.token_id, rng, fmt.ratio(lp.price_current_info), status, amounts,
                    fmt.usd(lp.value_usd), fees, label_chips(lp.labels, skip=["OUT_OF_RANGE"])]


def _lp(m: DashboardModel) -> str:
    if not m.lps:
        return section("sec-lp", "Liquidity positions", empty("No LP positions found for the configured position managers."))
    wallets = {x.wallet_display for x in m.lps}
    single = len(wallets) == 1
    heads = ["Pair", "Protocol / network"] + ([] if single else ["Wallet"]) + [
        "Token ID", "Range", "Current (info)", "Status", "Amounts", "Value", "Uncollected fees", "Labels"]
    k = 0 if single else 1          # column shift from the optional Wallet column
    body = ""
    if single:
        (w,) = wallets
        body += f'<p class="small muted">Wallet: {e(w or DASH)}</p>'
    body += table(heads, [_lp_row(x, not single) for x in m.lps],
                  num=[4 + k, 7 + k], caption="Concentrated-liquidity positions",
                  nowrap=([0, 1, 2 + k, 3 + k, 6 + k, 8 + k] + ([] if single else [2])))
    body += ('<p class="note">Current pool prices are informational only: they come from the pool itself, can be '
             "manipulated, and are never used for NAV. Value is shown only when both sides are priced from the exchange.</p>")
    body += ('<p class="note warn">Unknown tokens in pools are untrusted: do not interact with them (no approvals, '
             "swaps or links).</p>")
    return section("sec-lp", "Liquidity positions", body)


def _income(m: DashboardModel) -> str:
    inc = m.income
    parts: list[str] = []
    if inc.monthly:
        cats = sorted({b.category for b in inc.monthly})
        cell = {(b.month, b.category): b.value_usd for b in inc.monthly}
        months = list(inc.months) or sorted({b.month for b in inc.monthly})
        series = [(c, [cell.get((mo, c), 0.0) for mo in months]) for c in cats]
        parts.append("<h3>Monthly income and costs (priced, USD)</h3>")
        parts.append(f'<div class="chartbox">{svg.stacked_bars(months, series, title="Monthly income and costs by category", width=640)}</div>')
        rows = []
        for mo in months:
            vals = [cell.get((mo, c)) for c in cats]
            rows.append([mo] + [fmt.usd(v) for v in vals] + [fmt.usd(sum(v for v in vals if v is not None))])
        parts.append(table(["Month"] + [c.replace("_", " ") for c in cats] + ["Net"], rows,
                           num=range(1, len(cats) + 2), caption="Monthly values behind the chart (table equivalent)"))
    else:
        parts.append(empty("No priced income or cost entries in the lookback window."))
    if inc.totals_usd:
        trows = [[c.replace("_", " "), fmt.usd(v)] for c, v in sorted(inc.totals_usd.items())]
        parts.append(f"<h3>Totals over the last {inc.lookback_days} days</h3>"
                     + table(["Category", "Priced total"], trows, num=[1], caption="Totals by category (priced rows only)"))
    parts.append("<h3>Detail</h3>")
    if inc.rows:
        rows = [[r.month, r.category.replace("_", " "), r.asset, fmt.qty(r.quantity), fmt.usd(r.value_usd),
                 Raw(("" if r.value_usd is not None else str(chip("UNPRICED", "warn")))
                     + str(label_chips(r.labels, skip=["UNPRICED"])))] for r in inc.rows]
        parts.append(table(["Month", "Category", "Asset", "Quantity", "Value", "Labels"], rows, num=[3, 4],
                           caption="Income and cost entries"))
    else:
        parts.append(empty("No income or cost entries."))
    parts.append(notes(inc.notes))
    return section("sec-income", "Income and costs", "".join(parts))


def _flows(m: DashboardModel) -> str:
    f = m.flows
    parts = ["<h3>Monthly</h3>"]
    if f.monthly:
        rows = [[x.month, fmt.usd(x.deposits_usd), fmt.usd(x.withdrawals_usd), fmt.usd(x.net_usd),
                 x.unpriced_count or ""] for x in f.monthly]
        parts.append(table(["Month", "Deposits", "Withdrawals", "Net", "Unpriced"], rows, num=[1, 2, 3, 4],
                           caption="Priced flows by month"))
    else:
        parts.append(empty("No deposits or withdrawals in the lookback window."))
    parts.append("<h3>Detail</h3>")
    if f.rows:
        rows = [[fmt.ts(x.ts_ms), x.kind, x.asset, fmt.qty(x.quantity), fmt.usd(x.value_usd),
                 fmt.qty(x.fee_quantity), x.network or DASH, x.status, x.tx_display or DASH,
                 Raw(("" if x.value_usd is not None else str(chip("UNPRICED", "warn")))
                     + str(label_chips(x.labels, skip=["UNPRICED"])))] for x in f.rows]
        parts.append(table(["Time", "Kind", "Asset", "Quantity", "Value", "Fee", "Network", "Status", "Tx", "Labels"],
                           rows, num=[3, 4, 5], caption="Deposits and withdrawals, newest first", nowrap=[0]))
    parts.append(notes(f.notes))
    return section("sec-flows", "Flows", "".join(parts))


def _idle(m: DashboardModel) -> str:
    v = m.idle
    if not v.rows:
        return section("sec-idle", "Idle capital", empty("No idle stablecoin balances found.") + notes(v.notes))
    est = chip("ESTIMATE", "accent")
    rows = [[r.location, r.asset, fmt.qty(r.quantity), fmt.usd(r.value_usd), fmt.pct(r.apr),
             Raw(e(fmt.usd(r.est_annual_usd)) + (" " + str(est) if r.est_annual_usd is not None else "")),
             Raw(e(fmt.usd(r.est_monthly_usd)) + (" " + str(est) if r.est_monthly_usd is not None else "")),
             r.rate_source, label_chips(r.labels, skip=["ESTIMATE"])] for r in v.rows]
    body = table(["Location", "Asset", "Qty", "Value", "APR", "Annual (est.)", "Monthly (est.)", "Rate source", "Labels"],
                 rows, num=[2, 3, 4, 5, 6], caption="Idle stablecoin balances and advertised flexible rates", nowrap=[0])
    rated = sum(1 for r in v.rows if r.est_annual_usd is not None)
    missing = len(v.rows) - rated
    if v.total_est_annual_usd is None or rated == 0:
        forgone = "<strong>not available — no reference rate collected</strong>"
    else:
        forgone = f"<strong>{e(fmt.usd(v.total_est_annual_usd))}</strong> {est}"
        if missing:
            forgone += (f" (summed over {rated} rated row{'s' if rated != 1 else ''}; "
                        f"{missing} row{'s' if missing != 1 else ''} excluded: no rate)")
    body += (f'<p>Total idle: <strong>{e(fmt.usd(v.total_idle_usd))}</strong> · estimated annual yield forgone: '
             f"{forgone}</p>")
    return section("sec-idle", "Idle capital", body + notes(v.notes))


def _performance(m: DashboardModel) -> str:
    p = m.performance
    parts: list[str] = []
    if p.insufficient_history:
        parts.append(f'<p class="note warn">Insufficient history: {p.snapshot_count} snapshot'
                     f'{"" if p.snapshot_count == 1 else "s"} recorded. Returns need at least 2 complete snapshots; '
                     "run the tool again on another day.</p>")
    order: list[str] = []
    for pt in p.nav_points:
        if pt.perimeter not in order:
            order.append(pt.perimeter)
    if not p.insufficient_history:
        series = [(per, [(pt.ts_ms, pt.nav_usd, pt.complete) for pt in p.nav_points if pt.perimeter == per])
                  for per in order]
        parts.append("<h3>NAV per perimeter</h3>")
        parts.append(f'<div class="chartbox">{svg.line(series, title="NAV per perimeter over time", width=640, height=260)}</div>')
        parts.append('<p class="small muted">Hollow markers are partial snapshots (not used for returns).</p>')
    if p.nav_points:
        rows = [[fmt.ts(pt.ts_ms), pt.perimeter, fmt.usd(pt.nav_usd),
                 chip("complete", "good") if pt.complete else chip("PARTIAL", "warn"), pt.unpriced_count]
                for pt in p.nav_points]
        parts.append("<h3>NAV history</h3>" + table(["Snapshot", "Perimeter", "NAV", "State", "Unpriced"], rows,
                                                      num=[2, 4], caption="NAV history (table equivalent of the chart)",
                                                      nowrap=[0]))
    parts.append("<h3>Time-weighted return</h3>")
    if p.twr:
        rows = []
        for t in p.twr:
            val = fmt.pct(t.twr) if t.twr is not None else chip(t.reason or "n/a")
            ann = fmt.pct(t.twr_annualized) if t.twr_annualized is not None else DASH
            span = f"{fmt.date(t.start_ms)} → {fmt.date(t.end_ms)}" if t.start_ms is not None else DASH
            rows.append([t.perimeter, val, ann, span, f"{t.periods_used} / {t.periods_total}",
                         Raw((str(chip(t.reason)) if t.reason and t.twr is not None else "") + str(label_chips(t.labels)))])
        parts.append(table(["Perimeter", "TWR", "Annualized", "Period", "Sub-periods used", "Notes"], rows, num=[1, 2, 4],
                           caption="Time-weighted return per perimeter", nowrap=[3]))
    else:
        parts.append(empty("No returns computed."))
    if p.sub_periods:
        rows = [[s.perimeter, f"{fmt.date(s.start_ms)} → {fmt.date(s.end_ms)}", fmt.usd(s.nav_start), fmt.usd(s.nav_end),
                 fmt.usd(s.flow_usd), fmt.pct(s.ret), chip("included", "good") if s.included else chip("excluded", "warn"),
                 label_chips(s.labels)] for s in p.sub_periods]
        parts.append("<h3>Sub-periods</h3>" + table(["Perimeter", "Period", "NAV start", "NAV end", "Net flow", "Return",
                                                       "State", "Labels"], rows, num=[2, 3, 4, 5],
                                                      caption="Sub-periods between complete snapshots", nowrap=[1]))
    parts.append(f'<p class="note">{e(p.flow_convention)}</p>')
    return section("sec-performance", "Performance", "".join(parts))


def _risk(m: DashboardModel) -> str:
    if not m.warnings:
        return section("sec-risk", "Risk and warnings", empty("No warnings."))
    kinds = [("critical", "crit"), ("warn", "warn"), ("info", "neutral")]
    known = {k for k, _ in kinds}
    groups = [(k, c, [w for w in m.warnings if w.severity == k]) for k, c in kinds]
    other = [w for w in m.warnings if w.severity not in known]
    if other:
        groups.append(("other", "neutral", other))
    out = []
    for name, kind, ws in groups:
        if not ws:
            continue
        items = "".join(
            f'<li class="w-{_slug(w.severity)}"><div class="t">{e(w.title)}</div>'
            f'<div class="d">{e(w.detail)}</div>'
            + (f'<div class="d muted">{e(w.subject)}</div>' if w.subject else "")
            + f'<div class="d muted">{e(w.category)}</div></li>' for w in ws)
        out.append(f"<h3>{e(name)} {chip(str(len(ws)), kind)}</h3>" + '<ul class="warns">' + items + "</ul>")
    return section("sec-risk", "Risk and warnings", "".join(out))


def _gaps(gs: Sequence[GapView]) -> Raw:
    if not gs:
        return Raw("none")
    return Raw("<br>".join(f"{e(fmt.ts(g.start_ms))} → {e(fmt.ts(g.end_ms))} ({e(g.reason)})" for g in gs))


def _coverage_row(c: CoverageView) -> list[object]:
    kind = {"ok": "good", "error": "crit", "empty": "neutral"}.get(c.status, "warn")
    horizon = DASH if c.horizon_start_ms is None else f"{fmt.date(c.horizon_start_ms)} → {fmt.date(c.horizon_end_ms)}"
    return [c.source, c.endpoint, c.scope, c.kind, chip(c.status, kind), horizon, _gaps(c.gaps),
            fmt.ts(c.last_success_ms), f"{c.windows_ok}/{c.windows_empty}/{c.windows_error}/{c.windows_truncated}", c.rows]


def _quality(m: DashboardModel) -> str:
    q = m.quality
    parts = ["<h3>Coverage</h3>"]
    if q.coverage:
        parts.append(table(["Source", "Endpoint", "Scope", "Kind", "Status", "Horizon", "Gaps", "Last success",
                            "Windows ok/empty/err/trunc", "Rows"], [_coverage_row(c) for c in q.coverage], num=[8, 9],
                           caption="One row per (source, endpoint, scope), worst status in the latest run",
                           nowrap=[1, 5, 7]))
    else:
        parts.append(empty("No coverage recorded yet."))
    parts.append("<h3>Errors in latest run</h3>")
    if q.errors:
        rows = [[fmt.ts(x.ts_ms), x.source, x.endpoint, x.scope, x.message] for x in q.errors]
        parts.append(table(["Time", "Source", "Endpoint", "Scope", "Message"], rows, caption="Failed or unsupported requests",
                           nowrap=[0]))
    else:
        parts.append(empty("No errors in the latest run."))
    parts.append("<h3>Counts</h3>")
    if q.counts:
        parts.append(table(["Metric", "Value"], [[k.replace("_", " "), v] for k, v in q.counts.items()], num=[1],
                           caption="Data-quality counters"))
    else:
        parts.append(empty("No counters available."))
    parts.append("<h3>Assumptions</h3>")
    if q.assumptions:
        parts.append('<ul class="plain">' + "".join(f"<li>{e(a)}</li>" for a in q.assumptions) + "</ul>")
    else:
        parts.append(empty("No assumptions listed."))
    parts.append(f'<p class="small muted">Normalizer {e(q.normalizer_version or DASH)} · contract '
                 f"{e(m.header.contract_version)}</p>")
    return section("sec-quality", "Data quality", "".join(parts))


# ------------------------------------------------------------------ Trades and transactions (SPEC-003 section 6)
def dq(d: Decimal | None, *, sign: bool = False) -> str:
    """Exact Decimal text: no float, no exponent, no trailing zeros."""
    if d is None:
        return DASH
    s = format(d.normalize() if d != 0 else Decimal(0), "f")
    return ("+" + s) if sign and d > 0 else s


def dusd(d: Decimal | None) -> str:
    if d is None:
        return DASH
    q = d.quantize(Decimal("0.01")) if abs(d) >= 1 or d == 0 else d
    return ("-$" if d < 0 else "$") + format(abs(q), ",f")


def _flag_chips(flags: Iterable[str]) -> Raw:
    return label_chips(flags)


def dtable(tid: str, view: "TradesView", caption: str, heads: Sequence[tuple[str, str]],
           rows: Sequence[Sequence[object]], total: int) -> str:
    """Filterable, paged table. `heads` = (label, kind): kind is "" | "n" | "sel" | "date" | "txt".
    All embedded rows are in the HTML (no JavaScript needed to read them)."""
    th = "".join(
        f'<th scope="col"' + (' class="n"' if k == "n" else "")
        + (f' data-f="{k}"' if k in ("sel", "date", "txt") else "") + f">{e(h)}</th>" for h, k in heads)
    body = []
    for r in rows:
        tds = "".join(f'<td class="n">{_cell(c)}</td>' if heads[i][1] == "n" else f"<td>{_cell(c)}</td>"
                      for i, c in enumerate(r))
        body.append(f"<tr>{tds}</tr>")
    older = total - len(rows)
    if total == 0:
        note = '<p class="small muted">No rows.</p>'
    elif older > 0:
        note = (f'<p class="note warn">Showing the newest {len(rows):,} of {total:,} rows; '
                f"{older:,} older row{'s' if older != 1 else ''} are not embedded in this page. "
                f"Full table (CSV and Parquet): {e(view.csv_hint or 'not written for sample data')}.</p>")
    else:
        note = f'<p class="small muted">All {total:,} row{"s" if total != 1 else ""} are embedded.</p>'
    return (f'<div class="tt" id="tt-{tid}" data-page="{view.page_size}" data-masked="{1 if view.masked else 0}">'
            f'<div class="flt" hidden></div>'
            f'<div class="tw" tabindex="0" role="region" aria-label="{e(caption)}"><table>'
            f"<caption>{e(caption)}</caption><thead><tr>{th}</tr></thead><tbody>{''.join(body)}</tbody></table></div>"
            f'<div class="pg" hidden></div>{note}</div>')


def _legs_text(legs: Sequence[tuple[str, Decimal, str]]) -> str:
    return ", ".join(f"{dq(q, sign=True)} {a}" + (f" ({r})" if r in ("fee", "pnl", "funding", "reward") else "")
                     for a, q, r in legs)


def _txo(tx: str | None, order: str | None, match: str | None = None) -> Raw:
    parts = [e(x) for x in (tx, order) if x]
    if match:
        parts.append("match " + e(match))
    return Raw("<br>".join(parts) if parts else e(DASH))


def _completeness(v: "TradesView") -> str:
    parts = ["<h3>Completeness</h3>"]
    if v.partial_history:
        parts.append('<p class="note warn">' + str(chip("PARTIAL_HISTORY", "warn"))
                     + " The earliest history window of at least one source is missing or incomplete: "
                       "totals and realised results may omit older activity.</p>")
    if not v.completeness:
        return "".join(parts) + empty("No per-source information recorded.")
    rows = []
    for c in v.completeness:
        kind = {"ok": "good", "empty": "neutral", "no_coverage": "neutral"}.get(c.status, "warn" if c.status != "error" else "crit")
        rows.append([c.source, fmt.ts(c.first_event_ms), fmt.ts(c.last_event_ms), c.events,
                     chip(c.status.replace("_", " "), kind),
                     f"{c.windows_ok}/{c.windows_empty}/{c.windows_truncated}/{c.windows_error}/"
                     f"{c.windows_unsupported}/{c.windows_skipped}",
                     chip("PARTIAL_HISTORY", "warn") if c.partial_history else ""])
    parts.append(table(["Source", "First event", "Last event", "Event groups", "Coverage",
                        "Windows ok/empty/trunc/err/unsup/skip", "History"], rows, num=[3],
                       caption="Per source: first and last event and history-window coverage", nowrap=[1, 2]))
    return "".join(parts)


def _activity(v: "TradesView") -> str:
    rows = [[fmt.ts(r.ts_ms), r.venue, r.network or DASH, r.event_type, r.event_subtype,
             ", ".join(r.assets), Raw(f'<span class="q">{e(_legs_text(r.legs))}</span>'),
             _txo(r.tx_hash, r.order_id, r.internal_match_id), _flag_chips(r.flags)] for r in v.activity]
    heads = [("Time", "date"), ("Venue", "sel"), ("Network", "sel"), ("Type", "sel"), ("Subtype", "sel"),
             ("Assets", "sel"), ("Quantities", ""), ("Tx / order", "txt"), ("Flags", "")]
    return "<h3>Activity</h3>" + dtable("activity", v, "Activity, newest first (one line per event group)",
                                        heads, rows, v.activity_total)


def _trades_panel(v: "TradesView") -> str:
    parts = ["<h3>Trades</h3>"]
    if v.fill_totals:
        rows = [[t.symbol, t.market, t.quote_asset or DASH, t.fills, dq(t.buy_quantity), dq(t.sell_quantity), dq(t.quote_value),
                 ", ".join(f"{dq(a)} {x}" for x, a in t.fee_by_asset) or DASH] for t in v.fill_totals]
        parts.append(table(["Symbol", "Market", "Quote", "Fills", "Bought", "Sold", "Quote value", "Fees"], rows,
                           num=[3, 4, 5, 6], caption="Totals by symbol (all fills, not only the embedded rows)"))
    rows = [[fmt.ts(f.ts_ms), f.venue, f.symbol, f.side, dq(f.quantity), dq(f.price), dq(f.quote_value),
             ", ".join(f"{dq(a)} {x}" for x, a in f.fees) or DASH, _txo(None, f.order_id),
             _flag_chips(f.flags)] for f in v.fills]
    heads = [("Time", "date"), ("Venue", "sel"), ("Symbol", "sel"), ("Side", "sel"), ("Quantity", "n"),
             ("Price", "n"), ("Quote value", "n"), ("Fee", ""), ("Order", "txt"), ("Flags", "")]
    parts.append(dtable("fills", v, "Fills, newest first", heads, rows, v.fills_total))
    return "".join(parts)


def _dual(v: "TradesView") -> str:
    parts = ["<h3>Dual Investment</h3>"]
    if not v.dual_total:
        return "".join(parts) + empty("No Dual Investment positions.")
    if v.dual_totals:
        rows = [[t.invest_coin, t.positions, dq(t.invested), dq(t.active), dq(t.settled), dq(t.est_interest),
                 dq(t.realised_interest), f"{t.exercised} / {t.not_exercised}",
                 DASH if t.weighted_apr_pct is None else f"{t.weighted_apr_pct:.2f}%"] for t in v.dual_totals]
        parts.append(table(["Invest coin", "Positions", "Invested", "Active", "Settled", "Est. interest",
                            "Realised interest", "Exercised / not", "Weighted APR"], rows,
                           num=[1, 2, 3, 4, 5, 6, 7, 8],
                           caption="Totals by invest coin (all positions, amounts in that coin)"))
    yes_no = {True: "yes", False: "no", None: DASH}
    rows = [[fmt.ts(p.subscribed_ms), p.status, p.option_type or DASH, p.invest_coin, dq(p.amount),
             p.target_coin or DASH, dq(p.strike_price), DASH if p.apr_pct is None else f"{p.apr_pct:.2f}",
             DASH if p.duration_days is None else p.duration_days, dq(p.est_interest), yes_no[p.exercised],
             dq(p.settle_price), DASH if p.settle_amount is None else f"{dq(p.settle_amount)} {p.settle_asset or ''}",
             dq(p.realised_interest), fmt.ts(p.purchase_end_ms), fmt.ts(p.settle_ms), p.position_id] for p in v.dual]
    heads = [("Subscribed", "date"), ("Status", "sel"), ("Type", "sel"), ("Invest", "sel"), ("Amount", "n"),
             ("Target", "sel"), ("Strike", "n"), ("APR %", "n"), ("Days", "n"), ("Est. interest", "n"),
             ("Exercised", "sel"), ("Settle price", "n"), ("Settled as", ""), ("Realised interest", "n"),
             ("Purchase end", ""), ("Settles", ""), ("Id", "txt")]
    parts.append(dtable("dual", v, "Dual Investment positions, active first", heads, rows, v.dual_total))
    parts.append('<p class="small muted">Estimated interest is amount x APR x days / 365. Realised interest is the '
                 "settled amount minus the invested amount, for positions paid back in the invest coin. An exercised "
                 "position is paid in the target coin, so it has no realised interest here.</p>")
    return "".join(parts)


def _transfer_row(t) -> list[object]:
    kind = chip("internal", "accent") if t.kind == "internal" else t.kind.replace("_", " ")
    return [fmt.ts(t.ts_ms), kind, t.asset, t.from_place or DASH, t.to_place or DASH, dq(t.amount_out),
            dq(t.amount_in), t.network or DASH, _txo(t.tx_hash, None, t.internal_match_id),
            Raw(str(_flag_chips(((t.method,) if t.method == "TIME_AMOUNT" else ()) + tuple(t.flags))))]


def _transfers(v: "TradesView") -> str:
    heads = [("Time", "date"), ("Kind", "sel"), ("Asset", "sel"), ("From", ""), ("To", ""), ("Out", "n"),
             ("In", "n"), ("Network", "sel"), ("Tx / match", "txt"), ("Flags", "")]
    out = ["<h3>Transfers</h3>",
           '<p class="small muted">An internal pair (for example a Binance withdrawal and the wallet deposit '
           "with the same transaction hash) is one line with both ends.</p>",
           dtable("transfers", v, "Deposits, withdrawals, on-chain in and out; internal pairs as one line, newest first",
                  heads, [_transfer_row(t) for t in v.transfers], v.transfers_total),
           '<h3 id="unmatched-internal">UNMATCHED_INTERNAL</h3>']
    if v.unmatched_total:
        out.append(dtable("unmatched", v, "Movements without a partner on the other side",
                          heads, [_transfer_row(t) for t in v.unmatched], v.unmatched_total))
    else:
        out.append(empty("No unmatched movements."))
    return "".join(out)


def _costs(v: "TradesView") -> str:
    parts = ["<h3>Costs</h3>"]
    if not v.costs:
        return "".join(parts) + empty("No fee or gas legs in the ledger.")
    rows = [[c.month, c.venue, c.asset, c.category.replace("_", " "), dq(c.amount), dusd(c.usd), c.count,
             c.unpriced_count or ""] for c in v.costs]
    parts.append(table(["Month", "Venue", "Asset", "Category", "Amount", "USD (priced)", "Legs", "Unpriced"], rows,
                       num=[4, 5, 6, 7], caption="Trading fees, withdrawal fees and gas by month, venue and asset",
                       nowrap=[0]))
    if v.cost_shares:
        srows = [[s.month, s.venue, dusd(s.trading_fees_usd), dusd(s.traded_usd),
                  DASH if s.share is None else f"{float(s.share) * 100:.4f}%",
                  s.unpriced_fees or "", s.unpriced_trades or ""] for s in v.cost_shares]
        parts.append(table(["Month", "Venue", "Trading fees", "Traded value", "Share of traded value",
                            "Unpriced fees", "Unpriced trades"], srows, num=[2, 3, 4, 5, 6],
                           caption="Trading fees as a share of traded value (priced legs only)", nowrap=[0]))
    return "".join(parts)


def _realized(v: "TradesView") -> str:
    basis = chip("ANALYTICS_BASIS", "warn")
    parts = [f"<h3>Realised {basis}</h3>"]
    parts.append(f'<p>Spot FIFO realised result: <strong>{e(dusd(v.spot_total_usd))}</strong> {basis} '
                 f"· excluded for lack of a price: {len(v.unpriced_assets)} asset"
                 f"{'' if len(v.unpriced_assets) == 1 else 's'}"
                 + (f" ({e(', '.join(v.unpriced_assets))}; {v.unpriced_legs} trade legs)" if v.unpriced_assets else "")
                 + "</p>")
    if v.uncovered:
        parts.append('<p class="note warn">Sold with no lot behind it (excluded, no cost guessed): '
                     + e(", ".join(f"{dq(q)} {a}" for a, q in v.uncovered)) + "</p>")
    if v.realized:
        rows = [[r.month, r.asset, r.category.replace("_", " "), dq(r.amount), dusd(r.usd), r.count, r.source,
                 chip(r.basis, "warn")] for r in v.realized]
        parts.append(table(["Month", "Asset", "Category", "Amount", "USD", "Count", "From", "Basis"], rows,
                           num=[3, 4, 5], caption="Futures realised PnL, funding and spot FIFO result by month and asset",
                           nowrap=[0]))
    else:
        parts.append(empty("No realised results."))
    if v.disposals:
        rows = [[fmt.ts(d.ts_ms), d.venue, d.asset, dq(d.quantity), dusd(d.proceeds_usd), dusd(d.cost_usd),
                 dusd(d.result_usd), dq(d.uncovered_quantity) if d.uncovered_quantity else ""] for d in v.disposals]
        heads = [("Time", "date"), ("Venue", "sel"), ("Asset", "sel"), ("Quantity", "n"), ("Proceeds", "n"),
                 ("Cost (FIFO)", "n"), ("Result", "n"), ("Uncovered qty", "n")]
        parts.append(dtable("disposals", v, "Spot disposals matched against FIFO lots (ANALYTICS_BASIS), newest first",
                            heads, rows, v.disposals_total))
    return "".join(parts)


def _trades(v: "TradesView | None") -> str:
    if v is None or not v.has_data:
        return section("sec-trades", "Trades and transactions", empty(EMPTY_TRADES_MESSAGE))
    sample = (f'<p class="note warn">{chip("SAMPLE DATA", "warn")} Synthetic ledger rows for illustration.</p>'
              if v.is_sample else "")
    body = (sample + _completeness(v) + _activity(v) + _trades_panel(v) + _dual(v) + _transfers(v) + _costs(v) + _realized(v)
            + notes(v.notes))
    return section("sec-trades", "Trades and transactions", body)


# ------------------------------------------------------------------ document
def render_dashboard(model: DashboardModel, trades: "TradesView | None" = None) -> str:
    h = model.header
    scripted = trades is not None and trades.has_data
    csp = CSP if not scripted else CSP + f"; script-src '{JS_HASH}'"
    title = h.title + (" (SAMPLE DATA)" if h.is_sample else "")
    banner = f'<div class="sample-banner" role="note">{e(SAMPLE_BANNER)}</div>' if h.is_sample else ""
    nav = "".join(f'<a href="#{sid}"><span class="no">{i:02d}</span>{e(name)}</a>'
                  for i, (sid, name) in enumerate(SECTIONS, 1))
    sub = (f"As of {fmt.ts(h.as_of_ms)}" if h.as_of_ms is not None else "No snapshot")
    chips = ""
    if h.is_sample:
        chips += str(chip("SAMPLE DATA", "warn"))
    if h.nav_usd is not None and not h.nav_complete:
        chips += str(chip("PARTIAL", "warn"))
    head = (
        '<!DOCTYPE html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f'<meta http-equiv="Content-Security-Policy" content="{csp}">\n'
        '<meta name="referrer" content="no-referrer">\n'
        '<meta name="robots" content="noindex,nofollow">\n'
        f"<title>{e(title)}</title>\n<style>{CSS}{TRADES_CSS}</style>\n</head>\n"
    )
    body = (
        f"<body>\n{banner}\n"
        f'<header class="top"><div class="wrap"><h1>{e(h.title)} {chips}</h1>'
        f'<p class="sub">{e(sub)}</p>'
        f'<nav class="sections" aria-label="Sections">{nav}</nav></div></header>\n'
        '<main class="wrap">\n'
        + "\n".join((_overview(model), _allocation(model), _holdings(model), _lp(model), _income(model),
                     _flows(model), _trades(trades), _idle(model), _performance(model), _risk(model), _quality(model)))
        + f'\n</main>\n<footer><div class="wrap">Static report, '
        f'{"one inline script for table filters, " if scripted else "no scripts, "}no network access. '
        f"Generated {e(fmt.ts(h.generated_ms))}. Contract {e(h.contract_version)}.</div></footer>\n"
        + (f"<script>{JS}</script>\n" if scripted else "") + "</body>\n</html>\n"
    )
    return head + body
