"""Read-only JSON-RPC client (SPEC-002 section 5.13.1). One request per call, no batching."""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from portfolio.net.http import HttpBanned, HttpClient, HttpTransportError
from portfolio.types import NetworkConfig

STALE_BLOCK_MARKERS = ("header not found", "missing trie node")
# The only methods this package ever sends (SPEC-002 section 8.1: read-only).
ALLOWED_METHODS = frozenset({"eth_blockNumber", "eth_getBalance", "eth_call", "eth_getLogs",
                             "eth_getStorageAt"})


@dataclass(frozen=True)
class RpcResult:
    ok: bool
    result: Any
    error: dict | None           # JSON-RPC error object, or {"http": status} / {"transport": msg}
    http_status: int | None
    response: dict | None        # full parsed JSON-RPC response (stored in raw)
    text: str | None             # exact response text

    def message(self) -> str:
        e = self.error or {}
        if e.get("message"):
            return str(e["message"])
        if e.get("transport"):
            return f"transport error: {e['transport']}"
        if "http" in e:
            return f"HTTP {e['http']}"
        return str(e) if e else ""


def classify(res: RpcResult, *, require_value: bool = True) -> tuple[str, str | None]:
    """-> (RawStatus value, error text). 403 or -32601 -> unsupported."""
    if res.ok:
        if require_value and res.result is None:
            return "error", "null result"
        return "ok", None
    err = res.error or {}
    if res.http_status == 403 or err.get("http") == 403 or err.get("code") == -32601:
        return "unsupported", res.message()[:200] or "unsupported"
    return "error", res.message()[:200] or "error"


class RpcClient:
    def __init__(self, network: NetworkConfig, http: HttpClient) -> None:
        self._net = network
        self._http = http
        self._id = 0

    def _scrub(self, msg: str) -> str:
        return msg.replace(self._net.rpc_url, "<rpc>")[:200]

    def call(self, method: str, params: list[Any]) -> RpcResult:
        if method not in ALLOWED_METHODS:
            raise ValueError(f"RPC method not allowed (read-only package): {method}")
        self._id += 1
        payload = {"jsonrpc": "2.0", "id": self._id, "method": method, "params": params}
        try:
            resp = self._http.request("POST", self._net.rpc_url, json_body=payload)
        except HttpBanned:
            return RpcResult(False, None, {"http": 418}, 418, None, None)
        except HttpTransportError as exc:
            return RpcResult(False, None, {"transport": self._scrub(str(exc))}, None, None, None)
        if resp.status != 200:
            return RpcResult(False, None, {"http": resp.status}, resp.status, None, resp.text)
        try:
            obj = json.loads(resp.text)
        except ValueError:
            return RpcResult(False, None, {"parse": "invalid JSON"}, 200, None, resp.text)
        if not isinstance(obj, dict):
            return RpcResult(False, None, {"parse": "unexpected response"}, 200, None, resp.text)
        if "error" in obj and obj["error"] is not None:
            err = obj["error"] if isinstance(obj["error"], dict) else {"message": str(obj["error"])}
            return RpcResult(False, None, err, 200, obj, resp.text)
        return RpcResult(True, obj.get("result"), None, 200, obj, resp.text)

    def block_number(self) -> RpcResult:
        return self.call("eth_blockNumber", [])

    def eth_call(self, to: str, data: str, block: int | str, from_: str | None = None) -> RpcResult:
        tx: dict[str, str] = {"to": to, "data": data}
        if from_:
            tx["from"] = from_
        return self.call("eth_call", [tx, block if isinstance(block, str) else hex(block)])

    def get_balance(self, address: str, block: int | str) -> RpcResult:
        return self.call("eth_getBalance", [address, block if isinstance(block, str) else hex(block)])

    def get_storage_at(self, address: str, slot: str, block: int | str) -> RpcResult:
        return self.call("eth_getStorageAt",
                         [address, slot, block if isinstance(block, str) else hex(block)])

    def get_logs(self, from_block: int, to_block: int, topics: list[Any]) -> RpcResult:
        return self.call("eth_getLogs", [{"fromBlock": hex(from_block), "toBlock": hex(to_block),
                                          "topics": topics}])
