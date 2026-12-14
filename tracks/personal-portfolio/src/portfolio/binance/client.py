"""Binance HTTP client: HMAC signing, time sync, error classification (SPEC-002 section 5.12.1).

Secrets: the api key goes only into the X-MBX-APIKEY header; the secret only into the HMAC.
Neither, nor timestamps/signatures, is ever returned in an ApiResult or logged.
"""
from __future__ import annotations

import dataclasses
import hashlib
import hmac
import json
import logging
import re
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from portfolio.net.http import HttpBanned, HttpClient, HttpResponse, HttpTransportError
from portfolio.types import BinanceConfig, BinanceCredentials

log = logging.getLogger("portfolio.binance.client")

SPOT_WEIGHT_LIMIT_1M = 6000          # VERIFY
WEIGHT_THROTTLE_SHARE = 0.8
AUTH_CODES = frozenset({-2014, -2015, -1022})   # VERIFY
CLOCK_CODE = -1021
_IPV4 = re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}\b")


@dataclass(frozen=True)
class ApiResult:
    status: str                      # RawStatus value: ok | error | skipped
    http_status: int | None
    text: str | None
    error: str | None
    path: str                        # path actually used (futures v3 -> v2 fallback)
    code: int | None = None          # Binance error code, if any


def sign(secret: str, query: str) -> str:
    return hmac.new(secret.encode(), query.encode(), hashlib.sha256).hexdigest()


def _qstr(v: Any) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    return str(v)


def to_query(params: Mapping[str, Any]) -> list[tuple[str, str]]:
    return [(k, _qstr(v)) for k, v in params.items()]


def build_signed_query(params: Mapping[str, Any], *, recv_window_ms: int, timestamp_ms: int,
                       secret: str) -> list[tuple[str, str]]:
    """params + recvWindow + timestamp + signature, in that order (signature last)."""
    from urllib.parse import urlencode
    q = to_query(params) + [("recvWindow", str(recv_window_ms)), ("timestamp", str(timestamp_ms))]
    return q + [("signature", sign(secret, urlencode(q)))]


def _parse_error(text: str) -> tuple[int | None, str]:
    try:
        obj = json.loads(text)
    except ValueError:
        return None, ""
    if isinstance(obj, dict):
        code = obj.get("code")
        msg = obj.get("msg")
        return (code if isinstance(code, int) else None), (msg if isinstance(msg, str) else "")
    return None, ""


