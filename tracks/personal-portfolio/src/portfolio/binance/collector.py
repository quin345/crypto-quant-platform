"""collect_binance: signed Binance requests -> RawRecords (SPEC-002 sections 5.12, 5.6)."""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

from portfolio.binance.client import ApiResult, BinanceClient
from portfolio.binance.endpoints import (
    DAY_MS, ENDPOINTS, FLEX_REWARD_TYPES, Endpoint, extract_rows, initial_params,
    next_page_params, next_trades_from_id, plan_windows,
)
from portfolio.binance.public import collect_klines
from portfolio.net.http import RecordEmitter
from portfolio.types import AppConfig, CollectAbort

log = logging.getLogger("portfolio.binance.collector")

DEPOSIT_FLOW_STATUS = {0, 1, 6, 8}        # success or pending (VERIFY)
WITHDRAW_FLOW_STATUS = {0, 2, 4, 6}       # pending or completed (VERIFY)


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

    # ------------------------------------------------------------ signed paging
    def _base(self, ep: Endpoint) -> str:
        return self.bc.spot_base_url if ep.base == "spot" else self.bc.futures_base_url

    def paged(self, ep: Endpoint, *, window: tuple[int, int] | None = None, scope: str | None = None,
              extra: dict[str, Any] | None = None) -> list[tuple[Any, Any]]:
        """Fetch all pages of one endpoint/window. Returns [(record, parsed body)] for ok pages."""
        params = {**(extra or {}), **initial_params(ep, window)}
        pages, out = 0, []
        while True:
            pages += 1
            res: ApiResult = self.client.signed_request(
                ep.method, self._base(ep), ep.path, params, fallback_path=ep.fallback_path)
            status, error, body, truncated, nxt = res.status, res.error, None, False, None
            if status == "ok":
                try:
                    body = json.loads(res.text or "")
                except ValueError:
                    status, error = "error", "invalid JSON in response"
            if status == "ok" and ep.paging != "none":
                rows = extract_rows(ep.paging, body)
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
            self.paged(ENDPOINTS["fut_account"])
            self.paged(ENDPOINTS["fut_positions"])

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
        bc = self.bc
        for key in ("deposits", "withdrawals"):
            ep = ENDPOINTS[key]
            for w in plan_windows(self.now_ms, bc.history_lookback_days, bc.window_days[ep.window_key]):
                for _, body in self.paged(ep, window=w):
                    self._note_flows(key, body)
        if bc.futures_enabled:
            ep = ENDPOINTS["fut_income"]
            for w in plan_windows(self.now_ms, bc.history_lookback_days, bc.window_days[ep.window_key]):
                self.paged(ep, window=w)
        if bc.earn_enabled:
            ep = ENDPOINTS["earn_flex_rewards"]
            for t in FLEX_REWARD_TYPES:
                for w in plan_windows(self.now_ms, bc.history_lookback_days,
                                      bc.window_days[ep.window_key]):
                    self.paged(ep, window=w, scope=f"flexible:{t}", extra={"type": t})
            ep = ENDPOINTS["earn_locked_rewards"]
            for w in plan_windows(self.now_ms, bc.history_lookback_days, bc.window_days[ep.window_key]):
                self.paged(ep, window=w, scope="locked")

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
        bc = self.bc
        held = set(self.held) | self._spot_kept()
        cands: dict[str, tuple[str, str]] = {}
        for a in held:
            for q in bc.spot_trade_quotes:
                if a != q and f"{a}{q}" in self.ticker:
                    cands[f"{a}{q}"] = (a, q)
        ep = ENDPOINTS["my_trades"]
        unsplittable = []
        extras: list[tuple[str, str, str]] = []
        for sym in bc.spot_trade_symbols_extra:
            sp = split_symbol(sym, bc.spot_trade_quotes)
            if sp is None:
                unsplittable.append(sym)
            else:
                extras.append((sym, *sp))
                cands.pop(sym, None)
        for sym in sorted(set(unsplittable)):
            self.sig.emit(endpoint=f"GET {ep.path}", scope=sym, kind="history",
                          params={"symbol": sym}, status="skipped",
                          error="cannot split symbol into base/quote using spot_trade_quotes")
        order = sorted({e[0]: e for e in extras}.values()) + \
            [(s, b, q) for s, (b, q) in sorted(cands.items())]
        for i, (sym, base, quote) in enumerate(order):
            scope = f"{base}/{quote}"
            if i >= bc.spot_trades_max_symbols:
                self.sig.emit(endpoint=f"GET {ep.path}", scope=scope, kind="history",
                              params={"symbol": sym}, status="skipped",
                              error="spot_trades_max_symbols exceeded")
                continue
            self._trades_for(ep, sym, scope)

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
            res = self.client.signed_request(ep.method, self._base(ep), ep.path, params)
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
    run.balances()
    run.history()
    run.flow_klines()
    run.trades()
    if client.ban_error:
        raise CollectAbort(client.ban_error)
