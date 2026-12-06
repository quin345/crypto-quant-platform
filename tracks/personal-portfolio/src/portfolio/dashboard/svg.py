"""Inline SVG chart helpers (SPEC-002 section 5.15.4). Stdlib only, deterministic.

Colors come from CSS classes (c0..c9 fill, l0..l9 stroke) defined in style.CSS, so
light/dark theming needs no inline colors. Every model string is HTML-escaped.
"""
from __future__ import annotations

import html
import math
from typing import Callable, Sequence

from portfolio.dashboard import fmt

Fmt = Callable[[float], str]


def _e(s: object) -> str:
    return html.escape(str(s), quote=True)


def _f(x: float) -> str:
    return f"{x:.2f}"


def _trunc(s: str, n: int) -> str:
    return s if len(s) <= n else s[: max(n - 1, 1)] + "…"


def _open(w: int, h: int, title: str) -> str:
    t = _e(title)
    return (f'<svg class="chart" role="img" aria-label="{t}" viewBox="0 0 {w} {h}" '
            f'width="{w}" height="{h}"><title>{t}</title>')


def _no_data(title: str, w: int = 320, h: int = 64) -> str:
    return (_open(w, h, title)
            + f'<text class="lbl-t" x="{_f(w / 2)}" y="{_f(h / 2 + 4)}" text-anchor="middle">No data</text></svg>')


def _ticks(lo: float, hi: float, n: int = 4) -> list[float]:
    """Nice tick values covering [lo, hi] (extended to tick multiples)."""
    if hi <= lo:
        hi = lo + 1.0
    raw = (hi - lo) / n
    mag = 10 ** math.floor(math.log10(raw))
    step = mag * 10
    for m in (1, 2, 2.5, 5, 10):
        if raw <= m * mag:
            step = m * mag
            break
    start = math.floor(lo / step + 1e-9)
    end = math.ceil(hi / step - 1e-9)
    return [round(i * step, 10) for i in range(start, end + 1)]


def _legend(names: Sequence[str], x0: float, y: float) -> str:
    out: list[str] = []
    x = x0
    for i, name in enumerate(names):
        label = _trunc(name, 22)
        out.append(f'<rect class="c{i % 10}" x="{_f(x)}" y="{_f(y - 9)}" width="10" height="10" rx="2"/>')
        out.append(f'<text class="lbl-t" x="{_f(x + 15)}" y="{_f(y)}">{_e(label)}</text>')
        x += 15 + len(label) * 6.6 + 16
    return "".join(out)


def donut(slices: Sequence[tuple[str, float]], *, title: str, size: int = 220,
          fmt_value: Fmt | None = None) -> str:
    """Ring chart. Slices with value <= 0 are ignored; colors keep the input index."""
    vf = fmt_value or fmt.usd
    pos = [(i, lab, v) for i, (lab, v) in enumerate(slices) if v > 0 and math.isfinite(v)]
    total = sum(v for _, _, v in pos)
    if not pos or total <= 0:
        return _no_data(title)
    c = size / 2
    ro = size / 2 - 4
    ri = ro * 0.6
    out = [_open(size, size, title)]
    angle = -math.pi / 2
    for i, lab, v in pos:
        frac = v / total
        tip = f"<title>{_e(lab)}: {_e(vf(v))} ({frac * 100:.2f}%)</title>"
        cls = f"c{i % 10} sep"
        if frac > 0.9999:
            d = (f"M {_f(c - ro)} {_f(c)} A {_f(ro)} {_f(ro)} 0 1 0 {_f(c + ro)} {_f(c)} "
                 f"A {_f(ro)} {_f(ro)} 0 1 0 {_f(c - ro)} {_f(c)} Z "
                 f"M {_f(c - ri)} {_f(c)} A {_f(ri)} {_f(ri)} 0 1 1 {_f(c + ri)} {_f(c)} "
                 f"A {_f(ri)} {_f(ri)} 0 1 1 {_f(c - ri)} {_f(c)} Z")
            out.append(f'<path class="{cls}" fill-rule="evenodd" d="{d}">{tip}</path>')
            break
        a1 = angle + frac * 2 * math.pi
        large = 1 if frac > 0.5 else 0
        x0, y0 = c + ro * math.cos(angle), c + ro * math.sin(angle)
        x1, y1 = c + ro * math.cos(a1), c + ro * math.sin(a1)
        x2, y2 = c + ri * math.cos(a1), c + ri * math.sin(a1)
        x3, y3 = c + ri * math.cos(angle), c + ri * math.sin(angle)
        d = (f"M {_f(x0)} {_f(y0)} A {_f(ro)} {_f(ro)} 0 {large} 1 {_f(x1)} {_f(y1)} "
             f"L {_f(x2)} {_f(y2)} A {_f(ri)} {_f(ri)} 0 {large} 0 {_f(x3)} {_f(y3)} Z")
        out.append(f'<path class="{cls}" d="{d}">{tip}</path>')
        angle = a1
    out.append(f'<text class="lbl-t" x="{_f(c)}" y="{_f(c - 4)}" text-anchor="middle">Total</text>')
    out.append(f'<text class="tv" x="{_f(c)}" y="{_f(c + 14)}" text-anchor="middle">{_e(vf(total))}</text>')
    out.append("</svg>")
    return "".join(out)


