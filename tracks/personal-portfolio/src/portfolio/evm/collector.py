"""collect_evm: Etherscan V2 wallet history, one raw record per request (SPEC-003 WP-E).

Per wallet x chain x action the planner starts with one block window [start_block, head]. A
response that reaches `result_cap` rows is NOT stored: the window is bisected until every
sub-window is below the cap, so each transaction lands in exactly one stored record. A single
block that still hits the cap is stored with truncated=True. Windows are disjoint and ascending,
so no transaction is fetched twice. One RawRecord (hence one coverage row) per stored window.
Every Etherscan parameter and limit is VERIFY (see etherscan.py).
"""
from __future__ import annotations

import logging
import math
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from portfolio.evm.etherscan import ACTIONS, MAX_BLOCK, EtherscanClient, EtherscanResult
from portfolio.net.http import HttpClient, RecordEmitter, Transport
from portfolio.types import AppConfig, EvmChain, WalletConfig

log = logging.getLogger("portfolio.evm.collector")

NO_KEY = "no Etherscan API key (set the key_env variable or add it to the data-root .env)"
BUDGET = "request budget exhausted (evm.max_requests)"
HEAD_ENDPOINT = "etherscan:proxy:eth_blockNumber"      # VERIFY


@dataclass
class EvmResult:
    http_stats: dict[str, int] = field(default_factory=dict)
    requests: int = 0
    errors: list[str] = field(default_factory=list)


