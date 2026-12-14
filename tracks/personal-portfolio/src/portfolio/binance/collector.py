"""collect_binance: signed Binance requests -> RawRecords (SPEC-002 sections 5.12, 5.6)."""
from __future__ import annotations

import dataclasses
import json
import logging
from collections.abc import Callable
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

from portfolio.binance.client import ApiResult, BinanceClient
from portfolio.binance.endpoints import (
    DAY_MS, ENDPOINTS, FLEX_REWARD_TYPES, FUTURES_INCOME_KEYS, PM_ENDPOINT_FOR, Endpoint, extract_rows, initial_params,
    next_page_params, next_trades_from_id, plan_windows_from, walk_back_windows,
)
from portfolio.binance.public import collect_klines
from portfolio.binance.restrictions import check_read_only
from portfolio.binance.symbols import collect_exchange_info, plan_spot_symbols
from portfolio.net.http import RecordEmitter
from portfolio.types import AppConfig, CollectAbort

log = logging.getLogger("portfolio.binance.collector")

DEPOSIT_FLOW_STATUS = {0, 1, 6, 8}        # success or pending (VERIFY)
WITHDRAW_FLOW_STATUS = {0, 2, 4, 6}       # pending or completed (VERIFY)
# Row fields that name an asset, per endpoint (symbol discovery; VERIFY field names).
ASSET_FIELDS: dict[str, tuple[str, ...]] = {
    "deposits": ("coin",), "withdrawals": ("coin",), "convert_flow": ("fromAsset", "toAsset"),
    "asset_transfer": ("asset",), "asset_dividend": ("asset",), "earn_flex_subs": ("asset",),
    "earn_flex_redeem": ("asset",), "earn_locked_subs": ("asset",), "earn_locked_redeem": ("asset",),
    "dci_positions": ("investCoin", "exercisedCoin", "settleAsset"),
    "fiat_payments": ("cryptoCurrency",), "margin_borrow_repay": ("asset",),
}


def _dec(v: Any) -> Decimal | None:
    try:
        d = Decimal(str(v))
    except (InvalidOperation, ValueError):
        return None
    return d if d.is_finite() else None


