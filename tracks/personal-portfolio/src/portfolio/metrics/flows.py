"""Flow extraction and valuation (SPEC-002 section 5.9)."""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass

from portfolio.pricing import PriceBook
from portfolio.timeutil import day_start_ms
from portfolio.types import EventType, LedgerLeg, LegRole, Label, Venue


@dataclass(frozen=True)
class Flow:
    ts_event: int
    kind: str                    # "deposit" | "withdrawal"
    asset: str
    quantity: float              # signed: + deposit, - withdrawal
    value_usd: float | None      # quantity x daily close of the flow day; None -> FLOW_UNPRICED
    fee_quantity: float | None   # magnitude paid (withdrawal fee leg), None if none
    network: str | None
    account: str
    status: str
    tx_hash: str | None
    event_group_id: str
    labels: tuple[str, ...]

    @property
    def final(self) -> bool:
        return Label.NOT_FINAL.value not in self.labels


def extract_flows(ledger: Iterable[LedgerLeg], book: PriceBook) -> list[Flow]:
    """All Binance deposit/withdrawal principal legs, ascending by (ts_event, group id).

    NOT_FINAL legs are returned (labeled, for display) but excluded from TWR by the caller via
    `Flow.final`. Withdrawal fee legs are costs, not flows; they only populate `fee_quantity`.
    """
    legs = list(ledger)
    fees: dict[str, float] = defaultdict(float)
    for g in legs:
        if (g.event_type == EventType.FEE.value and g.event_subtype == "withdraw_fee"
                and g.venue == Venue.BINANCE.value):
            fees[g.event_group_id] += abs(g.quantity)
    out: list[Flow] = []
    for g in legs:
        if (g.event_type in (EventType.DEPOSIT.value, EventType.WITHDRAWAL.value)
                and g.leg_role == LegRole.PRINCIPAL.value and g.venue == Venue.BINANCE.value):
            pv = book.kline_close_usd(g.asset, day_start_ms(g.ts_event))
            labels = set(g.labels) | set(pv.labels)
            value = None
            if pv.price_usd is None:
                labels.add(Label.FLOW_UNPRICED.value)
                labels.discard(Label.UNPRICED.value)
            else:
                value = g.quantity * pv.price_usd
            out.append(Flow(
                ts_event=g.ts_event, kind=g.event_type, asset=g.asset, quantity=g.quantity,
                value_usd=value, fee_quantity=fees.get(g.event_group_id), network=g.network,
                account=g.account, status=g.status, tx_hash=g.tx_hash,
                event_group_id=g.event_group_id, labels=tuple(sorted(labels)),
            ))
    out.sort(key=lambda f: (f.ts_event, f.event_group_id, f.asset))
    return out
