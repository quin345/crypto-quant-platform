"""collect_onchain: read-only JSON-RPC state collection (SPEC-002 sections 5.13, 5.6)."""
from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from portfolio.net.http import HttpClient, RecordEmitter, Transport
from portfolio.onchain import abi
from portfolio.onchain.rpc import STALE_BLOCK_MARKERS, RpcClient, RpcResult, classify
from portfolio.types import AppConfig, NetworkConfig, TokenConfig, WalletConfig

log = logging.getLogger("portfolio.onchain.collector")

MAX_DISCOVERED_TOKENS = 50
NO_BLOCK = "block number unavailable"


@dataclass
class OnchainResult:
    http_stats: dict[str, int] = field(default_factory=dict)
    aborted: list[str] = field(default_factory=list)     # networks without a usable block number
    errors: list[str] = field(default_factory=list)


def plan_log_chunks(block: int, discovery_blocks: int, max_range: int) -> list[tuple[int, int]]:
    start = max(0, block - discovery_blocks + 1)
    out, s = [], start
    while s <= block:
        e = min(s + max_range - 1, block)
        out.append((s, e))
        s = e + 1
    return out


def _rep(res: RpcResult) -> Any:
    return res.response if res.response is not None else {"error": res.error}


def _first_word(res: RpcResult) -> int | None:
    if not res.ok or not isinstance(res.result, str):
        return None
    try:
        w = abi.decode_words(res.result)
    except ValueError:
        return None
    return w[0] if w else None


def composite_status(results: list[RpcResult]) -> tuple[str, str | None, int | None]:
    """ok if any call ok; else unsupported if all unsupported; else error. -> (status, error, http)."""
    http = results[0].http_status if results else None
    if any(r.ok for r in results):
        return "ok", None, http
    stat = [classify(r) for r in results]
    if stat and all(s == "unsupported" for s, _ in stat):
        return "unsupported", stat[0][1], http
    return "error", (stat[0][1] if stat else "no calls"), http


