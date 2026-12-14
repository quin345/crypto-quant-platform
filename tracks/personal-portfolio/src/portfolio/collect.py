"""run_collect: orchestrates Binance public/signed and on-chain collection (SPEC-002 section 5.3.2).

Order: public ticker (if exchange or onchain) -> Binance (if exchange) -> each network (if onchain).
Raises CollectAbort on HTTP 418 after SKIPPED records were written for the rest of Binance.
The sink is any RawSink (WP-A's RawStore in production, a list-backed fake in tests).
"""
from __future__ import annotations

import logging
import os
import time
from collections.abc import Callable

from portfolio.binance.client import BinanceClient
from portfolio.binance.collector import collect_binance
from portfolio.binance.public import collect_ticker
from portfolio.net.http import HttpClient, RecordEmitter, Transport
from portfolio.evm.collector import collect_evm
from portfolio.onchain.collector import collect_onchain
from portfolio.solana.collector import collect_solana, known_signatures   # WP-F
from portfolio.types import AppConfig, BinanceCredentials, CollectAbort, CollectSummary, RawSink

log = logging.getLogger("portfolio.collect")

_ZERO_STATS = {"requests": 0, "retries": 0, "http_429": 0, "http_5xx": 0, "transport_errors": 0}


def run_collect(cfg: AppConfig, sink: RawSink, run_id: str, creds: BinanceCredentials | None, *,
                exchange: bool = True, onchain: bool = True, now_ms: int,
                transport: Transport | None = None,
                sleep: Callable[[float], None] = time.sleep,
                evm_key: str | None = None,
                solana_api_key: str | None = None) -> CollectSummary:
    t0 = time.monotonic()

    def clock_ms() -> int:
        # No wall-clock read: run start + monotonic elapsed. Good enough for Binance's recvWindow.
        return now_ms + int((time.monotonic() - t0) * 1000)

    pub = RecordEmitter(sink, run_id, "binance_public", clock_ms)
    sig = RecordEmitter(sink, run_id, "binance_signed", clock_ms)
    rpc = RecordEmitter(sink, run_id, "rpc", clock_ms)
    evm_em = RecordEmitter(sink, run_id, "etherscan", clock_ms)      # SPEC-003 WP-E
    stats = dict(_ZERO_STATS)
    aborted: list[str] = []
    errors: list[str] = []

    def add_stats(s: dict[str, int]) -> None:
        for k, v in s.items():
            stats[k] = stats.get(k, 0) + v

    def summary() -> CollectSummary:
        by_status: dict[str, int] = {}
        for e in (pub, sig, rpc, evm_em):
            for k, v in e.counts.items():
                by_status[k] = by_status.get(k, 0) + v
        errs = (pub.errors + sig.errors + rpc.errors + evm_em.errors + errors)[:50]
        return CollectSummary(run_id=run_id, started_ms=now_ms, finished_ms=clock_ms(),
                              records_written=pub.total + sig.total + rpc.total + evm_em.total,
                              by_status=by_status, http_stats=dict(stats),
                              aborted_sources=tuple(aborted), errors=tuple(errs))

    ban: str | None = None
    if exchange or onchain:
        bc = cfg.binance
        http = HttpClient(min_interval_ms=bc.min_interval_ms, max_retries=bc.max_retries,
                          timeout_s=bc.timeout_s, transport=transport, sleep=sleep)
        use_creds = creds if (exchange and bc.enabled) else None
        client = BinanceClient(bc, use_creds, http, clock_ms=clock_ms, sleep=sleep)
        tickers = collect_ticker(client, pub, cfg.pricing.public_base_url)
        if exchange and bc.enabled:
            try:
                collect_binance(cfg, client, pub, sig, now_ms, tickers)
            except CollectAbort as exc:
                ban = str(exc)
        elif client.ban_error:
            ban = client.ban_error
        add_stats(http.stats)
        if ban:
            aborted.append("binance")
            log.error("collect aborted: %s", ban)
            raise CollectAbort(ban)

    if onchain:
        res = collect_onchain(cfg, rpc, transport=transport, sleep=sleep)
        add_stats(res.http_stats)
        aborted.extend(res.aborted)
        errors.extend(res.errors)
    # ---- SPEC-003 WP-E: EVM wallet history through Etherscan (only when [evm] enabled)
    if onchain and cfg.evm.enabled:
        key = evm_key if evm_key is not None else os.environ.get(cfg.evm.key_env)
        add_stats(collect_evm(cfg, evm_em, key, transport=transport, sleep=sleep).http_stats)

    # --- WP-F: Solana history, only when configured -----------------------------------------
    if onchain and cfg.solana.enabled:
        # resume: transactions already in the raw store are not fetched again
        reader = getattr(sink, "iter_records", None)
        known = known_signatures(reader(source="rpc")) if callable(reader) else set()
        sres = collect_solana(cfg, rpc, api_key=solana_api_key, known=known,
                              transport=transport, sleep=sleep)
        add_stats(sres.http_stats)
        errors.extend(sres.errors)
    return summary()
