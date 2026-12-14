"""Read-only Solana JSON-RPC client (SPEC-003 WP-F). One request per call, no batching.

The optional provider key is a secret: it may sit in the URL (path or query) or be substituted
for a `{api_key}` placeholder. It never reaches raw records, logs or error text: every response
text and error message passes through `scrub`.
"""
from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import parse_qsl, quote, urlsplit

from portfolio.net.http import HttpBanned, HttpClient, HttpTransportError
from portfolio.onchain.rpc import RpcResult

# The only methods this package sends (read-only; SPEC-003 section 3.2).
ALLOWED_METHODS = frozenset({"getSignaturesForAddress", "getTransaction"})
PLACEHOLDER = "{api_key}"
REDACTED = "REDACTED"
_LONG_TOKEN = re.compile(r"[A-Za-z0-9_-]{20,}")
# VERIFY: query parameter name used when a key is given and the URL has no placeholder
# (Helius-style `api-key`; other providers differ: use the placeholder instead).
KEY_QUERY_PARAM = "api-key"


MAX_TX_VERSION = 1     # highest transaction version the node should return (legacy, v0, v1)

class SolanaRpcClient:
    def __init__(self, rpc_url: str, api_key: str | None, http: HttpClient) -> None:
        self._http = http
        self._key = api_key or None
        if self._key and PLACEHOLDER in rpc_url:
            url = rpc_url.replace(PLACEHOLDER, self._key)
        elif self._key:
            url = rpc_url + ("&" if "?" in rpc_url else "?") + f"{KEY_QUERY_PARAM}={quote(self._key)}"
        else:
            url = rpc_url
        self._url = url
        self._id = 0
        # Everything that could be a secret: the key, the full URLs, and any long opaque path
        # segment or query value of the configured URL (providers embed keys there).
        sec: set[str] = {rpc_url, url}
        if self._key:
            sec.update({self._key, quote(self._key)})
        parts = urlsplit(url)
        sec.update(_LONG_TOKEN.findall(parts.path))
        sec.update(v for _, v in parse_qsl(parts.query) if len(v) >= 8)
        # longest first so a URL is replaced before the key inside it
        self._secrets = sorted((x for x in sec if x), key=len, reverse=True)

    def scrub(self, text: str) -> str:
        for s in self._secrets:
            text = text.replace(s, REDACTED)
        return text

    def call(self, method: str, params: list[Any]) -> RpcResult:
        if method not in ALLOWED_METHODS:
            raise ValueError(f"RPC method not allowed (read-only package): {method}")
        self._id += 1
        payload = {"jsonrpc": "2.0", "id": self._id, "method": method, "params": params}
        try:
            resp = self._http.request("POST", self._url, json_body=payload)
        except HttpBanned:
            return RpcResult(False, None, {"http": 418}, 418, None, None)
        except HttpTransportError as exc:
            return RpcResult(False, None, {"transport": self.scrub(str(exc))[:200]},
                             None, None, None)
        text = self.scrub(resp.text)
        if resp.status != 200:
            return RpcResult(False, None, {"http": resp.status}, resp.status, None, text)
        try:
            obj = json.loads(text)
        except ValueError:
            return RpcResult(False, None, {"parse": "invalid JSON"}, 200, None, text)
        if not isinstance(obj, dict):
            return RpcResult(False, None, {"parse": "unexpected response"}, 200, None, text)
        if obj.get("error") is not None:
            err = obj["error"] if isinstance(obj["error"], dict) else {"message": str(obj["error"])}
            return RpcResult(False, None, err, 200, obj, text)
        return RpcResult(True, obj.get("result"), None, 200, obj, text)

    def get_signatures(self, address: str, before: str | None, limit: int) -> RpcResult:
        # VERIFY: limit max 1000; results newest first; `before` is exclusive.
        cfg: dict[str, Any] = {"limit": limit, "commitment": "finalized"}
        if before:
            cfg["before"] = before
        return self.call("getSignaturesForAddress", [address, cfg])

    def get_transaction(self, signature: str) -> RpcResult:
        # encoding jsonParsed; maxSupportedTransactionVersion is a MAXIMUM. Verified live 2026-12-14: a wallet had a
        # version-1 transaction and the node refused it with -32015 until the limit was 1 (v0 and legacy still work).
        return self.call("getTransaction", [signature, {
            "encoding": "jsonParsed", "maxSupportedTransactionVersion": MAX_TX_VERSION,
            "commitment": "finalized"}])
