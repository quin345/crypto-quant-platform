"""Etherscan raw records -> LedgerLeg rows (SPEC-003 section 4, WP-E). Pure.

Usage: one `EvmRun` per run_id; `add()` every ok etherscan record, then `flush()`. Legs of one
transaction hash arrive through different actions (txlist, tokentx, ...), so classification
(swap, approval, contract call, gas) happens in `flush()` over the whole run.
All field names of the Etherscan rows are VERIFY (from memory).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from portfolio.normalize.common import (
    NORMALIZER_VERSION, Bad, Out, dec, event_group_id, labels, ledger_id, need, qty, scale_down,
    to_int,
)
from portfolio.types import AppConfig, LedgerLeg, RawRecord, TokenConfig

SOURCE = "etherscan"
NATIVE_DECIMALS = 18
# VERIFY: methodId of approve(address,uint256), setApprovalForAll(address,bool), increaseAllowance.
APPROVAL_METHODS = frozenset({"0x095ea7b3", "0xa22cb465", "0x39509351"})
APPROVAL_NAMES = ("approve(", "setapprovalforall(", "increaseallowance(")
# Spam heuristic (tokens NOT in the registry): fragments in token name or symbol that real
# assets do not use. Owner-tunable; a registry entry of kind token/tokenized_stock always wins.
SPAM_FRAGMENTS = ("http", "www.", ".com", ".io", ".net", ".org", ".xyz", "t.me", "claim", "visit",
                  "airdrop", "reward", "voucher", "bonus", "gift", "free ", "$ ")
SPAM_SYMBOL_MAX = 20
_KIND_LABEL = {"unknown": "UNKNOWN_TOKEN", "spam": "SPAM", "tokenized_stock": "TOKENIZED_STOCK"}


def _short(addr: str) -> str:
    return addr[:6] + "…" + addr[-4:]


@dataclass
class _Value:
    """One non-gas value leg of a transaction, before classification."""
    sub: str                # native | internal_call | token | nft
    q: Decimal              # signed, human units
    asset: str
    asset_key: str          # identity for the swap test
    ts: int
    rec: RawRecord
    nk: str                 # natural key (unique per leg inside the endpoint)
    idx: int                # 0 = out, 1 = in
    counterparty: str | None
    status: str
    contract: str | None
    lab: tuple[str, ...] = ()
    spam: bool = False


@dataclass
class _Tx:
    chain: str
    label: str
    hash: str
    wallet: str
    native: str
    normal: tuple[dict[str, Any], RawRecord] | None = None
    values: list[_Value] = field(default_factory=list)


class EvmRun:
    def __init__(self, cfg: AppConfig, out: Out) -> None:
        self.cfg, self.out = cfg, out
        self._tx: dict[tuple[str, str, str, str], _Tx] = {}   # (run, chain, label, hash)
        self._seen: dict[tuple, int] = {}                     # duplicate-row counter per record

    # ------------------------------------------------------------ input
    def add(self, rec: RawRecord, body: Any) -> int:
        """Rows in the record (for the coverage row). Malformed rows become warn issues."""
        if rec.kind == "meta":
            return 1
        rows = body.get("result") if isinstance(body, dict) else None
        if not isinstance(rows, list):
            raise Bad("etherscan body without result list")
        action = rec.endpoint.split(":", 1)[-1]
        fn = {"txlist": self._normal, "txlistinternal": self._internal, "tokentx": self._token,
              "tokennfttx": self._nft, "token1155tx": self._token1155}.get(action)
        if fn is None:
            self.out.issue(rec, "warn", f"unknown etherscan endpoint {rec.endpoint[:40]}")
            return len(rows)
        counts: dict[tuple, int] = {}
        for row in rows:
            try:
                fn(rec, row, counts)
            except Bad as exc:
                self.out.issue(rec, "warn", f"bad {action} row: {exc}")
        return len(rows)

    def _txn(self, rec: RawRecord, h: str) -> _Tx:
        p = rec.params
        key = (rec.run_id, str(p["chain"]), str(p["wallet_label"]), h)
        t = self._tx.get(key)
        if t is None:
            t = self._tx[key] = _Tx(chain=str(p["chain"]), label=str(p["wallet_label"]), hash=h,
                                    wallet=str(p["address"]).lower(), native=str(p["native_symbol"]))
        return t

    @staticmethod
    def _addr(row: dict[str, Any], key: str) -> str:
        v = row.get(key)
        return str(v).lower() if isinstance(v, str) else ""

    def _common(self, rec: RawRecord, row: Any) -> tuple[_Tx, int, str, str]:
        if not isinstance(row, dict):
            raise Bad("row is not an object")
        h = str(need(row, "hash")).lower()
        ts = to_int(need(row, "timeStamp"), "timeStamp") * 1000
        t = self._txn(rec, h)
        return t, ts, self._addr(row, "from"), self._addr(row, "to")

    def _dirs(self, t: _Tx, frm: str, to: str) -> list[tuple[int, int, str | None]]:
        """(index, sign, counterparty) for each direction the wallet takes part in."""
        out: list[tuple[int, int, str | None]] = []
        if frm == t.wallet:
            out.append((0, -1, to or None))
        if to == t.wallet:
            out.append((1, 1, frm or None))
        return out

    # ------------------------------------------------------------ per action
    def _normal(self, rec: RawRecord, row: Any, counts: dict) -> None:
        t, ts, frm, to = self._common(rec, row)
        failed = str(row.get("isError", "0")) == "1" or str(row.get("txreceipt_status", "")) == "0"
        row = {**row, "_ts": ts, "_failed": failed, "_from": frm, "_to": to}
        if t.normal is None:
            t.normal = (row, rec)
        if failed:
            return
        value = scale_down(to_int(need(row, "value"), "value"), NATIVE_DECIMALS)
        if value == 0:
            return
        for idx, sign, cp in self._dirs(t, frm, to):
            t.values.append(_Value("native", sign * value, t.native, "native", ts, rec,
                                   f"{t.chain}:{t.label}:{t.hash}:native", idx, cp, "success",
                                   None))

    def _dedupe(self, counts: dict, key: tuple) -> int:
        n = counts[key] = counts.get(key, -1) + 1
        return n

    def _internal(self, rec: RawRecord, row: Any, counts: dict) -> None:
        t, ts, frm, to = self._common(rec, row)
        if str(row.get("isError", "0")) == "1":
            return
        wei = to_int(need(row, "value"), "value")
        if wei == 0:
            return
        value = scale_down(wei, NATIVE_DECIMALS)
        disc = (str(row.get("traceId", "")), frm, to, wei)
        n = self._dedupe(counts, (t.hash, *disc))
        for idx, sign, cp in self._dirs(t, frm, to):
            t.values.append(_Value("internal_call", sign * value, t.native, "native", ts, rec,
                                   f"{t.chain}:{t.label}:{t.hash}:internal:{':'.join(map(str, disc))}:{n}",
                                   idx, cp, "success", None))

    def _registry(self, t: _Tx, contract: str) -> TokenConfig | None:
        net = self.cfg.networks.get(t.chain)
        return next((k for k in net.tokens if k.address == contract), None) if net else None

    def _token_meta(self, t: _Tx, row: dict[str, Any], contract: str, *, erc20: bool, zero: bool
                    ) -> tuple[str, tuple[str, ...], bool]:
        """(display symbol, labels, spam) from the token registry, then heuristics."""
        reg = self._registry(t, contract)
        sym = str(row.get("tokenSymbol") or "").strip()
        name = str(row.get("tokenName") or "").strip()
        if reg is not None:
            lab = labels(_KIND_LABEL.get(str(reg.kind)))
            return reg.symbol or sym or _short(contract), lab, "SPAM" in lab
        hay = f"{sym} {name}".lower()
        spam = (any(f in hay for f in SPAM_FRAGMENTS) or len(sym) > SPAM_SYMBOL_MAX
                or (erc20 and zero))                 # zero-value transfer: address poisoning
        lab = ["UNKNOWN_TOKEN"] + (["SPAM"] if spam else [])
        return sym or _short(contract), labels(*lab), spam

    def _token(self, rec: RawRecord, row: Any, counts: dict) -> None:
        t, ts, frm, to = self._common(rec, row)
        contract = self._addr(row, "contractAddress")
        raw = to_int(need(row, "value"), "value")
        decimals = to_int(need(row, "tokenDecimal"), "tokenDecimal")
        if not 0 <= decimals <= 77:
            raise Bad("tokenDecimal out of range")
        value = scale_down(raw, decimals)
        sym, lab, spam = self._token_meta(t, row, contract, erc20=True, zero=raw == 0)
        n = self._dedupe(counts, (t.hash, "erc20", contract, frm, to, raw))
        for idx, sign, cp in self._dirs(t, frm, to):
            t.values.append(_Value("token", sign * value, sym, f"erc20:{contract}", ts, rec,
                                   f"{t.chain}:{t.label}:{t.hash}:erc20:{contract}:{frm}:{to}:{raw}:{n}",
                                   idx, cp, "success", contract, lab, spam))

    def _nft_like(self, rec: RawRecord, row: Any, counts: dict, kind: str, amount: int) -> None:
        t, ts, frm, to = self._common(rec, row)
        contract = self._addr(row, "contractAddress")
        tid = str(need(row, "tokenID"))
        sym, lab, spam = self._token_meta(t, row, contract, erc20=False, zero=False)
        n = self._dedupe(counts, (t.hash, kind, contract, tid, frm, to, amount))
        for idx, sign, cp in self._dirs(t, frm, to):
            t.values.append(_Value("nft", sign * Decimal(amount), f"{sym}#{tid}",
                                   f"{kind}:{contract}:{tid}", ts, rec,
                                   f"{t.chain}:{t.label}:{t.hash}:{kind}:{contract}:{tid}:{frm}:{to}:{amount}:{n}",
                                   idx, cp, "success", contract, lab, spam))

    def _nft(self, rec: RawRecord, row: Any, counts: dict) -> None:
        self._nft_like(rec, row, counts, "erc721", 1)

    def _token1155(self, rec: RawRecord, row: Any, counts: dict) -> None:
        amount = to_int(need(row, "tokenValue"), "tokenValue")
        self._nft_like(rec, row, counts, "erc1155", amount)

    # ------------------------------------------------------------ output
    def flush(self) -> None:
        for key in sorted(self._tx, key=lambda k: (k[0], k[1], k[2], self._ts(self._tx[k]), k[3])):
            self._emit_tx(self._tx[key])
        self._tx.clear()

    @staticmethod
    def _ts(t: _Tx) -> int:
        return t.normal[0]["_ts"] if t.normal else (t.values[0].ts if t.values else 0)

    def _leg(self, rec: RawRecord, t: _Tx, kind_nk: str, idx: int, ts: int, asset: str, q: Decimal,
             etype: str, subtype: str, role: str, status: str, cp: str | None,
             lab: tuple[str, ...], symbol: str | None) -> LedgerLeg:
        f, s = qty(q)
        return LedgerLeg(
            ledger_id=ledger_id(rec.endpoint, kind_nk, idx),
            event_group_id=event_group_id(SOURCE, f"{t.chain}:{t.label}:{t.hash}"),
            ts_event=ts, ts_source_field="timeStamp", ts_ingested=rec.fetched_ms, venue="web3",
            network=t.chain, account=f"web3:{t.chain}:{t.label}", asset=asset, quantity=f,
            quantity_dec=s, event_type=etype, event_subtype=subtype, leg_role=role, status=status,
            tx_hash=t.hash, order_id=None, trade_id=None, symbol=symbol, counterparty=cp,
            price_hint=None, source=rec.source, source_endpoint=rec.endpoint, raw_ref=rec.raw_ref,
            raw_sha256=rec.body_sha256, normalizer_version=NORMALIZER_VERSION, labels=lab)

    @staticmethod
    def _is_swap(values: list[_Value]) -> bool:
        net: dict[str, Decimal] = {}
        for v in values:
            if not v.spam:
                net[v.asset_key] = net.get(v.asset_key, Decimal(0)) + v.q
        return any(q > 0 for q in net.values()) and any(q < 0 for q in net.values())

    def _emit_tx(self, t: _Tx) -> None:
        real = [v for v in t.values if not v.spam]
        swap = self._is_swap(t.values)
        for v in t.values:
            if v.spam:
                etype, sub, role, lab = "transfer", v.sub, "principal", v.lab
            elif swap:
                etype, sub, lab = "swap", "dex_swap", labels(*v.lab, "INFERRED")
                role = "principal" if v.q < 0 else "counter"
            else:
                etype, sub, role, lab = "transfer", v.sub, "principal", v.lab
            # `symbol` carries the token contract address (no asset-id column on a leg).
            self.out.add_leg(v.rec.run_id, self._leg(v.rec, t, v.nk, v.idx, v.ts, v.asset, v.q, etype,
                                                     sub, role, v.status, v.counterparty, lab,
                                                     v.contract))
        if t.normal is None:
            return
        row, rec = t.normal
        if row["_from"] != t.wallet:
            return                                   # received only: the sender paid the gas
        gas_wei = to_int(need(row, "gasUsed"), "gasUsed") * to_int(need(row, "gasPrice"), "gasPrice")
        gas = scale_down(gas_wei, NATIVE_DECIMALS)
        etype, sub, lab = "fee", "gas", ()
        if not row["_failed"] and not real:
            method = str(row.get("methodId") or "").lower()
            fname = str(row.get("functionName") or "").strip()
            if method in APPROVAL_METHODS or fname.lower().startswith(APPROVAL_NAMES):
                etype, sub = "transfer", "approval"
            elif str(row.get("input") or "0x") not in ("0x", ""):
                etype, sub = "transfer", "contract_call"
                lab = labels("UNDECODED") if not fname else ()
        status = "failed" if row["_failed"] else "success"
        self.out.add_leg(rec.run_id, self._leg(rec, t, f"{t.chain}:{t.label}:{t.hash}:gas", 0,
                                               row["_ts"], t.native, -gas, etype, sub, "fee",
                                               status, row["_to"] or None, lab, None))


def normalize_etherscan(records: list[RawRecord], cfg: AppConfig, out: Out) -> None:
    """Convenience for tests: all ok etherscan records of one run -> ledger rows."""
    from portfolio.normalize.common import load_body
    run = EvmRun(cfg, out)
    for rec in records:
        if rec.status == "ok":
            run.add(rec, load_body(rec))
    run.flush()
