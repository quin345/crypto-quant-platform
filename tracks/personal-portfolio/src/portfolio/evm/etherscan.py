"""Etherscan V2 multichain client (SPEC-003 section 5, WP-E).

Every endpoint, parameter, limit and message text below is from memory: VERIFY on the first live
run. The API key travels in the query string, so it is redacted (`REDACTED`) from every string
this module returns: URLs stored in raw records, error texts and response bodies.
"""
from __future__ import annotations

import json
import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote, urlencode

from portfolio.net.http import HttpBanned, HttpClient, HttpTransportError

log = logging.getLogger("portfolio.evm.etherscan")

REDACTED = "REDACTED"
BASE_URL = "https://api.etherscan.io/v2/api"        # VERIFY
# VERIFY: account-module actions that list a wallet's history.
ACTIONS = ("txlist", "txlistinternal", "tokentx", "tokennfttx", "token1155tx")
# VERIFY: highest block number accepted as `endblock` when the head block cannot be read.
MAX_BLOCK = 999_999_999
# VERIFY: message fragments of "No transactions found" (an empty window, not an error).
_EMPTY_MARKERS = ("no transactions found", "no records found")
# VERIFY: message fragments meaning the chain / endpoint is not available on the key's plan.
_UNSUPPORTED_MARKERS = ("not supported for this chain", "api access is not supported",
                        "upgrade your api plan", "upgrade to a paid", "free api access",
                        "chain is not supported", "invalid chainid", "unsupported chain")
# VERIFY: rate-limit message fragments (returned with HTTP 200 and status "0").
_RATE_MARKERS = ("rate limit", "max calls per sec")


@dataclass(frozen=True)
class EtherscanResult:
    kind: str                       # ok | empty | unsupported | error
    rows: list[Any] | None          # list endpoints
    result: Any                     # raw `result` field (proxy calls return a string here)
    http_status: int | None
    text: str | None                # response text, key redacted
    error: str | None               # short, secret-free


class EtherscanClient:
    def __init__(self, base_url: str, api_key: str, http: HttpClient, *, max_retries: int,
                 sleep: Callable[[float], None]) -> None:
        self._base = base_url
        self._key = api_key
        self._http = http
        self._max_retries = max(0, max_retries)
        self._sleep = sleep

    # ---------------------------------------------------------------- redaction
    def redact(self, text: str | None) -> str | None:
        if text is None or not self._key:
            return text
        for variant in (self._key, quote(self._key, safe=""), quote(self._key)):
            if variant:
                text = text.replace(variant, REDACTED)
        return text

    def request_url(self, params: dict[str, Any]) -> str:
        """The request URL as stored in raw records: the key is shown as REDACTED."""
        return self._base + "?" + urlencode([*params.items(), ("apikey", REDACTED)])

    # ---------------------------------------------------------------- call
    def call(self, params: dict[str, Any]) -> EtherscanResult:
        query = [(k, str(v)) for k, v in params.items()] + [("apikey", self._key)]
        attempt = 0
        while True:
            try:
                resp = self._http.request("GET", self._base, query=query)
            except HttpBanned:
                return EtherscanResult("error", None, None, 418, None, "HTTP 418 (banned)")
            except HttpTransportError as exc:
                return EtherscanResult("error", None, None, None, None,
                                       f"transport error: {self.redact(str(exc))}"[:200])
            text = self.redact(resp.text)
            if resp.status != 200:
                return EtherscanResult("error", None, None, resp.status, text, f"HTTP {resp.status}")
            res = self._classify(resp.status, text or "")
            if res.kind == "error" and res.error and any(m in res.error.lower() for m in _RATE_MARKERS) \
                    and attempt < self._max_retries:
                self._sleep(min(30.0, 1.0 * (2 ** attempt)))
                attempt += 1
                continue
            return res

    def _classify(self, http_status: int, text: str) -> EtherscanResult:
        try:
            body = json.loads(text)
        except ValueError:
            return EtherscanResult("error", None, None, http_status, text, "response is not JSON")
        if not isinstance(body, dict):
            return EtherscanResult("error", None, None, http_status, text, "unexpected response shape")
        if "status" not in body:
            # proxy module: JSON-RPC style {"jsonrpc","id","result"} or {"error": {...}}.
            err = body.get("error")
            if err is not None:
                msg = str(err.get("message") if isinstance(err, dict) else err)[:160]
                return EtherscanResult(self._err_kind(msg), None, None, http_status, text, msg)
            return EtherscanResult("ok", None, body.get("result"), http_status, text, None)
        status, message, result = str(body.get("status")), str(body.get("message", "")), body.get("result")
        if status == "1" and isinstance(result, list):
            return EtherscanResult("ok", result, result, http_status, text, None)
        low = f"{message} {result if isinstance(result, str) else ''}".lower()
        if status == "0" and any(m in low for m in _EMPTY_MARKERS):
            return EtherscanResult("empty", [], [], http_status, text, None)
        detail = f"{message}: {result}" if isinstance(result, str) and result else message
        detail = (detail or "unexpected response")[:160]
        return EtherscanResult(self._err_kind(low), None, None, http_status, text, detail)

    @staticmethod
    def _err_kind(low: str) -> str:
        low = low.lower()
        return "unsupported" if any(m in low for m in _UNSUPPORTED_MARKERS) else "error"