def hbar(items: Sequence[tuple[str, float]], *, title: str, width: int = 560, bar_h: int = 18,
         fmt: Fmt | None = None) -> str:  # noqa: A002 - name fixed by spec
    """Horizontal bars, label and value above each bar, zero-based; negatives extend left."""
    vf: Fmt = fmt if fmt is not None else _default_fmt
    rows = [(lab, v) for lab, v in items if math.isfinite(v)]
    if not rows:
        return _no_data(title)
    pad = 6
    row_h = 16 + bar_h + 12
    h = pad * 2 + row_h * len(rows)
    vmax = max([v for _, v in rows if v > 0], default=0.0)
    vmin = min([v for _, v in rows if v < 0], default=0.0)
    span = (vmax - vmin) or 1.0
    x0, x1 = pad, width - pad
    zero = x0 + (x1 - x0) * (-vmin / span)
    scale = (x1 - x0) / span
    max_chars = max(int((width - 110) / 6.8), 8)
    out = [_open(width, h, title)]
    for i, (lab, v) in enumerate(rows):
        y = pad + i * row_h
        vs = vf(v)
        out.append(f'<text class="lbl-t" x="{_f(x0)}" y="{_f(y + 12)}">{_e(_trunc(lab, max_chars))}</text>')
        out.append(f'<text class="tv" x="{_f(x1)}" y="{_f(y + 12)}" text-anchor="end">{_e(vs)}</text>')
        bw = abs(v) * scale
        bx = zero if v >= 0 else zero - bw
        cls = f"c{i % 10}" if v >= 0 else "neg"
        out.append(f'<rect class="{cls}" x="{_f(bx)}" y="{_f(y + 16)}" width="{_f(max(bw, 1.0))}" '
                   f'height="{bar_h}" rx="2"><title>{_e(lab)}: {_e(vs)}</title></rect>')
    if vmin < 0:
        out.append(f'<line class="zero" x1="{_f(zero)}" y1="{_f(pad)}" x2="{_f(zero)}" y2="{_f(h - pad)}"/>')
    out.append("</svg>")
    return "".join(out)


def _default_fmt(v: float) -> str:
    return fmt_usd(v)


fmt_usd = fmt.usd  # module-level alias: hbar's `fmt` parameter shadows the module name


