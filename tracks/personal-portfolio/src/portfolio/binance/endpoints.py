"""Binance endpoint table, window planner and pagers (SPEC-002 section 5.12.2; all VERIFY)."""
from __future__ import annotations

import dataclasses
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

DAY_MS = 86_400_000


@dataclass(frozen=True)
class Endpoint:
    key: str
    method: str
    path: str
    base: str                       # "spot" | "futures" | "papi" (Portfolio Margin)
    kind: str                       # CoverageKind value
    scope: str
    paging: str                     # none | current_size | offset | time_cursor
    page_size: int = 0
    window_key: str | None = None   # BinanceConfig.window_days key
    fallback_path: str | None = None
    # --- SPEC-003 WP-D additions (defaults keep the SPEC-002 endpoints unchanged) ---
    hist_window_key: str | None = None   # BinanceHistoryConfig.window_days key
    page_key: str | None = None          # BinanceHistoryConfig.page_sizes key (page_size is the default)
    product: str | None = None           # BinanceHistoryConfig.products / optional_products member
    rows_key: str = "rows"               # key of the row list in a dict body
    time_key: str = "time"               # row field of the time cursor
    page_param: str = "current"          # current_size paging: page index param (1-based)
    size_param: str = "size"             # current_size paging: page size param
    window_params: tuple[str, str] = ("startTime", "endTime")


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
    # ---- SPEC-003 WP-D. Every path, window, page size and parameter name below is VERIFY. ----
    Endpoint("api_restrictions", "GET", "/sapi/v1/account/apiRestrictions", "spot", "meta",
             "api_key", "none"),                                              # VERIFY
    Endpoint("fut_user_trades", "GET", "/fapi/v1/userTrades", "futures", "history", "", "time_cursor",
             1000, None, None, "futures_user_trades", "futures_user_trades", "futures_trades"),  # VERIFY 7 d
    Endpoint("convert_flow", "GET", "/sapi/v1/convert/tradeFlow", "spot", "history", "all",
             "time_cursor", 1000, None, None, "convert", "convert", "convert",
             rows_key="list", time_key="createTime"),                         # VERIFY 30 d
    Endpoint("dribblet", "GET", "/sapi/v1/asset/dribblet", "spot", "history", "all", "none", 0,
             None, None, "dribblet", None, "dust", rows_key="userAssetDribblets"),   # VERIFY
    Endpoint("asset_transfer", "GET", "/sapi/v1/asset/transfer", "spot", "history", "", "current_size",
             100, None, None, "transfer", "transfer", "transfer"),            # VERIFY per `type`
    Endpoint("asset_dividend", "GET", "/sapi/v1/asset/assetDividend", "spot", "history", "all",
             "time_cursor", 500, None, None, "dividend", "dividend", "dividend",
             time_key="divTime"),                                             # VERIFY
    Endpoint("earn_flex_subs", "GET", "/sapi/v1/simple-earn/flexible/history/subscriptionRecord",
             "spot", "history", "flexible", "current_size", 100, None, None, "earn_subscriptions",
             "earn_history", "earn_history"),                                 # VERIFY
    Endpoint("earn_flex_redeem", "GET", "/sapi/v1/simple-earn/flexible/history/redemptionRecord",
             "spot", "history", "flexible", "current_size", 100, None, None, "earn_redemptions",
             "earn_history", "earn_history"),                                 # VERIFY
    Endpoint("earn_locked_subs", "GET", "/sapi/v1/simple-earn/locked/history/subscriptionRecord",
             "spot", "history", "locked", "current_size", 100, None, None, "earn_subscriptions",
             "earn_history", "earn_history"),                                 # VERIFY
    Endpoint("earn_locked_redeem", "GET", "/sapi/v1/simple-earn/locked/history/redemptionRecord",
             "spot", "history", "locked", "current_size", 100, None, None, "earn_redemptions",
             "earn_history", "earn_history"),                                 # VERIFY
    # Dual Investment: no time window; pageIndex/pageSize, rows under `list` (request shape and
    # response fields taken from the Axioma admin app, the one endpoint verified on a real account).
    Endpoint("dci_positions", "GET", "/sapi/v1/dci/product/positions", "spot", "history", "all",
             "current_size", 100, None, None, None, "dci", "dci",
             rows_key="list", page_param="pageIndex", size_param="pageSize"),
    Endpoint("fiat_orders", "GET", "/sapi/v1/fiat/orders", "spot", "history", "", "current_size", 500,
             None, None, "fiat_orders", "fiat", "fiat", rows_key="data", page_param="page",
             size_param="rows", window_params=("beginTime", "endTime")),      # VERIFY; transactionType 0/1
    Endpoint("fiat_payments", "GET", "/sapi/v1/fiat/payments", "spot", "history", "", "current_size",
             500, None, None, "fiat_payments", "fiat", "fiat", rows_key="data", page_param="page",
             size_param="rows", window_params=("beginTime", "endTime")),      # VERIFY; transactionType 0/1
    # ---- optional products (off by default), VERIFY everything ----
    Endpoint("margin_trades", "GET", "/sapi/v1/margin/myTrades", "spot", "history", "", "time_cursor",
             500, None, None, "margin_trades", "margin_trades", "margin_trades"),
    Endpoint("margin_borrow_repay", "GET", "/sapi/v1/margin/borrow-repay", "spot", "history", "",
             "current_size", 100, None, None, "margin_borrow_repay", "margin_borrow_repay",
             "margin_borrow_repay"),
    Endpoint("pay_transactions", "GET", "/sapi/v1/pay/transactions", "spot", "history", "all",
             "time_cursor", 100, None, None, "pay", "pay", "pay", rows_key="data",
             time_key="transactionTime", window_params=("startTimestamp", "endTimestamp")),
    Endpoint("eth_staking", "GET", "/sapi/v1/eth-staking/eth/history/stakingHistory", "spot",
             "history", "stake", "current_size", 100, None, None, "eth_staking", "eth_staking",
             "eth_staking"),
    Endpoint("eth_redemption", "GET", "/sapi/v1/eth-staking/eth/history/redemptionHistory", "spot",
             "history", "redeem", "current_size", 100, None, None, "eth_staking", "eth_staking",
             "eth_staking"),
    Endpoint("eth_rewards", "GET", "/sapi/v1/eth-staking/eth/history/rewardsHistory", "spot",
             "history", "rewards", "current_size", 100, None, None, "eth_staking", "eth_staking",
             "eth_staking"),
)}


