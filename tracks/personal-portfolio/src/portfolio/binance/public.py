"""Binance public market data: ticker and daily klines (SPEC-002 section 5.12.2)."""
from __future__ import annotations

import json
from collections.abc import Mapping

from portfolio.binance.client import BinanceClient
from portfolio.binance.endpoints import DAY_MS
from portfolio.net.http import RecordEmitter

KLINE_LIMIT = 1000
_MAX_KLINE_PAGES = 20


def parse_ticker_symbols(text: str | None) -> frozenset[str]:
    try:
        body = json.loads(text or "")
    except ValueError:
        return frozenset()
    if not isinstance(body, list):
        return frozenset()
    return frozenset(r["symbol"] for r in body if isinstance(r, dict) and isinstance(r.get("symbol"), str))


def _emit(client_res, pub: RecordEmitter, endpoint: str, scope: str, kind: str,
          params: Mapping, window=None):
    return pub.emit(endpoint=endpoint, scope=scope, kind=kind, params=params,
                    status=client_res.status, http_status=client_res.http_status,
                    body_text=client_res.text, error=client_res.error, window=window)


def collect_ticker(client: BinanceClient, pub: RecordEmitter, base_url: str) -> frozenset[str]:
    res = client.public_request(base_url, "/api/v3/ticker/price", {})
    _emit(res, pub, "GET /api/v3/ticker/price", "all", "price", {})
    return parse_ticker_symbols(res.text) if res.status == "ok" else frozenset()


def collect_klines(client: BinanceClient, pub: RecordEmitter, base_url: str, symbol: str,
                   start_ms: int, end_ms: int) -> None:
    """1d klines for [start_ms, end_ms]; pages while a response holds a full 1000 rows."""
    cur = start_ms
    for _ in range(_MAX_KLINE_PAGES):
        if cur > end_ms:
            return
        params = {"symbol": symbol, "interval": "1d", "startTime": cur, "endTime": end_ms,
                  "limit": KLINE_LIMIT}
        res = client.public_request(base_url, "/api/v3/klines", params)
        _emit(res, pub, "GET /api/v3/klines", symbol, "price", params, window=(start_ms, end_ms))
        if res.status != "ok":
            return
        try:
            rows = json.loads(res.text or "")
            if not isinstance(rows, list) or len(rows) < KLINE_LIMIT:
                return
            cur = int(rows[-1][0]) + DAY_MS
        except (ValueError, TypeError, IndexError):
            return