class BinanceClient:
    def __init__(self, cfg: BinanceConfig, creds: BinanceCredentials | None, http: HttpClient, *,
                 clock_ms: Callable[[], int],
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self._cfg = cfg
        self._creds = creds
        self._http = http
        self._clock_ms = clock_ms
        self._sleep = sleep
        self.offset_ms = 0
        self.ban_error: str | None = None     # set on HTTP 418; blocks everything afterwards
        # Auth failures: a refusal on the spot/sapi host (bad key, IP not allowed) blocks every signed call; a refusal on
        # the futures host only (key without the Futures permission) blocks futures calls and must not stop spot,
        # wallet and earn history. Key '*' = global.
        self._auth_errors: dict[str, str] = {}

    @property
    def has_credentials(self) -> bool:
        return self._creds is not None

    @property
    def auth_error(self) -> str | None:
        """The first recorded auth failure on any host, or None (kept for callers that ask 'is any host refused')."""
        return next(iter(self._auth_errors.values()), None)

    def auth_error_for(self, base_url: str) -> str | None:
        return self._auth_errors.get("*") or self._auth_errors.get(base_url.rstrip("/"))

    # ------------------------------------------------------------------ helpers
    def _throttle(self, resp: HttpResponse) -> None:
        raw = resp.headers.get("x-mbx-used-weight-1m")
        try:
            used = int(raw) if raw is not None else 0
        except ValueError:
            return
        if used > WEIGHT_THROTTLE_SHARE * SPOT_WEIGHT_LIMIT_1M:
            now = self._clock_ms()
            wait = (60_000 - now % 60_000) / 1000.0 + 0.5
            log.info("binance weight %d near limit; sleeping %.1fs", used, wait)
            self._sleep(wait)

    def _scrub(self, resp: HttpResponse) -> HttpResponse:
        """Defence in depth (SPEC-003 A4): a response that echoes the key or secret never reaches a
        raw record, an error text or a log."""
        if self._creds is None:
            return resp
        text = resp.text
        for secret in (self._creds.api_key, self._creds.api_secret):
            if secret and secret in text:
                text = text.replace(secret, "REDACTED")
        return resp if text is resp.text else dataclasses.replace(resp, text=text)

    def _classify(self, resp: HttpResponse, path: str, *, signed: bool) -> ApiResult:
        if resp.status == 200:
            return ApiResult("ok", 200, resp.text, None, path)
        code, msg = _parse_error(resp.text)
        if signed and 400 <= resp.status < 500 and code in AUTH_CODES:
            err = f"auth failed (code {code}): check key, IP whitelist, permissions"
        elif code is not None or msg:
            err = f"HTTP {resp.status} code {code}: {_IPV4.sub('<ip>', msg)[:200]}"
        else:
            err = f"HTTP {resp.status}"
        return ApiResult("error", resp.status, resp.text, err, path, code)

    def _ban(self, path: str) -> ApiResult:
        self.ban_error = "HTTP 418: IP banned by Binance; stop and wait before retrying"
        return ApiResult("error", 418, None, self.ban_error, path, None)

    def _send(self, method: str, url: str, query: list[tuple[str, str]], path: str,
              headers: Mapping[str, str] | None, *, signed: bool) -> ApiResult:
        try:
            resp = self._http.request(method, url, query=query, headers=headers)
        except HttpBanned:
            return self._ban(path)
        except HttpTransportError as exc:
            return ApiResult("error", None, None, f"transport error: {str(exc)[:160]}", path)
        self._throttle(resp)
        return self._classify(self._scrub(resp), path, signed=signed)

    # ------------------------------------------------------------------ public API
    def public_request(self, base_url: str, path: str, params: Mapping[str, Any],
                       method: str = "GET") -> ApiResult:
        if self.ban_error:
            return ApiResult("skipped", None, None, self.ban_error, path)
        return self._send(method, base_url.rstrip("/") + path, to_query(params), path, None,
                          signed=False)

    def sync_time(self, base_url: str) -> ApiResult:
        """GET /api/v3/time; sets offset = serverTime - local. Failure -> offset 0 + warning."""
        res = self.public_request(base_url, "/api/v3/time", {})
        offset = None
        if res.status == "ok" and res.text:
            try:
                server = int(json.loads(res.text)["serverTime"])
                offset = server - self._clock_ms()
            except (ValueError, KeyError, TypeError):
                offset = None
        if offset is None:
            log.warning("binance time sync failed; using offset 0")
            self.offset_ms = 0
        else:
            self.offset_ms = offset
        return res

    def _signed_once(self, method: str, base_url: str, path: str,
                     params: Mapping[str, Any]) -> ApiResult:
        assert self._creds is not None
        query = build_signed_query(params, recv_window_ms=self._cfg.recv_window_ms,
                                   timestamp_ms=self._clock_ms() + self.offset_ms,
                                   secret=self._creds.api_secret)
        res = self._send(method, base_url.rstrip("/") + path, query, path,
                         {"X-MBX-APIKEY": self._creds.api_key}, signed=True)
        return res

    def signed_request(self, method: str, base_url: str, path: str, params: Mapping[str, Any],
                       *, fallback_path: str | None = None) -> ApiResult:
        """All params travel in the query string (also for POST), body empty. VERIFY."""
        if self.ban_error:
            return ApiResult("skipped", None, None, self.ban_error, path)
        if self._creds is None:
            return ApiResult("skipped", None, None, "no credentials", path)
        refused = self._auth_errors.get("*") or self._auth_errors.get(base_url.rstrip("/"))
        if refused:
            return ApiResult("skipped", None, None, refused, path)
        res = self._signed_once(method, base_url, path, params)
        if res.http_status == 404 and fallback_path:
            path = fallback_path
            res = self._signed_once(method, base_url, path, params)
        if res.code == CLOCK_CODE:
            # Resync is an unplanned helper request: deliberately not written as a raw record.
            self.sync_time(self._cfg.spot_base_url)
            if not self.ban_error:
                res = self._signed_once(method, base_url, path, params)
        if res.status == "error" and res.code in AUTH_CODES and res.error and \
                res.error.startswith("auth failed"):
            host = base_url.rstrip("/")
            is_spot = host == self._cfg.spot_base_url.rstrip("/")
            self._auth_errors["*" if is_spot else host] = res.error
        return res
