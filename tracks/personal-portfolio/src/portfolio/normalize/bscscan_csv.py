"""Normalizer for imported BscScan 'Transactions' exports (raw source `csv_import`, endpoint `csv:bscscan_txlist`).

Per row, for the configured wallet:
- fee leg (event_type fee, subtype gas): `Txn Fee` in BNB, only when the wallet is the sender, also for a failed transaction
  (a reverted transaction still pays gas). Approvals and calls that move no BNB are typed transfer/approval or
  transfer/contract_call like the Etherscan normalizer; their fee leg keeps role fee.
- value leg (transfer/native): `Amount` in BNB, negative when the wallet sends, positive when it receives; none for a failed
  transaction (the value was not transferred) or an amount of 0.
- Every leg is labelled MANUAL_IMPORT. A contract interaction is also labelled PARTIAL_HISTORY because this export does not
  carry the token and internal transfers of that transaction (those are separate BscScan exports).
Idempotent: ledger ids derive from the endpoint, the chain, the wallet label and the transaction hash, so re-importing a file or
importing overlapping exports adds nothing.
"""
from __future__ import annotations

from decimal import Decimal
from typing import Any

from portfolio.imports.bscscan import ENDPOINT, parse_amount, parse_ts_ms
from portfolio.normalize.common import NORMALIZER_VERSION, Bad, Out, event_group_id, labels, ledger_id, qty
from portfolio.types import AppConfig, LedgerLeg, RawRecord

SOURCE = "csv_import"
NATIVE = "BNB"
APPROVAL_METHODS = ("approve", "setapprovalforall", "increaseallowance")


def is_bscscan_import(rec: RawRecord) -> bool:
    return rec.source == SOURCE and rec.endpoint == ENDPOINT


def _leg(rec: RawRecord, network: str, label: str, tx: str, kind: str, ts: int, q: Decimal, etype: str, subtype: str,
         role: str, status: str, cp: str | None, lab: tuple[str, ...]) -> LedgerLeg:
    f, s = qty(q)
    return LedgerLeg(
        ledger_id=ledger_id(ENDPOINT, f"{network}:{label}:{tx}:{kind}", 0),
        event_group_id=event_group_id(SOURCE, f"{network}:{label}:{tx}"),
        ts_event=ts, ts_source_field="DateTime (UTC)", ts_ingested=rec.fetched_ms, venue="web3", network=network,
        account=f"web3:{network}:{label}", asset=NATIVE, quantity=f, quantity_dec=s, event_type=etype,
        event_subtype=subtype, leg_role=role, status=status, tx_hash=tx, order_id=None, trade_id=None, symbol=None,
        counterparty=cp, price_hint=None, source=rec.source, source_endpoint=rec.endpoint, raw_ref=rec.raw_ref,
        raw_sha256=rec.body_sha256, normalizer_version=NORMALIZER_VERSION, labels=lab)


def normalize_bscscan(rec: RawRecord, body: Any, cfg: AppConfig, out: Out) -> int:
    if not isinstance(body, dict) or not isinstance(body.get("rows"), list):
        raise Bad("csv import body has no rows")
    network, label, addr = str(body.get("network", "bsc")), str(body.get("wallet", "")), str(body.get("address", "")).lower()
    if not label or not addr:
        raise Bad("csv import body names no wallet")
    n = 0
    for row in body["rows"]:
        tx = row["Transaction Hash"].lower()
        frm, to = row["From"].lower(), row["To"].lower()
        if addr not in (frm, to):
            out.issue(rec, "info", "row does not involve the wallet; skipped")
            continue
        n += 1
        ts = parse_ts_ms(row["DateTime (UTC)"])
        failed = row["Status"] != "Success"
        status = "failed" if failed else "success"
        method = (row.get("Method") or "").strip()
        amount = parse_amount(row["Amount"])
        fee = parse_amount(row["Txn Fee"])
        outgoing = frm == addr
        other = to if outgoing else frm
        nametag = (row["To_Nametag"] if outgoing else row["From_Nametag"]).strip()
        cp = nametag or other
        moves_bnb = amount > 0 and not failed and frm != to
        plain = moves_bnb and method.lower() in ("transfer", "transfer*", "")
        lab = labels("MANUAL_IMPORT")
        call_lab = labels("MANUAL_IMPORT", "PARTIAL_HISTORY")   # token and internal transfers are other exports

        if outgoing and fee > 0:
            if failed or plain:
                etype, sub, gl = "fee", "gas", lab
            elif method.lower() in APPROVAL_METHODS:
                etype, sub, gl = "transfer", "approval", lab
            else:
                etype, sub, gl = "transfer", "contract_call", call_lab
            out.add_leg(rec.run_id, _leg(rec, network, label, tx, "gas", ts, -fee, etype, sub, "fee", status, cp, gl))
        if moves_bnb:
            vl = lab if (plain or not outgoing) else call_lab
            out.add_leg(rec.run_id, _leg(rec, network, label, tx, "value", ts, -amount if outgoing else amount,
                                         "transfer", "native", "principal", status, cp, vl))
    return n