class _Run:
    def __init__(self, cfg: AppConfig, emit: RecordEmitter, client: EtherscanClient | None) -> None:
        self.cfg, self.emit, self.client = cfg, emit, client
        self.evm = cfg.evm
        self.requests = 0
        self.unsupported: dict[str, str] = {}       # chain name -> reason (no further requests)

    # ------------------------------------------------------------ helpers
    def _params(self, ch: EvmChain, w: WalletConfig, module: str, action: str,
                start: int | None = None, end: int | None = None) -> dict[str, Any]:
        p: dict[str, Any] = {"chainid": ch.chain_id, "module": module, "action": action}
        if module == "account":
            p.update({"address": w.address, "startblock": start, "endblock": end, "page": 1,
                      "offset": self.evm.result_cap, "sort": "asc"})
        return p

    def _record(self, ch: EvmChain, w: WalletConfig, action: str, module: str,
                start: int | None, end: int | None, status: str, *, res: EtherscanResult | None = None,
                error: str | None = None, truncated: bool = False) -> None:
        req = self._params(ch, w, module, action, start, end)
        shown = {**req, "request_url": self._url(req)}
        # raw params: addresses are public; the key never appears (the URL shows REDACTED).
        shown.update({"chain": ch.name, "wallet_label": w.label, "native_symbol": ch.native_symbol})
        if module == "account":
            endpoint, scope, kind = f"etherscan:{action}", f"{ch.name}:{w.label}:{action}", "history"
        else:
            endpoint, scope, kind = HEAD_ENDPOINT, f"{ch.name}", "meta"
            shown.pop("address", None)
        self.emit.emit(endpoint=endpoint, scope=scope, kind=kind, params=shown, status=status,
                       http_status=res.http_status if res else None,
                       body_text=res.text if res else None, error=error, truncated=truncated)

    def _url(self, req: dict[str, Any]) -> str:
        if self.client is not None:
            return self.client.request_url(req)
        from portfolio.evm.etherscan import REDACTED
        return self.evm.base_url + "?apikey=" + REDACTED

    def _spent(self) -> bool:
        return self.requests >= self.evm.max_requests

    def _call(self, params: dict[str, Any]) -> EtherscanResult:
        assert self.client is not None
        self.requests += 1
        return self.client.call(params)

    def _chain_msg(self, ch: EvmChain, res: EtherscanResult) -> str:
        return (f"chain {ch.name} (chainid {ch.chain_id}) is not available to this Etherscan key "
                f"or plan: {res.error}")[:300]

    # ------------------------------------------------------------ plan
    def run(self) -> None:
        for w in self.cfg.wallets:
            for ch in self.evm.chains:
                # A wallet that lists its networks is queried only on those chains; no list = every [evm.chains] entry.
                if w.networks and ch.name not in w.networks:
                    continue
                self._wallet_chain(w, ch)

    def _wallet_chain(self, w: WalletConfig, ch: EvmChain) -> None:
        start = self.evm.start_block
        if self.client is None:
            for a in ACTIONS:
                self._record(ch, w, a, "account", start, None, "skipped", error=NO_KEY)
            return
        head = self._head(ch, w)
        if head is None:                      # chain unsupported: no request for any action
            msg = self.unsupported[ch.name]
            for a in ACTIONS:
                self._record(ch, w, a, "account", start, None, "unsupported", error=msg)
            return
        for a in ACTIONS:
            if ch.name in self.unsupported:
                self._record(ch, w, a, "account", start, head, "unsupported",
                             error=self.unsupported[ch.name])
            else:
                self._action(w, ch, a, start, head)

    def _head(self, ch: EvmChain, w: WalletConfig) -> int | None:
        """Latest block of the chain; MAX_BLOCK if it cannot be read; None if chain unsupported."""
        if ch.name in self.unsupported:
            return None
        if self._spent():
            return MAX_BLOCK
        res = self._call(self._params(ch, w, "proxy", "eth_blockNumber"))
        if res.kind == "unsupported":
            self.unsupported[ch.name] = self._chain_msg(ch, res)
            self._record(ch, w, "eth_blockNumber", "proxy", None, None, "unsupported", res=res,
                         error=self.unsupported[ch.name])
            return None
        head = None
        if res.kind == "ok" and isinstance(res.result, str):
            try:
                head = int(res.result, 16)
            except ValueError:
                head = None
        self._record(ch, w, "eth_blockNumber", "proxy", None, None,
                     "ok" if head is not None else "error", res=res,
                     error=None if head is not None else (res.error or "unparsable block number"))
        return head if head is not None else MAX_BLOCK

    def _action(self, w: WalletConfig, ch: EvmChain, action: str, start: int, head: int) -> None:
        cap = self.evm.result_cap
        stack: list[tuple[int, int]] = [(start, max(start, head))]
        while stack:
            s, e = stack.pop()
            if self._spent():
                self._record(ch, w, action, "account", s, e, "skipped", error=BUDGET)
                continue
            res = self._call(self._params(ch, w, "account", action, s, e))
            if res.kind in ("ok", "empty"):
                n = len(res.rows or [])
                if n >= cap and s < e:
                    mid = (s + e) // 2
                    stack.append((mid + 1, e))      # right half later
                    stack.append((s, mid))
                    continue
                self._record(ch, w, action, "account", s, e, "ok", res=res, truncated=n >= cap)
            elif res.kind == "unsupported":
                self.unsupported[ch.name] = self._chain_msg(ch, res)
                self._record(ch, w, action, "account", s, e, "unsupported", res=res,
                             error=self.unsupported[ch.name])
            else:
                self._record(ch, w, action, "account", s, e, "error", res=res, error=res.error)


def collect_evm(cfg: AppConfig, emit: RecordEmitter, api_key: str | None, *,
                transport: Transport | None = None,
                sleep: Callable[[float], None] = time.sleep) -> EvmResult:
    evm = cfg.evm
    client: EtherscanClient | None = None
    http: HttpClient | None = None
    if api_key:
        http = HttpClient(min_interval_ms=math.ceil(1000.0 / evm.rate_per_sec),
                          max_retries=evm.max_retries, timeout_s=evm.timeout_s,
                          transport=transport, sleep=sleep)
        client = EtherscanClient(evm.base_url, api_key, http, max_retries=evm.max_retries,
                                 sleep=sleep)
    run = _Run(cfg, emit, client)
    run.run()
    return EvmResult(http_stats=dict(http.stats) if http else {}, requests=run.requests,
                     errors=list(emit.errors))
