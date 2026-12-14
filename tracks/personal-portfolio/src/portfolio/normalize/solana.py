"""Solana raw records -> ledger legs (SPEC-003 section 4, WP-F). Pure.

Legs are the wallet's own pre/post balance differences per transaction, not transfer logs:
  * SOL from meta.preBalances / postBalances at the wallet's account index, with the network
    fee added back when the wallet paid it (the fee is its own leg, so nothing is counted twice);
  * SPL tokens from meta.preTokenBalances / postTokenBalances filtered by owner == wallet,
    summed per mint, in integer base units (uiTokenAmount.amount), scaled by decimals;
  * a fee leg (meta.fee lamports) only when the wallet is the fee payer (first account key);
  * a failed transaction (meta.err not null) yields only the fee leg, status "failed".
Opposite-signed legs in different assets form one `swap` / `dex_swap` group flagged INFERRED.
"""
from __future__ import annotations

from decimal import Decimal
from typing import Any

from portfolio.normalize.common import (
    NORMALIZER_VERSION, Bad, Out, dec_str, event_group_id, labels, ledger_id, qty, scale_down,
    to_int,
)
from portfolio.solana.collector import EP_SIGNATURES, EP_TX, EP_TX_SUMMARY
from portfolio.types import AppConfig, LedgerLeg, RawRecord

LAMPORT_DECIMALS = 9      # VERIFY: 1 SOL = 1e9 lamports
NETWORK = "solana"
_KIND_LABEL = {"unknown": "UNKNOWN_TOKEN", "spam": "SPAM", "tokenized_stock": "TOKENIZED_STOCK"}


def is_solana(rec: RawRecord) -> bool:
    return rec.source == "rpc" and rec.endpoint in (EP_SIGNATURES, EP_TX, EP_TX_SUMMARY)


def normalize_solana(rec: RawRecord, body: Any, cfg: AppConfig, out: Out) -> int:
    """Rows for coverage. `body` is parsed JSON of an ok record."""
    if rec.endpoint in (EP_SIGNATURES, EP_TX_SUMMARY):
        n = body.get("count") if isinstance(body, dict) else None
        return n if isinstance(n, int) and n >= 0 else 0
    _transaction(rec, body, cfg, out)
    return 1


def _keys(tx: dict, meta: dict) -> list[str]:
    msg = tx.get("message") if isinstance(tx, dict) else None
    raw = msg.get("accountKeys") if isinstance(msg, dict) else None
    if not isinstance(raw, list) or not raw:
        raise Bad("missing accountKeys")
    keys = [k.get("pubkey") if isinstance(k, dict) else k for k in raw]   # jsonParsed: objects
    if not all(isinstance(k, str) for k in keys):
        raise Bad("bad accountKeys")
    post = meta.get("postBalances")
    la = meta.get("loadedAddresses")
    if isinstance(post, list) and len(keys) < len(post) and isinstance(la, dict):
        # VERIFY: v0 transactions list lookup-table accounts in meta.loadedAddresses
        keys += [k for part in ("writable", "readonly") for k in (la.get(part) or [])
                 if isinstance(k, str)]
    return keys


def _token_delta(meta: dict, wallet: str, out: Out, rec: RawRecord) -> dict[str, tuple[int, int]]:
    """mint -> (net base units, decimals) for token accounts owned by the wallet."""
    net: dict[str, int] = {}
    decs: dict[str, int] = {}
    missing_owner = False
    for field_name, sign in (("preTokenBalances", -1), ("postTokenBalances", 1)):
        for e in meta.get(field_name) or []:
            if not isinstance(e, dict):
                continue
            owner = e.get("owner")
            if owner is None:
                missing_owner = True      # VERIFY: older nodes omit `owner`
                continue
            if owner != wallet:
                continue
            mint, ui = e.get("mint"), e.get("uiTokenAmount")
            if not isinstance(mint, str) or not isinstance(ui, dict):
                raise Bad("bad token balance entry")
            # An account created in this tx has no pre entry: it simply contributes 0.
            net[mint] = net.get(mint, 0) + sign * to_int(ui.get("amount"), "token amount")
            decs[mint] = to_int(ui.get("decimals"), "token decimals")
    if missing_owner:
        out.issue(rec, "info", "token balances without owner ignored")
    return {m: (n, decs[m]) for m, n in net.items()}


