"""Number and time formatting (SPEC-002 section 5.15.3). Pure, stdlib only."""
from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone

DASH = "—"  # em dash for missing values
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


def _ok(v: float | None) -> bool:
    return v is not None and math.isfinite(v)


def usd(v: float | None) -> str:
    """$12,345.67; 0<|v|<1 -> 4 significant digits; negative -$1,234.00; None -> dash."""
    if not _ok(v):
        return DASH
    a = abs(v)
    sign = "-" if v < 0 else ""
    if a >= 1 or a == 0:
        body = f"{a:,.2f}"
    else:
        decimals = min(3 - math.floor(math.log10(a)), 18)
        body = f"{a:.{decimals}f}"
    return f"{sign}${body}"


def price(v: float | None) -> str:
    """Like usd, but up to 8 significant digits below 1 (trailing zeros stripped, >= 2 decimals)."""
    if not _ok(v):
        return DASH
    a = abs(v)
    if a >= 1 or a == 0:
        return usd(v)
    decimals = min(7 - math.floor(math.log10(a)), 18)
    body = f"{a:.{decimals}f}".rstrip("0")
    whole, _, frac = body.partition(".")
    frac = frac.ljust(2, "0")
    return f"{'-' if v < 0 else ''}${whole}.{frac}"


def ratio(v: float | None, sig: int = 8) -> str:
    """Token-per-token pool price: plain number (no currency symbol), `sig` significant digits,
    trailing zeros stripped, thousands separators."""
    if not _ok(v):
        return DASH
    if v == 0:
        return "0"
    a = abs(v)
    decimals = max(0, min(sig - 1 - math.floor(math.log10(a)), 18))
    s = f"{v:,.{decimals}f}"
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return "0" if s in ("", "-0") else s


def qty(v: float | None) -> str:
    """Up to 8 decimals, trailing zeros stripped, thousands separators; >= 1e9 scientific."""
    if not _ok(v):
        return DASH
    if abs(v) >= 1e9:
        return f"{v:.2e}"
    s = f"{v:,.8f}".rstrip("0").rstrip(".")
    return "0" if s in ("", "-0") else s


def pct(v: float | None) -> str:
    """Share / rate / return as 12.34%."""
    if not _ok(v):
        return DASH
    return f"{v * 100:.2f}%"


def ts(ms: int | None) -> str:
    """2026-12-06 10:15 UTC"""
    if ms is None:
        return DASH
    return (_EPOCH + timedelta(milliseconds=ms)).strftime("%Y-%m-%d %H:%M UTC")


def date(ms: int | None) -> str:
    if ms is None:
        return DASH
    return (_EPOCH + timedelta(milliseconds=ms)).strftime("%Y-%m-%d")


def age(hours: float | None) -> str:
    if not _ok(hours):
        return DASH
    return f"{hours:.1f} h"


def compact_usd(v: float) -> str:
    """Short axis label: $1.2M, $12.3k, $850, $0.50."""
    a = abs(v)
    sign = "-" if v < 0 else ""
    if a >= 1e6:
        return f"{sign}${a / 1e6:.1f}M"
    if a >= 1e3:
        return f"{sign}${a / 1e3:.1f}k"
    if a >= 10 or a == 0:
        return f"{sign}${a:.0f}"
    return f"{sign}${a:.2f}"
