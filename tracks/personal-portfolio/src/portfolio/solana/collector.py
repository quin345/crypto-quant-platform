"""collect_solana: transaction history of the owner's Solana wallets (SPEC-003 WP-F).

Per wallet, two phases, each ending in one summary record (= one coverage row):
  1. signatures: `getSignaturesForAddress` paged by `before` until exhausted, the configured
     start date, or the page cap (TRUNCATED);
  2. transactions: `getTransaction` once per signature, one raw record per transaction.
Resume: signatures already stored as ok transaction records (`known`) are not fetched again.
A per-run request budget bounds both phases; the remainder is SKIPPED with a reason.
Every RPC parameter, limit and endpoint assumption is VERIFY (SPEC-003 header).
"""
from __future__ import annotations

import datetime
import json
import logging
import os
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from portfolio.net.http import HttpClient, RecordEmitter, Transport
from portfolio.onchain.rpc import RpcResult, classify
from portfolio.solana.rpc import SolanaRpcClient
from portfolio.types import AppConfig, RawRecord, SolanaWalletConfig

log = logging.getLogger("portfolio.solana.collector")

EP_SIGNATURES = "rpc:solana_signatures"          # per wallet summary, kind history
EP_TX = "rpc:solana_getTransaction"              # one per transaction, kind history
EP_TX_SUMMARY = "rpc:solana_transactions"        # per wallet summary, kind history
SIGNATURE_PAGE = 1000                            # VERIFY: provider maximum for `limit`
NETWORK = "solana"


@dataclass
class SolanaResult:
    http_stats: dict[str, int] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)


def start_ms(start_date: str) -> int | None:
    if not start_date:
        return None
    d = datetime.date.fromisoformat(start_date)
    return int(datetime.datetime(d.year, d.month, d.day, tzinfo=datetime.timezone.utc).timestamp() * 1000)


# NOTE: the raw store forbids a param key named `signature` (Binance request signing), so the
# transaction signature is stored as `tx_signature`.
def known_signatures(records: Iterable[RawRecord]) -> set[str]:
    """Signatures with an ok stored transaction record (resume set)."""
    return {str(r.params["tx_signature"]) for r in records
            if r.source == "rpc" and r.endpoint == EP_TX and r.status == "ok"
            and "tx_signature" in r.params}