# ---- Portfolio Margin (papi) variants of the USD-M futures endpoints (used when [binance] portfolio_margin = true).
# A Portfolio Margin account is served by the papi host and a plain Reading key can use it; the classic fapi host answers
# -2015 for such an account. Rows are shaped like the fapi ones (userTrades verified live 2026-12-14); income and
# positionRisk follow the same documented shape (VERIFY). The PM account endpoint has a different shape and is not collected.
def _pm(key: str, new_key: str, path: str) -> Endpoint:
    return dataclasses.replace(ENDPOINTS[key], key=new_key, path=path, base="papi", fallback_path=None)


ENDPOINTS.update({e.key: e for e in (
    _pm("fut_positions", "pm_um_positions", "/papi/v1/um/positionRisk"),
    _pm("fut_income", "pm_um_income", "/papi/v1/um/income"),
    _pm("fut_user_trades", "pm_um_user_trades", "/papi/v1/um/userTrades"),
)})
PM_ENDPOINT_FOR = {"fut_positions": "pm_um_positions", "fut_income": "pm_um_income",
                   "fut_user_trades": "pm_um_user_trades"}
FUTURES_INCOME_KEYS = ("fut_income", "pm_um_income")

FLEX_REWARD_TYPES = ("BONUS", "REALTIME", "REWARDS")
TRADES_PAGE = 1000


def plan_windows(now_ms: int, lookback_days: int, window_days: int) -> list[tuple[int, int]]:
    """Consecutive [s, min(s + W*day - 1, now)] windows from horizon_start to now (inclusive)."""
    return plan_windows_from(now_ms - lookback_days * DAY_MS, now_ms, window_days)


def plan_windows_from(start_ms: int, now_ms: int, window_days: int) -> list[tuple[int, int]]:
    """Same as plan_windows with an explicit horizon start (SPEC-003 `history_start`)."""
    out: list[tuple[int, int]] = []
    s = start_ms
    while s <= now_ms:
        e = min(s + window_days * DAY_MS - 1, now_ms)
        out.append((s, e))
        s = e + 1
    return out


def walk_back_windows(now_ms: int, window_days: int, max_days: int):
    """Newest-first windows ending at now, going back at most max_days (SPEC-003 section 3.3)."""
    floor = now_ms - max_days * DAY_MS
    e = now_ms
    while e >= floor:
        s = max(e - window_days * DAY_MS + 1, floor)
        yield (s, e)
        e = s - 1


def initial_params(ep: Endpoint, window: tuple[int, int] | None) -> dict[str, Any]:
    p: dict[str, Any] = {}
    if window is not None:
        p[ep.window_params[0]], p[ep.window_params[1]] = window
    if ep.paging == "current_size":
        p[ep.page_param], p[ep.size_param] = 1, ep.page_size
    elif ep.paging == "offset":
        p["limit"], p["offset"] = ep.page_size, 0
    elif ep.paging == "time_cursor":
        p["limit"] = ep.page_size
    return p


def extract_rows(paging: str, body: Any, rows_key: str = "rows") -> list | None:
    """Row list of a page, or None if the body has an unexpected shape.
    A dict body whose rows_key is null, or absent while `total` is 0 (Binance transfer and fiat endpoints when empty),
    is an empty page."""
    if paging == "current_size" or (paging == "time_cursor" and isinstance(body, dict)):
        if not isinstance(body, dict):
            return None
        rows = body.get(rows_key)
        if rows is None and rows_key in body:
            return []
        if rows is None and str(body.get("total")) == "0":
            return []       # verified live (2026-12-14): an empty window omits the rows key and returns {"total": 0}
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
        nxt[ep.page_param] = int(params[ep.page_param]) + 1
    elif ep.paging == "offset":
        nxt["offset"] = int(params["offset"]) + ep.page_size
    elif ep.paging == "time_cursor":
        times = [r[ep.time_key] for r in rows
                 if isinstance(r, dict) and isinstance(r.get(ep.time_key), int)]
        if not times:
            return None
        nxt[ep.window_params[0]] = max(times) + 1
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