class _Network:
    def __init__(self, net: NetworkConfig, wallets: list[WalletConfig], emit: RecordEmitter,
                 http: HttpClient) -> None:
        self.net, self.wallets, self.emit = net, wallets, emit
        self.rpc = RpcClient(net, http)
        self.block: int | None = None
        self.meta_done: set[str] = set()
        self.held: list[str] = []                      # tokens with balance > 0, first-seen order
        self.cfg_tokens = {t.address: t for t in net.tokens}
        self.pms = {m.position_manager for m in net.lp_managers}

    # ------------------------------------------------------------ emit helpers
    def _params(self, base: dict[str, Any], fb: bool = False) -> dict[str, Any]:
        p = {**base, "block": self.block}
        if fb:
            p["block_fallback"] = True
        return p

    def _skip(self, endpoint: str, scope: str, kind: str, base: dict[str, Any]) -> None:
        self.emit.emit(endpoint=endpoint, scope=scope, kind=kind, params=self._params(base),
                       status="skipped", error=NO_BLOCK)

    def _pinned(self, fn: Callable[[str], RpcResult]) -> tuple[RpcResult, bool]:
        res = fn(hex(self.block))  # type: ignore[arg-type]
        if not res.ok and any(m in res.message().lower() for m in STALE_BLOCK_MARKERS):
            return fn("latest"), True
        return res, False

    def _single(self, endpoint: str, scope: str, kind: str, base: dict[str, Any],
                fn: Callable[[str], RpcResult]) -> RpcResult | None:
        if self.block is None:
            self._skip(endpoint, scope, kind, base)
            return None
        res, fb = self._pinned(fn)
        status, err = classify(res)
        self.emit.emit(endpoint=endpoint, scope=scope, kind=kind, params=self._params(base, fb),
                       status=status, http_status=res.http_status, body_text=res.text, error=err)
        return res

    def _composite(self, endpoint: str, scope: str, kind: str, base: dict[str, Any],
                   calls: dict[str, RpcResult], fb: bool, status: str, err: str | None,
                   http: int | None, truncated: bool = False) -> None:
        body = json.dumps({"block": self.block, "calls": {k: _rep(v) for k, v in calls.items()}},
                          sort_keys=True)
        self.emit.emit(endpoint=endpoint, scope=scope, kind=kind, params=self._params(base, fb),
                       status=status, http_status=http, body_text=body, error=err,
                       truncated=truncated)

    # ------------------------------------------------------------ run
    def run(self) -> bool:
        key = self.net.key
        res = self.rpc.block_number()
        status, err = classify(res)
        block = None
        if status == "ok":
            try:
                block = int(res.result, 16)
            except (TypeError, ValueError):
                status, err = "error", "unparsable block number"
        self.emit.emit(endpoint="rpc:eth_blockNumber", scope=key, kind="meta",
                       params={"network": key}, status=status, http_status=res.http_status,
                       body_text=res.text, error=err)
        self.block = block
        for w in self.wallets:
            self._wallet(w)
        self._proxies()
        return block is not None

    def _base(self, w: WalletConfig, **extra: Any) -> dict[str, Any]:
        return {"network": self.net.key, "wallet_label": w.label, "address": w.address, **extra}

    def _wallet(self, w: WalletConfig) -> None:
        key = self.net.key
        self._single("rpc:eth_getBalance", f"{key}:{w.label}", "balance", self._base(w),
                     lambda t: self.rpc.get_balance(w.address, t))
        for tok in self.net.tokens:
            self._token_balance(w, tok.address, discovered=False)
        for tok in self.net.tokens:
            if tok.symbol is None or tok.decimals is None:
                self._meta(tok.address)
        for m in self.net.lp_managers:
            for tid in self._lp_enumerate(w, m):
                self._lp_position(w, m, tid)
        if self.net.discovery_blocks > 0:
            self._discovery(w)

    def _token_balance(self, w: WalletConfig, token: str, *, discovered: bool) -> None:
        base = {"network": self.net.key, "wallet_label": w.label, "address": w.address,
                "token": token, "discovered": discovered}
        res = self._single("rpc:erc20_balanceOf", f"{self.net.key}:{w.label}:{token}", "balance",
                           base, lambda t: self.rpc.eth_call(
                               token, abi.encode_call(abi.BALANCE_OF, w.address), t))
        if res is not None and (_first_word(res) or 0) > 0 and token not in self.held:
            self.held.append(token)

    def _meta(self, token: str) -> None:
        if token in self.meta_done:
            return
        self.meta_done.add(token)
        base = {"network": self.net.key, "token": token}
        scope = f"{self.net.key}:{token}"
        if self.block is None:
            self._skip("rpc:erc20_meta", scope, "meta", base)
            return
        sym, fb1 = self._pinned(lambda t: self.rpc.eth_call(token, abi.SYMBOL, t))
        dec, fb2 = self._pinned(lambda t: self.rpc.eth_call(token, abi.DECIMALS, t))
        st, err, http = composite_status([sym, dec])
        self._composite("rpc:erc20_meta", scope, "meta", base, {"symbol": sym, "decimals": dec},
                        fb1 or fb2, st, err, http)

    # ------------------------------------------------------------ LP
    def _lp_enumerate(self, w: WalletConfig, m) -> list[int]:
        base = self._base(w, protocol=m.protocol, position_manager=m.position_manager)
        scope = f"{self.net.key}:{w.label}:{m.protocol}"
        if self.block is None:
            self._skip("rpc:lp_enumerate", scope, "lp", base)
            return []
        fb = False
        bal, f = self._pinned(lambda t: self.rpc.eth_call(
            m.position_manager, abi.encode_call(abi.BALANCE_OF, w.address), t))
        fb |= f
        calls: dict[str, RpcResult] = {"balanceOf": bal}
        ids: list[int] = []
        n = _first_word(bal)
        failed = 0
        if n:
            for i in range(min(n, m.max_positions)):
                r, f = self._pinned(lambda t, i=i: self.rpc.eth_call(
                    m.position_manager, abi.encode_call(abi.TOKEN_OF_OWNER_BY_INDEX, w.address, i), t))
                fb |= f
                calls[f"tokenOfOwnerByIndex:{i}"] = r
                tid = _first_word(r)
                if tid is None:
                    failed += 1
                else:
                    ids.append(tid)
        if n is None and bal.ok:
            status, err, http = "error", "undecodable balanceOf result", bal.http_status
        else:
            status, err = classify(bal)
            http = bal.http_status
            if status == "ok" and failed:
                status, err = "error", f"tokenOfOwnerByIndex failed for {failed} position(s)"
        self._composite("rpc:lp_enumerate", scope, "lp", base, calls, fb, status, err, http,
                        truncated=bool(n and n > m.max_positions))
        return ids

    def _lp_position(self, w: WalletConfig, m, tid: int) -> None:
        pm = m.position_manager
        base = self._base(w, protocol=m.protocol, position_manager=pm, factory=m.factory,
                          token_id=str(tid))
        scope = f"{self.net.key}:{w.label}:{m.protocol}:{tid}"
        calls: dict[str, RpcResult] = {}
        fb = False

        def go(name: str, fn: Callable[[str], RpcResult]) -> RpcResult:
            nonlocal fb
            res, f = self._pinned(fn)
            fb |= f
            calls[name] = res
            return res

        pos = go("positions", lambda t: self.rpc.eth_call(pm, abi.encode_call(abi.POSITIONS, tid), t))
        words: list[int] | None = None
        if pos.ok and isinstance(pos.result, str):
            try:
                words = abi.decode_words(pos.result)
            except ValueError:
                words = None
            if words is not None and len(words) < 12:
                words = None
        if words is not None:
            token0, token1 = abi.word_to_address(words[2]), abi.word_to_address(words[3])
            fee, liquidity, owed0, owed1 = words[4], words[7], words[10], words[11]
            factory = m.factory
            if factory is None:
                fw = _first_word(go("factory", lambda t: self.rpc.eth_call(pm, abi.FACTORY, t)))
                factory = abi.word_to_address(fw) if fw is not None else None
            if factory:
                gp = go("getPool", lambda t: self.rpc.eth_call(
                    factory, abi.encode_call(abi.GET_POOL, token0, token1, fee), t))
                pw = _first_word(gp)
                pool = abi.word_to_address(pw) if pw is not None else None
                if pool and pool != abi.ZERO_ADDRESS:
                    go("slot0", lambda t: self.rpc.eth_call(pool, abi.SLOT0, t))
            if liquidity > 0 or owed0 > 0 or owed1 > 0:
                go("collect", lambda t: self.rpc.eth_call(
                    pm, abi.encode_call(abi.COLLECT, tid, w.address, abi.MAX_UINT128, abi.MAX_UINT128),
                    t, from_=w.address))
            for i, tok in enumerate((token0, token1)):
                c = self.cfg_tokens.get(tok)
                if c is None or c.symbol is None:
                    go(f"token{i}_symbol", lambda t, tok=tok: self.rpc.eth_call(tok, abi.SYMBOL, t))
                if c is None or c.decimals is None:
                    go(f"token{i}_decimals", lambda t, tok=tok: self.rpc.eth_call(tok, abi.DECIMALS, t))
            if factory:
                base = {**base, "factory": factory}
        if pos.ok and words is None:
            status, err = "error", "undecodable positions result"
        else:
            status, err = classify(pos)
        self._composite("rpc:lp_position", scope, "lp", base, calls, fb, status, err, pos.http_status)

    # ------------------------------------------------------------ discovery
    def _discovery(self, w: WalletConfig) -> None:
        key = self.net.key
        scope_base = f"{key}:{w.label}"
        if self.block is None:
            for d in ("in", "out"):
                self.emit.emit(endpoint="rpc:eth_getLogs", scope=f"{scope_base}:{d}",
                               kind="discovery",
                               params=self._base(w, direction=d, from_block=None, to_block=None),
                               status="skipped", error=NO_BLOCK)
            return
        topic = abi.pad_topic(w.address)
        found: dict[str, int] = {}
        stop = False
        for lo, hi in plan_log_chunks(self.block, self.net.discovery_blocks,
                                      self.net.logs_max_block_range):
            for d, topics in (("in", [abi.TRANSFER_TOPIC, None, topic]),
                              ("out", [abi.TRANSFER_TOPIC, topic])):
                params = self._base(w, direction=d, from_block=lo, to_block=hi)
                if stop:
                    self.emit.emit(endpoint="rpc:eth_getLogs", scope=f"{scope_base}:{d}",
                                   kind="discovery", params=params, status="skipped",
                                   error="eth_getLogs unsupported on this network")
                    continue
                res = self.rpc.get_logs(lo, hi, topics)
                status, err = classify(res)
                if status == "ok" and not isinstance(res.result, list):
                    status, err = "error", "unexpected eth_getLogs result"
                self.emit.emit(endpoint="rpc:eth_getLogs", scope=f"{scope_base}:{d}",
                               kind="discovery", params=params, status=status,
                               http_status=res.http_status, body_text=res.text, error=err)
                if status == "unsupported":
                    stop = True
                elif status == "ok":
                    for lg in res.result:
                        self._note_log(lg, found)
        ranked = sorted(found.items(), key=lambda kv: (-kv[1], kv[0]))[:MAX_DISCOVERED_TOKENS]
        for token, _ in ranked:
            self._token_balance(w, token, discovered=True)
            self._meta(token)

    def _note_log(self, lg: Any, found: dict[str, int]) -> None:
        if not isinstance(lg, dict) or not isinstance(lg.get("topics"), list) or len(lg["topics"]) != 3:
            return   # 4 topics = ERC-721 Transfer
        addr = lg.get("address")
        if not isinstance(addr, str):
            return
        addr = addr.lower()
        if addr in self.cfg_tokens or addr in self.pms:
            return
        try:
            blk = int(lg.get("blockNumber", "0x0"), 16)
        except (TypeError, ValueError):
            blk = 0
        found[addr] = max(found.get(addr, -1), blk)

    # ------------------------------------------------------------ proxies
    def _proxies(self) -> None:
        if not self.net.check_proxies:
            return
        for token in self.held:
            base = {"network": self.net.key, "token": token}
            scope = f"{self.net.key}:{token}"
            imp, f1 = self._pinned(lambda t: self.rpc.get_storage_at(token, abi.EIP1967_IMPL_SLOT, t))
            bea, f2 = self._pinned(lambda t: self.rpc.get_storage_at(token, abi.EIP1967_BEACON_SLOT, t))
            st, err, http = composite_status([imp, bea])
            self._composite("rpc:eip1967_check", scope, "contract_check", base,
                            {"impl": imp, "beacon": bea}, f1 or f2, st, err, http)


def collect_onchain(cfg: AppConfig, emit: RecordEmitter, *, transport: Transport | None = None,
                    sleep: Callable[[float], None] = time.sleep) -> OnchainResult:
    out = OnchainResult()
    stats = {"requests": 0, "retries": 0, "http_429": 0, "http_5xx": 0, "transport_errors": 0}
    for key, net in cfg.networks.items():
        wallets = [w for w in cfg.wallets if key in w.networks]
        if not wallets:
            continue
        http = HttpClient(min_interval_ms=net.min_interval_ms, max_retries=net.max_retries,
                          timeout_s=net.timeout_s, transport=transport, sleep=sleep)
        try:
            if not _Network(net, wallets, emit, http).run():
                out.aborted.append(f"rpc:{key}")
        except Exception as exc:  # noqa: BLE001 - one network must never abort the others (AC11)
            msg = str(exc).replace(net.rpc_url, "<rpc>")[:160]
            log.error("network %s failed: %s", key, msg)
            out.errors.append(f"rpc:{key}: {type(exc).__name__}: {msg}")
        for k, v in http.stats.items():
            stats[k] += v
    out.http_stats = stats
    return out
