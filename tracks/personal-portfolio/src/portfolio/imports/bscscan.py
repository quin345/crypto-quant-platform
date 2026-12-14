"""Import of a BscScan 'Transactions' CSV export (SPEC-003, manual import path for BNB Chain).

Why: the free Etherscan V2 plan does not cover BNB Chain, and public RPC nodes cannot list an address's history. The owner
exports the list from bscscan.com (free account) and drops it into `<data root>/imports/`. This module turns the file into
ONE raw record (the parsed rows as JSON plus the file's sha256 and name), so the raw layer stays the single source for the
normalizer (`normalize/bscscan_csv.py`). The original file is never modified.

Header verified against a real export on 2026-12-14. The Internal Txns and BEP-20 Token Txns exports have other headers and
are NOT handled here (they are refused with a clear message).
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path

from portfolio.types import AppConfig, PortfolioError, RawRecord

ENDPOINT = "csv:bscscan_txlist"
FORMAT = "bscscan_txlist"
HEADER = ("Transaction Hash", "Status", "Method", "Blockno", "DateTime (UTC)", "From", "From_Nametag", "To",
          "To_Nametag", "Amount", "Value (USD)", "Txn Fee")
_SUB = str.maketrans("₀₁₂₃₄₅₆₇₈₉", "0123456789")
# BscScan prints tiny numbers compactly: 0.0₃1 means 0.0001 (the subscript counts the zeros after the point).
_COMPACT = re.compile(r"^(\d+)\.0([₀-₉]+)(\d+)$")
_HASH = re.compile(r"^0x[0-9a-fA-F]{64}$")
_ADDR = re.compile(r"^0x[0-9a-fA-F]{40}$")


class ImportFileError(PortfolioError):
    """The file cannot be imported (wrong export, malformed row, or not about a configured wallet)."""


def parse_amount(text: str) -> Decimal:
    s = (text or "").strip().replace(",", "")
    if not s:
        return Decimal(0)
    m = _COMPACT.match(s)
    if m:
        zeros = int(m.group(2).translate(_SUB))
        s = f"{m.group(1)}.{'0' * zeros}{m.group(3)}"
    try:
        return Decimal(s)
    except InvalidOperation:
        raise ValueError("not a number") from None


def parse_ts_ms(text: str) -> int:
    dt = datetime.strptime(text.strip(), "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
    return int(dt.timestamp() * 1000)


@dataclass(frozen=True)
class ImportResult:
    record: RawRecord
    rows: int
    wallet_label: str
    sent: int
    received: int
    failed: int


def _read_rows(text: str) -> list[dict[str, str]]:
    rd = csv.DictReader(io.StringIO(text.lstrip("﻿")))
    got = tuple(rd.fieldnames or ())
    missing = [c for c in HEADER if c not in got]
    if missing:
        raise ImportFileError(
            "this is not the BscScan 'Transactions' export (missing columns: "
            + ", ".join(missing[:4]) + ("..." if len(missing) > 4 else "")
            + "). Internal Txns and BEP-20 Token Txns exports are a different format and are not imported yet")
    rows = []
    for n, row in enumerate(rd, start=2):
        if not any((v or "").strip() for v in row.values()):
            continue
        try:
            if not _HASH.match(row["Transaction Hash"].strip()):
                raise ValueError("transaction hash")
            parse_ts_ms(row["DateTime (UTC)"])
            parse_amount(row["Amount"])
            parse_amount(row["Txn Fee"])
            for c in ("From", "To"):
                if not _ADDR.match(row[c].strip()):
                    raise ValueError(c.lower() + " address")
        except (ValueError, KeyError, TypeError) as exc:
            raise ImportFileError(f"line {n}: invalid {exc}") from None
        rows.append({c: (row.get(c) or "").strip() for c in HEADER})
    if not rows:
        raise ImportFileError("the file has a header but no rows")
    return rows


def import_txlist(cfg: AppConfig, path: Path, *, run_id: str, seq: int, now_ms: int,
                  network: str = "bsc") -> ImportResult:
    """Parse one file into a raw record. Refuses a file that is not about exactly one configured wallet."""
    data = Path(path).read_bytes()
    rows = _read_rows(data.decode("utf-8", errors="replace"))
    wallets = {w.address.lower(): w for w in cfg.wallets if w.address.lower().startswith("0x")}
    seen: dict[str, int] = {}
    for r in rows:
        for side in (r["From"].lower(), r["To"].lower()):
            if side in wallets:
                seen[side] = seen.get(side, 0) + 1
    if not seen:
        raise ImportFileError("no configured wallet address appears in this file: add the address to [[wallets]] "
                              "or check that you exported the right address")
    if len(seen) > 1:
        raise ImportFileError("the file mentions more than one configured wallet; export one address at a time")
    addr = next(iter(seen))
    w = wallets[addr]
    sent = sum(1 for r in rows if r["From"].lower() == addr)
    received = sum(1 for r in rows if r["To"].lower() == addr and r["From"].lower() != addr)
    failed = sum(1 for r in rows if r["Status"] != "Success")
    stamps = [parse_ts_ms(r["DateTime (UTC)"]) for r in rows]
    sha = hashlib.sha256(data).hexdigest()
    body = {"format": FORMAT, "network": network, "wallet": w.label, "address": addr, "file": Path(path).name,
            "file_sha256": sha, "rows": rows}
    rec = RawRecord(
        run_id=run_id, seq=seq, source="csv_import", endpoint=ENDPOINT, scope=f"{network}:{w.label}",
        kind="history", params={"file": Path(path).name, "file_sha256": sha},
        window_start_ms=min(stamps), window_end_ms=max(stamps), fetched_ms=now_ms, status="ok", http_status=None,
        body_text=json.dumps(body, sort_keys=True, ensure_ascii=False), error=None, truncated=False)
    return ImportResult(rec, len(rows), w.label, sent, received, failed)
