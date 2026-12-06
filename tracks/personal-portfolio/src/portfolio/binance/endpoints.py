"""Binance endpoint table, window planner and pagers (SPEC-002 section 5.12.2; all VERIFY)."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

DAY_MS = 86_400_000


@dataclass(frozen=True)
class Endpoint:
    key: str
    method: str
    path: str
    base: str                       # "spot" | "futures"
    kind: str                       # CoverageKind value
    scope: str
    paging: str                     # none | current_size | offset | time_cursor
    page_size: int = 0
    window_key: str | None = None   # BinanceConfig.window_days key
    fallback_path: str | None = None


ENDPOINTS: dict[str, Endpoint] = {e.key: e for e in (
    Endpoint("spot_account", "GET", "/api/v3/account", "spot", "balance", "spot", "none"),
    Endpoint("funding", "POST", "/sapi/v1/asset/get-funding-asset", "spot", "balance", "funding", "none"),
    Endpoint("earn_flex_pos", "GET", "/sapi/v1/simple-earn/flexible/position", "spot", "balance",
             "earn_flex", "current_size", 100),
    Endpoint("earn_locked_pos", "GET", "/sapi/v1/simple-earn/locked/position", "spot", "balance",
             "earn_locked", "current_size", 100),
    Endpoint("earn_flex_list", "GET", "/sapi/v1/simple-earn/flexible/list", "spot", "rate",
             "earn_flex", "current_size", 100),
    Endpoint("fut_account", "GET", "/fapi/v3/account", "futures", "balance", "usdm", "none",
             fallback_path="/fapi/v2/account"),
    Endpoint("fut_positions", "GET", "/fapi/v3/positionRisk", "futures", "balance",
             "usdm_positions", "none", fallback_path="/fapi/v2/positionRisk"),
    Endpoint("deposits", "GET", "/sapi/v1/capital/deposit/hisrec", "spot", "history", "all",
             "offset", 1000, "deposits"),
    Endpoint("withdrawals", "GET", "/sapi/v1/capital/withdraw/history", "spot", "history", "all",
             "offset", 1000, "withdrawals"),
    Endpoint("fut_income", "GET", "/fapi/v1/income", "futures", "history", "all",
             "time_cursor", 1000, "futures_income"),
    Endpoint("earn_flex_rewards", "GET", "/sapi/v1/simple-earn/flexible/history/rewardsRecord",
             "spot", "history", "flexible", "current_size", 100, "earn_flexible_rewards"),
    Endpoint("earn_locked_rewards", "GET", "/sapi/v1/simple-earn/locked/history/rewardsRecord",
             "spot", "history", "locked", "current_size", 100, "earn_locked_rewards"),
    Endpoint("my_trades", "GET", "/api/v3/myTrades", "spot", "history", "", "from_id", 1000),
)}

FLEX_REWARD_TYPES = ("BONUS", "REALTIME", "REWARDS")
TRADES_PAGE = 1000


def plan_windows(now_ms: int, lookback_days: int, window_days: int) -> list[tuple[int, int]]:
    """Consecutive [s, min(s + W*day - 1, now)] windows from horizon_start to now (inclusive)."""
    start = now_ms - lookback_days * DAY_MS
    out: list[tuple[int, int]] = []
    s = start
    while s <= now_ms:
        e = min(s + window_days * DAY_MS - 1, now_ms)
        out.append((s, e))
        s = e + 1
    return out


def initial_params(ep: Endpoint, window: tuple[int, int] | None) -> dict[str, Any]:
    p: dict[str, Any] = {}
    if window is not None:
        p["startTime"], p["endTime"] = window
    if ep.paging == "current_size":
        p["current"], p["size"] = 1, ep.page_size
    elif ep.paging == "offset":
        p["limit"], p["offset"] = ep.page_size, 0
    elif ep.paging == "time_cursor":
        p["limit"] = ep.page_size
    return p


def extract_rows(paging: str, body: Any) -> list | None:
    """Row list of a page, or None if the body has an unexpected shape."""
    if paging == "current_size":
        rows = body.get("rows") if isinstance(body, dict) else None
        return rows if isinstance(rows, list) else None
    if paging in ("offset", "time_cursor", "from_id"):
        return body if isinstance(body, list) else None
    return None


def next_page_params(ep: Endpoint, params: Mapping[str, Any], rows: list) -> dict[str, Any] | None:
    """Params of the next page, or None when this page was the last (rows < page size)."""
    if len(rows) < ep.page_size:
        return None
    nxt = dict(params)
    if ep.paging == "current_size":
        nxt["current"] = int(params["current"]) + 1
    elif ep.paging == "offset":
        nxt["offset"] = int(params["offset"]) + ep.page_size
    elif ep.paging == "time_cursor":
        times = [r["time"] for r in rows if isinstance(r, dict) and isinstance(r.get("time"), int)]
        if not times:
            return None
        nxt["startTime"] = max(times) + 1
    else:
        return None
    return nxt


def next_trades_from_id(params: Mapping[str, Any], rows: list) -> int | None:
    """Spot myTrades paging: page 1 has no fromId (latest 1000); next fromId = max(0, min_id - 1000).
    None when done (short page, or the page just fetched already started at fromId 0)."""
    if len(rows) < TRADES_PAGE:
        return None
    if params.get("fromId") == 0:
        return None
    ids = [r["id"] for r in rows if isinstance(r, dict) and isinstance(r.get("id"), int)]
    if not ids:
        return None
    return max(0, min(ids) - TRADES_PAGE)