class _Run:
    def __init__(self, cfg: AppConfig, emit: RecordEmitter, rpc: SolanaRpcClient,
                 known: set[str]) -> None:
        self.c = cfg.solana
        self.emit, self.rpc, self.known = emit, rpc, known
        self.start = start_ms(self.c.start_date)
        self.used = 0
        self.banned = False

    # ------------------------------------------------------------ budget-aware call
    def _call(self, fn: Callable[[], RpcResult]) -> RpcResult | None:
        if self.banned or self.used >= self.c.max_requests:
            return None
        self.used += 1
        res = fn()
        if res.http_status == 418:
            self.banned = True
        return res

    def _why_not(self) -> str:
        return "HTTP 418: run aborted" if self.banned else "request budget exhausted"

    def _base(self, w: SolanaWalletConfig, **extra: Any) -> dict[str, Any]:
        return {"network": NETWORK, "wallet_label": w.label, "address": w.address, **extra}

    # ------------------------------------------------------------ wallet
    def wallet(self, w: SolanaWalletConfig) -> None:
        sigs, sig_status = self._signatures(w)
        self._transactions(w, sigs, sig_status)

    def _signatures(self, w: SolanaWalletConfig) -> tuple[list[dict[str, Any]], str]:
        scope = f"{NETWORK}:{w.label}"
        out: list[dict[str, Any]] = []
        before: str | None = None
        pages, status, err, http, truncated = 0, "ok", None, None, False
        while True:
            if pages >= self.c.max_signature_pages:
                truncated = True       # page cap hit while more may exist
                break
            res = self._call(lambda: self.rpc.get_signatures(w.address, before, SIGNATURE_PAGE))
            if res is None:
                status, err = ("skipped" if pages == 0 else "ok"), self._why_not()
                truncated = pages > 0
                break
            http = res.http_status
            st, e = classify(res)
            if st == "ok" and not isinstance(res.result, list):
                st, e = "error", "unexpected getSignaturesForAddress result"
            if st != "ok":
                status, err = st, e
                break
            pages += 1
            page = [x for x in res.result if isinstance(x, dict) and x.get("signature")]
            done = len(res.result) < SIGNATURE_PAGE
            for x in page:
                bt = x.get("blockTime")
                if self.start is not None and isinstance(bt, int) and bt * 1000 < self.start:
                    done = True        # older than the configured start: stop paging
                    continue
                out.append({"signature": x["signature"], "slot": x.get("slot"),
                            "blockTime": bt, "err": x.get("err")})
            if done:
                break
            before = page[-1]["signature"] if page else None
            if before is None:
                break
        body = json.dumps({"count": len(out), "pages": pages, "signatures": out}, sort_keys=True)
        self.emit.emit(endpoint=EP_SIGNATURES, scope=scope, kind="history",
                       params=self._base(w, pages=pages, limit=SIGNATURE_PAGE),
                       status=status, http_status=http,
                       body_text=body if status == "ok" or out else None, error=err,
                       truncated=truncated and status == "ok")
        return out, status

    def _transactions(self, w: SolanaWalletConfig, sigs: list[dict[str, Any]],
                      sig_status: str) -> None:
        scope = f"{NETWORK}:{w.label}"
        if sig_status not in ("ok",):
            self.emit.emit(endpoint=EP_TX_SUMMARY, scope=scope, kind="history",
                           params=self._base(w), status="skipped",
                           error=f"signatures phase {sig_status}; no transactions planned")
            return
        todo = [s for s in sigs if s["signature"] not in self.known]
        covered = len(sigs) - len(todo)       # already stored by an earlier run
        failed = remaining = 0
        for i, s in enumerate(todo):
            res = self._call(lambda sig=s["signature"]: self.rpc.get_transaction(sig))
            if res is None:
                remaining = len(todo) - i
                break
            st, e = classify(res)
            bt = s.get("blockTime")
            win = (bt * 1000, bt * 1000) if isinstance(bt, int) else None
            self.emit.emit(endpoint=EP_TX, scope=f"{scope}:{s['signature']}", kind="history",
                           params=self._base(w, tx_signature=s["signature"], slot=s.get("slot")),
                           status=st, http_status=res.http_status, body_text=res.text, error=e,
                           window=win)
            if st == "ok":
                covered += 1
                self.known.add(s["signature"])
            else:
                failed += 1
        status, err = "ok", None
        if failed:
            status, err = "error", f"{failed} transaction fetch(es) failed"
            if remaining:
                err += f"; {remaining} not attempted ({self._why_not()})"
        elif remaining:
            status, err = "skipped", f"{remaining} transaction(s) not fetched: {self._why_not()}"
        self.emit.emit(endpoint=EP_TX_SUMMARY, scope=scope, kind="history",
                       params=self._base(w, planned=len(sigs), failed=failed, remaining=remaining),
                       status=status, body_text=json.dumps({"count": covered}), error=err)


def _skip_all(cfg: AppConfig, emit: RecordEmitter, reason: str) -> None:
    wallets = cfg.solana.wallets
    if not wallets:
        emit.emit(endpoint=EP_SIGNATURES, scope=NETWORK, kind="history",
                  params={"network": NETWORK}, status="skipped", error=reason)
        return
    for w in wallets:
        base = {"network": NETWORK, "wallet_label": w.label, "address": w.address}
        for ep in (EP_SIGNATURES, EP_TX_SUMMARY):
            emit.emit(endpoint=ep, scope=f"{NETWORK}:{w.label}", kind="history", params=base,
                      status="skipped", error=reason)


def collect_solana(cfg: AppConfig, emit: RecordEmitter, *, api_key: str | None = None,
                   known: set[str] | None = None, transport: Transport | None = None,
                   sleep: Callable[[float], None] = time.sleep,
                   env: Mapping[str, str] | None = None) -> SolanaResult:
    """Caller guards on cfg.solana.enabled. Never raises for provider problems (coverage rows)."""
    c = cfg.solana
    res = SolanaResult(http_stats={"requests": 0, "retries": 0, "http_429": 0, "http_5xx": 0,
                                   "transport_errors": 0})
    if not c.wallets:
        _skip_all(cfg, emit, "no Solana wallets configured")
        return res
    if c.api_key_env and not api_key:
        api_key = (env if env is not None else os.environ).get(c.api_key_env) or None
        if not api_key:
            _skip_all(cfg, emit, f"provider key env var {c.api_key_env} is not set")
            return res
    http = HttpClient(min_interval_ms=c.min_interval_ms, max_retries=c.max_retries,
                      timeout_s=c.timeout_s, transport=transport, sleep=sleep)
    rpc = SolanaRpcClient(c.rpc_url, api_key, http)
    run = _Run(cfg, emit, rpc, set(known or ()))
    try:
        for w in c.wallets:
            run.wallet(w)
    except Exception as exc:  # noqa: BLE001 - Solana must never abort the other sources
        msg = rpc.scrub(str(exc))[:160]
        log.error("solana collection failed: %s", msg)
        res.errors.append(f"solana: {type(exc).__name__}: {msg}")
    res.http_stats = dict(http.stats)
    return res