def _transaction(rec: RawRecord, body: Any, cfg: AppConfig, out: Out) -> None:
    p = rec.params
    wallet, label = str(p.get("address")), str(p.get("wallet_label"))
    res = body.get("result") if isinstance(body, dict) else None
    if not isinstance(res, dict):
        raise Bad("no transaction result")
    tx, meta = res.get("transaction"), res.get("meta")
    if not isinstance(tx, dict) or not isinstance(meta, dict):
        raise Bad("missing transaction or meta")
    sigs = tx.get("signatures")
    sig = str(p.get("tx_signature") or (sigs[0] if isinstance(sigs, list) and sigs else ""))
    if not sig:
        raise Bad("no signature")
    bt = res.get("blockTime")
    if not isinstance(bt, int):
        raise Bad("missing blockTime")
    ts = bt * 1000
    keys = _keys(tx, meta)
    failed = meta.get("err") is not None
    fee = to_int(meta.get("fee", 0), "fee")
    pays_fee = keys[0] == wallet
    account = f"web3:{NETWORK}:{label}"
    status = "failed" if failed else "success"
    registry = {t.mint: t for t in cfg.solana.tokens}

    # (leg_index, asset, symbol, quantity, subtype, labels); indices depend only on tx content
    principal: list[tuple[int, str, str | None, Decimal, str, tuple[str, ...]]] = []
    if not failed:
        if wallet in keys:
            i = keys.index(wallet)
            pre, post = meta.get("preBalances"), meta.get("postBalances")
            if not (isinstance(pre, list) and isinstance(post, list) and i < len(pre)
                    and i < len(post)):
                raise Bad("missing SOL balances")
            diff = to_int(post[i], "postBalance") - to_int(pre[i], "preBalance")
            if pays_fee:
                diff += fee               # the fee has its own leg
            if diff != 0:
                principal.append((0, "SOL", "SOL", scale_down(diff, LAMPORT_DECIMALS), "sol", ()))
        deltas = _token_delta(meta, wallet, out, rec)
        for k, mint in enumerate(sorted(deltas)):
            n, d = deltas[mint]
            if n == 0:
                continue
            tok = registry.get(mint)
            lab = [_KIND_LABEL[tok.kind]] if tok and tok.kind in _KIND_LABEL else []
            if tok is None:
                lab.append("UNKNOWN_TOKEN")
            principal.append((2 + k, f"sol:{mint}", tok.symbol if tok else None,
                              scale_down(n, d), "spl", labels(*lab)))

    group = event_group_id(rec.endpoint, sig)

    def leg(idx: int, asset: str, symbol: str | None, q: Decimal, etype: str, sub: str,
            role: str, lab: tuple[str, ...]) -> None:
        f, s = qty(q)
        out.add_leg(rec.run_id, LedgerLeg(
            ledger_id=ledger_id(rec.endpoint, sig, idx), event_group_id=group, ts_event=ts,
            ts_source_field="blockTime", ts_ingested=rec.fetched_ms, venue="web3",
            network=NETWORK, account=account, asset=asset, quantity=f, quantity_dec=s,
            event_type=etype, event_subtype=sub, leg_role=role, status=status, tx_hash=sig,
            order_id=None, trade_id=None, symbol=symbol, counterparty=None, price_hint=None,
            source=rec.source, source_endpoint=rec.endpoint, raw_ref=rec.raw_ref,
            raw_sha256=rec.body_sha256, normalizer_version=NORMALIZER_VERSION, labels=lab))

    signs = {q > 0 for _, _, _, q, _, _ in principal}
    swap = len(signs) == 2 and len({a for _, a, *_ in principal}) >= 2
    for idx, asset, symbol, q, sub, lab in principal:
        if swap:
            leg(idx, asset, symbol, q, "swap", "dex_swap", "principal" if q > 0 else "counter",
                labels(*lab, "INFERRED"))
        else:
            leg(idx, asset, symbol, q, "transfer", sub, "principal", lab)
    if pays_fee and fee > 0:
        # a signed, successful transaction with no balance change is a call we do not decode
        lab = labels("UNDECODED") if (not principal and not failed) else ()
        leg(1, "SOL", "SOL", -scale_down(fee, LAMPORT_DECIMALS), "fee", "fee", "fee", lab)
    elif not principal:
        out.issue(rec, "info", "transaction without wallet balance change")