def line(series: Sequence[tuple[str, Sequence[tuple[int, float, bool]]]], *, title: str,
         width: int = 720, height: int = 240) -> str:
    """Line chart over time. points: (ts_ms, value, complete); incomplete points are hollow."""
    usable = [(n, sorted(p)) for n, p in series if p]
    if not any(len(p) >= 2 for _, p in usable):
        return _no_data(title)
    left, right, top, bottom = 62, 14, 32, 28
    pw, ph = width - left - right, height - top - bottom
    allp = [pt for _, p in usable for pt in p]
    tmin, tmax = min(t for t, _, _ in allp), max(t for t, _, _ in allp)
    tspan = (tmax - tmin) or 1
    ticks = _ticks(min(v for _, v, _ in allp), max(v for _, v, _ in allp))
    ylo, yhi = ticks[0], ticks[-1]
    yspan = (yhi - ylo) or 1.0

    def px(t: int) -> float:
        return left + pw * (t - tmin) / tspan

    def py(v: float) -> float:
        return top + ph * (1 - (v - ylo) / yspan)

    out = [_open(width, height, title), _legend([n for n, _ in usable], left, 14)]
    for tv in ticks:
        y = py(tv)
        out.append(f'<line class="grid" x1="{left}" y1="{_f(y)}" x2="{_f(left + pw)}" y2="{_f(y)}"/>')
        out.append(f'<text class="lbl-t" x="{left - 6}" y="{_f(y + 4)}" text-anchor="end">{_e(fmt.compact_usd(tv))}</text>')
    out.append(f'<line class="axis" x1="{left}" y1="{_f(top + ph)}" x2="{_f(left + pw)}" y2="{_f(top + ph)}"/>')
    for t, anchor in ((tmin, "start"), ((tmin + tmax) // 2, "middle"), (tmax, "end")):
        x = {"start": left, "middle": left + pw / 2, "end": left + pw}[anchor]
        out.append(f'<text class="lbl-t" x="{_f(x)}" y="{height - 8}" text-anchor="{anchor}">{_e(fmt.date(t))}</text>')
    for i, (name, pts) in enumerate(usable):
        k = i % 10
        if len(pts) >= 2:
            d = " ".join(f"{'M' if j == 0 else 'L'} {_f(px(t))} {_f(py(v))}" for j, (t, v, _) in enumerate(pts))
            out.append(f'<path class="ln l{k}" d="{d}"/>')
        for t, v, complete in pts:
            tip = f"{name} {fmt.ts(t)}: {fmt.usd(v)}" + ("" if complete else " (partial snapshot)")
            cls = f"c{k}" if complete else f"hollow l{k}"
            out.append(f'<circle class="{cls}" cx="{_f(px(t))}" cy="{_f(py(v))}" r="3.5"><title>{_e(tip)}</title></circle>')
    out.append("</svg>")
    return "".join(out)


def stacked_bars(months: Sequence[str], series: Sequence[tuple[str, Sequence[float]]], *, title: str,
                 width: int = 720, height: int = 260) -> str:
    """Stacked columns per month; positive values stack up, negative values stack down."""
    n = len(months)
    if n == 0 or not series:
        return _no_data(title)
    vals = [[(s[j] if j < len(s) and math.isfinite(s[j]) else 0.0) for j in range(n)] for _, s in series]
    pos = [sum(v[j] for v in vals if v[j] > 0) for j in range(n)]
    neg = [sum(v[j] for v in vals if v[j] < 0) for j in range(n)]
    if not any(pos) and not any(neg):
        return _no_data(title)
    left, right, top, bottom = 62, 14, 32, 28
    pw, ph = width - left - right, height - top - bottom
    ticks = _ticks(min(min(neg), 0.0), max(max(pos), 0.0))
    ylo, yhi = ticks[0], ticks[-1]
    yspan = (yhi - ylo) or 1.0

    def py(v: float) -> float:
        return top + ph * (1 - (v - ylo) / yspan)

    band = pw / n
    bw = min(56.0, band * 0.62)
    step = max(1, math.ceil(56 / band))
    out = [_open(width, height, title), _legend([name for name, _ in series], left, 14)]
    for tv in ticks:
        y = py(tv)
        out.append(f'<line class="grid" x1="{left}" y1="{_f(y)}" x2="{_f(left + pw)}" y2="{_f(y)}"/>')
        out.append(f'<text class="lbl-t" x="{left - 6}" y="{_f(y + 4)}" text-anchor="end">{_e(fmt.compact_usd(tv))}</text>')
    for j, m in enumerate(months):
        bx = left + band * j + (band - bw) / 2
        up = down = 0.0
        for i, (name, _) in enumerate(series):
            v = vals[i][j]
            if v == 0:
                continue
            if v > 0:
                y_top, y_bot = py(up + v), py(up)
                up += v
            else:
                y_top, y_bot = py(down), py(down + v)
                down += v
            out.append(f'<rect class="c{i % 10}" x="{_f(bx)}" y="{_f(y_top)}" width="{_f(bw)}" '
                       f'height="{_f(max(y_bot - y_top, 0.5))}"><title>{_e(m)} {_e(name)}: {_e(fmt.usd(v))}</title></rect>')
        if j % step == 0:
            out.append(f'<text class="lbl-t" x="{_f(bx + bw / 2)}" y="{height - 8}" text-anchor="middle">{_e(m)}</text>')
    out.append(f'<line class="zero" x1="{left}" y1="{_f(py(0.0))}" x2="{_f(left + pw)}" y2="{_f(py(0.0))}"/>')
    out.append("</svg>")
    return "".join(out)
