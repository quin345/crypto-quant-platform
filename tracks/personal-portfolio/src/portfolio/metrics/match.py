"""Cross-venue internal matching (SPEC-003 section 4, A13). Pure.

A Binance withdrawal and a wallet deposit (or the reverse) carrying the same transaction hash
and asset form one internal pair with an `internal_match_id`. When no hash matches, a time /
amount fallback within a tolerance pairs the remaining movements and flags the pair INFERRED.
Movements that stay unpaired are returned as UNMATCHED_INTERNAL (listed, never guessed).
"""
from __future__ import annotations

import hashlib
from bisect import bisect_left, bisect_right
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal

from portfolio.metrics._ledger import dec, norm_hash
from portfolio.types import LedgerLeg

MOVE_TYPES = ("deposit", "withdrawal", "transfer")
WEB3_MOVE_SUBTYPES = ("native", "token", "internal_call", "sol", "spl")
UNMATCHED = "UNMATCHED_INTERNAL"
INFERRED = "INFERRED"
DEFAULT_TIME_TOLERANCE_MS = 2 * 3600 * 1000
DEFAULT_AMOUNT_TOLERANCE = Decimal("0.001")      # relative


@dataclass(frozen=True)
class Movement:
    leg: LedgerLeg
    quantity: Decimal               # signed
    matchable: bool                 # False for fiat legs

    @property
    def outgoing(self) -> bool:
        return self.quantity < 0


@dataclass(frozen=True)
class InternalPair:
    internal_match_id: str
    out_leg: LedgerLeg
    in_leg: LedgerLeg
    method: str                     # "TX_HASH" | "TIME_AMOUNT"
    flags: tuple[str, ...]          # ("INFERRED",) for the fallback
    amount_out: Decimal             # magnitude
    amount_in: Decimal
    time_gap_ms: int
    address_confirmed: bool         # the outgoing counterparty names the receiving account


@dataclass(frozen=True)
class MatchResult:
    pairs: tuple[InternalPair, ...]
    unmatched: tuple[Movement, ...]          # matchable movements without a partner
    movements: tuple[Movement, ...]          # every cross-venue movement considered
    internal_ids: dict[str, str]             # event_group_id -> internal_match_id


def movements(ledger: Iterable[LedgerLeg]) -> list[Movement]:
    """Deposit / withdrawal / on-chain in-out principal legs. Binance-internal transfers, Earn and
    spam are not movements between venues. Sorted by (ts, ledger_id)."""
    out: list[Movement] = []
    for g in ledger:
        if g.leg_role != "principal" or g.event_type not in MOVE_TYPES or "SPAM" in g.labels:
            continue
        q = dec(g)
        if q == 0:
            continue
        sub = g.event_subtype
        if g.venue == "web3":
            if g.event_type == "transfer" and sub not in WEB3_MOVE_SUBTYPES:
                continue
        elif g.event_type == "transfer":
            continue
        out.append(Movement(g, q, matchable=sub != "fiat" and not sub.startswith("fiat")))
    out.sort(key=lambda m: (m.leg.ts_event, m.leg.ledger_id))
    return out


def _mid(a: LedgerLeg, b: LedgerLeg) -> str:
    return hashlib.sha256(f"{a.ledger_id}|{b.ledger_id}".encode()).hexdigest()[:16]


def _pair(o: Movement, i: Movement, method: str) -> InternalPair:
    cp = (o.leg.counterparty or "").lower()
    confirmed = bool(cp) and cp.startswith("0x") and cp in i.leg.account.lower()
    return InternalPair(
        _mid(o.leg, i.leg), o.leg, i.leg, method, (INFERRED,) if method != "TX_HASH" else (),
        abs(o.quantity), i.quantity, abs(i.leg.ts_event - o.leg.ts_event), confirmed)


def _different_place(a: LedgerLeg, b: LedgerLeg) -> bool:
    return a.venue != b.venue or a.account != b.account


def match_internal(ledger: Iterable[LedgerLeg], *, time_tolerance_ms: int = DEFAULT_TIME_TOLERANCE_MS,
                   amount_tolerance: Decimal = DEFAULT_AMOUNT_TOLERANCE) -> MatchResult:
    moves = movements(ledger)
    cand = [m for m in moves if m.matchable]
    used: set[str] = set()
    pairs: list[InternalPair] = []

    # 1. same transaction hash and asset
    by_key: dict[tuple[str, str], tuple[list[Movement], list[Movement]]] = defaultdict(lambda: ([], []))
    for m in cand:
        h = norm_hash(m.leg.tx_hash)
        if h:
            by_key[(h, m.leg.asset)][0 if m.outgoing else 1].append(m)
    for key in sorted(by_key):
        outs, ins = by_key[key]
        for o in outs:
            for i in ins:
                if i.leg.ledger_id in used or o.leg.ledger_id in used or not _different_place(o.leg, i.leg):
                    continue
                pairs.append(_pair(o, i, "TX_HASH"))
                used.update((o.leg.ledger_id, i.leg.ledger_id))
                break

    # 2. fallback: same asset, different place, within time and relative amount tolerance
    rest_out = [m for m in cand if m.outgoing and m.leg.ledger_id not in used]
    rest_in: dict[str, list[Movement]] = defaultdict(list)
    for m in cand:
        if not m.outgoing and m.leg.ledger_id not in used:
            rest_in[m.leg.asset].append(m)
    times = {a: [m.leg.ts_event for m in ms] for a, ms in rest_in.items()}
    for o in rest_out:
        ins = rest_in.get(o.leg.asset)
        if not ins:
            continue
        ts = times[o.leg.asset]
        lo = bisect_left(ts, o.leg.ts_event - time_tolerance_ms)
        hi = bisect_right(ts, o.leg.ts_event + time_tolerance_ms)
        best: tuple[tuple[Decimal, int, str], Movement] | None = None
        amt = abs(o.quantity)
        for i in ins[lo:hi]:
            if i.leg.ledger_id in used or not _different_place(o.leg, i.leg):
                continue
            diff = abs(i.quantity - amt)
            if diff > amt * amount_tolerance:
                continue
            k = (diff, abs(i.leg.ts_event - o.leg.ts_event), i.leg.ledger_id)
            if best is None or k < best[0]:
                best = (k, i)
        if best is not None:
            pairs.append(_pair(o, best[1], "TIME_AMOUNT"))
            used.update((o.leg.ledger_id, best[1].leg.ledger_id))

    pairs.sort(key=lambda p: (-min(p.out_leg.ts_event, p.in_leg.ts_event), p.internal_match_id))
    ids: dict[str, str] = {}
    for p in pairs:
        ids[p.out_leg.event_group_id] = p.internal_match_id
        ids[p.in_leg.event_group_id] = p.internal_match_id
    unmatched = tuple(m for m in cand if m.leg.ledger_id not in used)
    return MatchResult(tuple(pairs), unmatched, tuple(moves), ids)
