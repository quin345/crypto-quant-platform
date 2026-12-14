"""Activity table: one line per event group (SPEC-003 section 6). Pure."""
from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass
from decimal import Decimal

from portfolio.metrics._ledger import dec, first_non_null, group_legs, group_ts, head_leg
from portfolio.types import LedgerLeg


@dataclass(frozen=True)
class ActivityRow:
    event_group_id: str
    ts_ms: int
    venue: str
    network: str | None
    event_type: str
    event_subtype: str
    status: str
    legs: tuple[tuple[str, Decimal, str], ...]     # (asset, signed quantity, leg_role)
    assets: tuple[str, ...]                        # distinct, in leg order
    tx_hash: str | None
    order_id: str | None
    flags: tuple[str, ...]                         # ledger labels (+ UNMATCHED_INTERNAL), sorted
    internal_match_id: str | None


def build_activity(ledger: Iterable[LedgerLeg], *,
                   internal_ids: Mapping[str, str] | None = None,
                   unmatched_groups: Collection[str] = (),
                   groups: Mapping[str, list[LedgerLeg]] | None = None) -> list[ActivityRow]:
    """All event groups, newest first (ties: group id). `internal_ids` maps group id -> match id."""
    ids = internal_ids or {}
    unmatched = set(unmatched_groups)
    out: list[ActivityRow] = []
    for gid, legs in (groups if groups is not None else group_legs(ledger)).items():
        head = head_leg(legs)
        assets: list[str] = []
        for g in legs:
            if g.asset not in assets:
                assets.append(g.asset)
        flags = {lab for g in legs for lab in g.labels}
        if gid in unmatched:
            flags.add("UNMATCHED_INTERNAL")
        out.append(ActivityRow(
            event_group_id=gid, ts_ms=group_ts(legs), venue=head.venue,
            network=first_non_null(g.network for g in legs), event_type=head.event_type,
            event_subtype=head.event_subtype, status=head.status,
            legs=tuple((g.asset, dec(g), g.leg_role) for g in legs), assets=tuple(assets),
            tx_hash=first_non_null(g.tx_hash for g in legs),
            order_id=first_non_null(g.order_id or g.trade_id for g in legs),
            flags=tuple(sorted(flags)), internal_match_id=ids.get(gid)))
    out.sort(key=lambda r: (-r.ts_ms, r.event_group_id))
    return out