def parse_utc_text(s: Any) -> int | None:
    """'%Y-%m-%d %H:%M:%S' as UTC -> epoch ms (SPEC-002 ambiguity: tz is VERIFY)."""
    try:
        dt = datetime.strptime(str(s), "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
    except ValueError:
        return None
    return int(dt.timestamp() * 1000)


def split_symbol(symbol: str, quotes: tuple[str, ...]) -> tuple[str, str] | None:
    """Split by the longest matching quote suffix."""
    for q in sorted(quotes, key=len, reverse=True):
        if symbol.endswith(q) and len(symbol) > len(q):
            return symbol[: -len(q)], q
    return None


class _Run:
    def __init__(self, cfg: AppConfig, client: BinanceClient, pub: RecordEmitter,
                 sig: RecordEmitter, now_ms: int, ticker_symbols: frozenset[str]) -> None:
        self.cfg, self.bc = cfg, cfg.binance
        self.client, self.pub, self.sig = client, pub, sig
        self.now_ms = now_ms
        self.ticker = ticker_symbols
        self.held: set[str] = set()
        self._spot_held: set[str] = set()
        self.last_ok = False
        self.flex_ok_assets: set[str] | None = None
        self.flow_ts: dict[str, list[int]] = {}      # asset -> [min_ts, max_ts]
        # --- SPEC-003 WP-D state ---
        self.hist = self.bc.history
        self.requests = 0                            # signed requests made (request budget)
        self.assets_seen: set[str] = set()           # every asset seen in history (symbol discovery)
        self.fut_symbols: set[str] = set()           # futures symbols from income and positions
        self.unsupported: set[str] = set()           # endpoint keys that answered HTTP 404
        self.last_status = "ok"
        self.exchange_symbols: dict[str, tuple[str, str]] = {}

    # ------------------------------------------------------------ SPEC-003 helpers
    def ep(self, key: str) -> Endpoint:
        """Endpoint with the configured page size (all limits VERIFY, so they are config values)."""
        if self.bc.portfolio_margin:
            key = PM_ENDPOINT_FOR.get(key, key)        # USD-M futures via papi on a Portfolio Margin account
        ep = ENDPOINTS[key]
        if ep.page_key and ep.page_key in self.hist.page_sizes:
            ep = dataclasses.replace(ep, page_size=self.hist.page_sizes[ep.page_key])
        return ep

    def on(self, product: str) -> bool:
        return product in self.hist.products or product in self.hist.optional_products

    def _call(self, ep: Endpoint, params: dict[str, Any]) -> ApiResult:
        """One signed request, counted against hist.request_budget; refused (SKIPPED) when exhausted."""
        if ep.key in self.unsupported:
            return ApiResult("unsupported", None, None, "endpoint not available (earlier HTTP 404)", ep.path)
        if self.requests >= self.hist.request_budget:
            return ApiResult("skipped", None, None, "request_budget exhausted", ep.path)
        res = self.client.signed_request(ep.method, self._base(ep), ep.path, params,
                                         fallback_path=ep.fallback_path)
        if res.status != "skipped":
            self.requests += 1
        return res

    def _blocked(self) -> str | None:
        """Why no signed request can run (same texts the client puts on skipped records)."""
        if self.client.ban_error:
            return self.client.ban_error
        if not self.client.has_credentials:
            return "no credentials"
        return self.client.auth_error   # any host refused; per-host blocking is in BinanceClient.signed_request

    def horizon_start_ms(self) -> int:
        hs = self.hist.history_start
        if hs:
            return int(datetime.strptime(hs, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp() * 1000)
        return self.now_ms - self.bc.history_lookback_days * DAY_MS

    def walking_back(self) -> bool:
        return not self.hist.history_start and self.hist.empty_windows_to_stop > 0

    def run_windows(self, days: int, fn: Callable[[tuple[int, int]], bool | None]) -> None:
        """fn(window) -> True (had rows) / False (empty) / None (stop: skipped or unsupported).
        Fixed horizon: every window oldest first. Walk-back: newest first, stop after
        empty_windows_to_stop consecutive empty windows (VERIFY: endpoints that refuse old windows)."""
        if not self.walking_back():
            for w in plan_windows_from(self.horizon_start_ms(), self.now_ms, days):
                fn(w)
            return
        empties = 0
        for w in walk_back_windows(self.now_ms, days, self.hist.max_lookback_days):
            r = fn(w)
            if r is None:
                return
            empties = 0 if r else empties + 1
            if empties >= self.hist.empty_windows_to_stop:
                return

    def _rows(self, ep: Endpoint, body: Any) -> list:
        paging = "current_size" if ep.paging == "none" else ep.paging
        return extract_rows(paging, body, ep.rows_key) or []

    def _windowed(self, ep: Endpoint, days: int, *, scope: str | None = None,
                  extra: dict[str, Any] | None = None) -> None:
        def one(w: tuple[int, int]) -> bool | None:
            pages = self.paged(ep, window=w, scope=scope, extra=extra)
            self._see_assets(ep, pages)
            if self.last_status in ("skipped", "unsupported"):
                return None
            return any(self._rows(ep, b) for _, b in pages)
        self.run_windows(days, one)

    def _see_assets(self, ep: Endpoint, pages: list) -> None:
        fields = ASSET_FIELDS.get(ep.key)
        for _, body in pages:
            rows = self._rows(ep, body)
            if ep.key == "dribblet":
                for r in rows:
                    for d in (r.get("userAssetDribbletDetails") or []) if isinstance(r, dict) else []:
                        self._see(d.get("fromAsset") if isinstance(d, dict) else None)
            elif fields:
                for r in rows:
                    if isinstance(r, dict):
                        self._see(*(r.get(f) for f in fields))
            if ep.key in FUTURES_INCOME_KEYS:
                self._see_fut_symbols(r.get("symbol") for r in rows if isinstance(r, dict))

    def _see(self, *vals: Any) -> None:
        self.assets_seen.update(v for v in vals if isinstance(v, str) and v)

    def _see_fut_symbols(self, syms) -> None:
        self.fut_symbols.update(s for s in syms if isinstance(s, str) and s)

    # ------------------------------------------------------------ signed paging
    def _base(self, ep: Endpoint) -> str:
        if ep.base == "spot":
            return self.bc.spot_base_url
        return self.bc.papi_base_url if ep.base == "papi" else self.bc.futures_base_url

    def paged(self, ep: Endpoint, *, window: tuple[int, int] | None = None, scope: str | None = None,
              extra: dict[str, Any] | None = None) -> list[tuple[Any, Any]]:
        """Fetch all pages of one endpoint/window. Returns [(record, parsed body)] for ok pages."""
        params = {**(extra or {}), **initial_params(ep, window)}
        pages, out = 0, []
        while True:
            pages += 1
            res: ApiResult = self._call(ep, params)
            status, error, body, truncated, nxt = res.status, res.error, None, False, None
            if status == "error" and res.http_status == 404 and ep.product:
                status, error = "unsupported", "endpoint not available (HTTP 404)"   # VERIFY path
                self.unsupported.add(ep.key)
            if status == "ok":
                try:
                    body = json.loads(res.text or "")
                except ValueError:
                    status, error = "error", "invalid JSON in response"
            if status == "ok" and ep.paging != "none":
                rows = extract_rows(ep.paging, body, ep.rows_key)
                if rows is None:
                    status, error = "error", "unexpected response shape"
                else:
                    nxt = next_page_params(ep, params, rows)
                    if nxt is not None and pages >= self.bc.max_pages_per_window:
                        nxt, truncated = None, True
            rec = self.sig.emit(endpoint=f"{ep.method} {res.path}", scope=scope or ep.scope,
                                kind=ep.kind, params=params, status=status,
                                http_status=res.http_status, body_text=res.text, error=error,
                                window=window, truncated=truncated)
            self.last_ok = status == "ok"
            self.last_status = status
            if status != "ok":
                return out
            out.append((rec, body))
            if nxt is None:
                return out
            params = nxt

    # ------------------------------------------------------------ steps
    def balances(self) -> None:
        for key in ("spot_account", "funding", "earn_flex_pos", "earn_locked_pos"):
            if key.startswith("earn") and not self.bc.earn_enabled:
                continue
            ep = ENDPOINTS[key]
            extra = {"omitZeroBalances": "true"} if key == "spot_account" else None
            pages = self.paged(ep, extra=extra)
            if key == "earn_flex_pos":
                # LD-shadow stripping needs the flexible asset set; trusted only if every page was ok.
                self.flex_ok_assets = {
                    r["asset"] for _, b in pages for r in b["rows"]
                    if isinstance(r, dict) and isinstance(r.get("asset"), str)} if self.last_ok else None
            self._note_held(key, pages)
        if self.bc.earn_enabled:
            self.paged(ENDPOINTS["earn_flex_list"])
        if self.bc.futures_enabled:
            if not self.bc.portfolio_margin:            # the PM account endpoint has another shape: positions only
                self.paged(ENDPOINTS["fut_account"])
            for _, body in self.paged(self.ep("fut_positions")):
                self._see_fut_symbols(
                    r["symbol"] for r in (body if isinstance(body, list) else [])
                    if isinstance(r, dict) and isinstance(r.get("symbol"), str)
                    and _dec(r.get("positionAmt", "0")) not in (None, Decimal(0)))

    def _note_held(self, key: str, pages: list) -> None:
        for _, body in pages:
            if key == "spot_account":
                for r in body.get("balances", []) if isinstance(body, dict) else []:
                    self._hold(r, "asset", ("free", "locked"), shadow=True)
            elif key == "funding" and isinstance(body, list):
                for r in body:
                    self._hold(r, "asset", ("free", "locked", "freeze", "withdrawing"))
            elif key == "earn_flex_pos":
                for r in body.get("rows", []):
                    self._hold(r, "asset", ("totalAmount",))
            elif key == "earn_locked_pos":
                for r in body.get("rows", []):
                    self._hold(r, "asset", ("amount",))

    def _hold(self, r: Any, akey: str, qkeys: tuple[str, ...], shadow: bool = False) -> None:
        if not isinstance(r, dict) or not isinstance(r.get(akey), str):
            return
        total = Decimal(0)
        for k in qkeys:
            d = _dec(r.get(k, "0"))
            if d is None:
                return
            total += d
        if total != 0:
            (self._spot_held if shadow else self.held).add(r[akey])

    def history(self) -> None:
        bc, h = self.bc, self.hist
        for key in ("deposits", "withdrawals"):
            ep = ENDPOINTS[key]

            def one(w, ep=ep, key=key):
                pages = self.paged(ep, window=w)
                for _, body in pages:
                    self._note_flows(key, body)
                self._see_assets(ep, pages)
                if self.last_status in ("skipped", "unsupported"):
                    return None
                return any(self._rows(ep, b) for _, b in pages)
            self.run_windows(bc.window_days[ep.window_key], one)
        if bc.futures_enabled:
            self._windowed(self.ep("fut_income"), bc.window_days["futures_income"])
        if bc.earn_enabled:
            ep = ENDPOINTS["earn_flex_rewards"]
            for t in FLEX_REWARD_TYPES:
                self._windowed(ep, bc.window_days[ep.window_key], scope=f"flexible:{t}", extra={"type": t})
            ep = ENDPOINTS["earn_locked_rewards"]
            self._windowed(ep, bc.window_days[ep.window_key], scope="locked")
        self.history_extended()

    def history_extended(self) -> None:
        """SPEC-003 WP-D endpoints (all VERIFY). Futures fills run after income: they need its symbols."""
        h = self.hist
        if self.on("convert"):
            ep = self.ep("convert_flow")
            self._windowed(ep, h.window_days[ep.hist_window_key])
        if self.on("dust"):
            self._windowed(self.ep("dribblet"), h.window_days["dribblet"])
        if self.on("transfer"):
            ep = self.ep("asset_transfer")
            for t in h.transfer_types:
                self._windowed(ep, h.window_days[ep.hist_window_key], scope=t, extra={"type": t})
        if self.on("dividend"):
            ep = self.ep("asset_dividend")
            self._windowed(ep, h.window_days[ep.hist_window_key])
        if self.on("earn_history") and self.bc.earn_enabled:
            for key in ("earn_flex_subs", "earn_flex_redeem", "earn_locked_subs", "earn_locked_redeem"):
                ep = self.ep(key)
                self._windowed(ep, h.window_days[ep.hist_window_key])
        if self.on("dci"):
            ep = self.ep("dci_positions")
            self._see_assets(ep, self.paged(ep))
        if self.on("fiat"):
            for key, scopes in (("fiat_orders", ("deposit", "withdrawal")), ("fiat_payments", ("buy", "sell"))):
                ep = self.ep(key)
                for t, scope in enumerate(scopes):
                    self._windowed(ep, h.window_days[ep.hist_window_key], scope=scope,
                                   extra={"transactionType": t})
        if self.on("futures_trades") and self.bc.futures_enabled:
            self._futures_trades()
        self._optional_history()

    def _futures_trades(self) -> None:
        ep = self.ep("fut_user_trades")
        syms = sorted(self.fut_symbols | set(self.hist.futures_symbols_extra))
        log.info("futures userTrades: %d symbols planned", len(syms))
        if not syms:
            self.sig.emit(endpoint=f"{ep.method} {ep.path}", scope="*", kind="history", params={},
                          status="skipped",
                          error=self._blocked() or "no futures symbols known (income and positions empty)")
            return
        for sym in syms:
            self._windowed(ep, self.hist.window_days[ep.hist_window_key], scope=sym,
                           extra={"symbol": sym})

    def _optional_history(self) -> None:
        """Off by default (hist.optional_products). Recorded raw with coverage; not normalised."""
        h = self.hist
        if "margin_trades" in h.optional_products:
            ep = self.ep("margin_trades")
            for sym in h.margin_symbols:
                self._windowed(ep, h.window_days[ep.hist_window_key], scope=sym, extra={"symbol": sym})
        if "margin_borrow_repay" in h.optional_products:
            ep = self.ep("margin_borrow_repay")
            for t in ("BORROW", "REPAY"):
                self._windowed(ep, h.window_days[ep.hist_window_key], scope=t, extra={"type": t})
        if "pay" in h.optional_products:
            ep = self.ep("pay_transactions")
            self._windowed(ep, h.window_days[ep.hist_window_key])
        if "eth_staking" in h.optional_products:
            for key in ("eth_staking", "eth_redemption", "eth_rewards"):
                ep = self.ep(key)
                self._windowed(ep, h.window_days[ep.hist_window_key])

    def _note_flows(self, key: str, rows: Any) -> None:
        if not isinstance(rows, list):
            return
        for r in rows:
            if not isinstance(r, dict):
                continue
            asset = r.get("coin")
            try:
                status = int(r.get("status"))
            except (TypeError, ValueError):
                continue
            if key == "deposits":
                ts, ok = r.get("insertTime"), status in DEPOSIT_FLOW_STATUS
            else:
                ts = parse_utc_text(r.get("completeTime") or r.get("applyTime"))
                ok = status in WITHDRAW_FLOW_STATUS
            if ok and isinstance(asset, str) and isinstance(ts, int):
                cur = self.flow_ts.setdefault(asset, [ts, ts])
                cur[0], cur[1] = min(cur[0], ts), max(cur[1], ts)

    def flow_klines(self) -> None:
        base = self.cfg.pricing.public_base_url
        for asset in sorted(self.flow_ts):
            if asset == "USDT" or f"{asset}USDT" not in self.ticker:
                continue
            lo, hi = self.flow_ts[asset]
            start = lo - lo % DAY_MS
            end = (hi - hi % DAY_MS) + DAY_MS - 1
            collect_klines(self.client, self.pub, base, f"{asset}USDT", start, end)

    def trades(self) -> None:
        """Spot myTrades per planned symbol (SPEC-003): discovery from every asset ever seen, a
        request budget instead of the old symbol/page limits, delisted pairs probed."""
        bc, h = self.bc, self.hist
        if self.client.has_credentials and not self.client.ban_error:
            self.exchange_symbols = collect_exchange_info(self.client, self.pub, bc.spot_base_url)
        assets = set(self.held) | self._spot_kept()
        if h.discover_from_history:
            assets |= self.assets_seen
        known = bool(self.exchange_symbols or self.ticker)
        if not known:
            log.warning("no exchangeInfo and no ticker: delisted-pair probing disabled")
        plan = plan_spot_symbols(assets=assets, quotes=bc.spot_trade_quotes, listed=self.exchange_symbols,
                                 ticker=self.ticker, extra_symbols=bc.spot_trade_symbols_extra,
                                 split=split_symbol, probe_delisted=h.probe_delisted and known)
        ep = ENDPOINTS["my_trades"]
        for sym in plan.unsplittable:
            self.sig.emit(endpoint=f"GET {ep.path}", scope=sym, kind="history",
                          params={"symbol": sym}, status="skipped",
                          error="cannot split symbol into base/quote using spot_trade_quotes")
        seen: set[str] = set()
        probed = 0
        for item in plan.items:
            if item.symbol in seen:
                continue
            seen.add(item.symbol)
            scope = f"{item.base}/{item.quote}"
            if probed >= bc.spot_trades_max_symbols:
                self.sig.emit(endpoint=f"GET {ep.path}", scope=scope, kind="history",
                              params={"symbol": item.symbol}, status="skipped",
                              error="spot_trades_max_symbols exceeded")
                continue
            probed += 1
            self._trades_for(ep, item.symbol, scope)
        log.info("spot trades: %d symbols planned, %d probed, %d requests used of budget %d",
                 len(seen), probed, self.requests, h.request_budget)

    def _spot_kept(self) -> set[str]:
        """Spot-held assets after LD-shadow stripping (only when the flexible fetch was ok)."""
        out = set()
        for a in self._spot_held:
            if self.flex_ok_assets is not None and a.startswith("LD") and a[2:] in self.flex_ok_assets:
                continue
            out.add(a)
        return out

    def _trades_for(self, ep: Endpoint, symbol: str, scope: str) -> None:
        params: dict[str, Any] = {"symbol": symbol, "limit": 1000}
        pages = 0
        while True:
            pages += 1
            res = self._call(ep, params)
            status, error, nxt, truncated = res.status, res.error, None, False
            if status == "ok":
                try:
                    rows = json.loads(res.text or "")
                    if not isinstance(rows, list):
                        raise ValueError
                    fid = next_trades_from_id(params, rows)
                    if fid is not None:
                        if pages >= self.bc.spot_trades_max_pages:
                            truncated = True
                        else:
                            nxt = {"symbol": symbol, "limit": 1000, "fromId": fid}
                except ValueError:
                    status, error = "error", "unexpected response shape"
            self.sig.emit(endpoint=f"GET {res.path}", scope=scope, kind="history", params=params,
                          status=status, http_status=res.http_status, body_text=res.text,
                          error=error, truncated=truncated)
            if nxt is None:
                return
            params = nxt


def collect_binance(cfg: AppConfig, client: BinanceClient, pub: RecordEmitter, sig: RecordEmitter,
                    now_ms: int, ticker_symbols: frozenset[str]) -> None:
    """Run every planned Binance request; one RawRecord each (skipped when blocked).

    Raises CollectAbort at the very end if HTTP 418 was seen (after SKIPPED records were written
    for everything not yet attempted)."""
    run = _Run(cfg, client, pub, sig, now_ms, ticker_symbols)
    if client.has_credentials and not client.ban_error:
        res = client.sync_time(cfg.binance.spot_base_url)
        pub.emit(endpoint="GET /api/v3/time", scope="server", kind="meta", params={},
                 status=res.status, http_status=res.http_status, body_text=res.text, error=res.error)
    check_read_only(cfg, client, sig)        # SPEC-003 3.2: before any other signed request
    run.balances()
    run.history()
    run.flow_klines()
    run.trades()
    if client.ban_error:
        raise CollectAbort(client.ban_error)
