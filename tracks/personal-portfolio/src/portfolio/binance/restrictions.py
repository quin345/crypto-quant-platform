"""Read-only key gate (SPEC-003 section 3.2): refuse to collect with a key that can trade or withdraw.

Calls GET /sapi/v1/account/apiRestrictions (signed; VERIFY path and field names) before any other
signed request. Anything unexpected is treated as NOT read-only. The configuration can only make the
gate stricter (more forbidden fields, required IP restriction), never looser.
Messages name the permission, never a key, a secret or a response value.
"""
from __future__ import annotations

import json
import logging
from typing import Any

from portfolio.binance.client import BinanceClient
from portfolio.binance.endpoints import ENDPOINTS
from portfolio.net.http import RecordEmitter
from portfolio.types import AppConfig, CollectAbort

log = logging.getLogger("portfolio.binance.restrictions")

# Fields that must be present and exactly false (VERIFY names).
REQUIRED_FALSE = ("enableWithdrawals", "enableSpotAndMarginTrading", "enableFutures", "enableMargin")
# Fields that must be false when present (VERIFY names).
FORBIDDEN_IF_PRESENT = ("enableInternalTransfer", "permitsUniversalTransfer", "enableVanillaOptions",
                        "enablePortfolioMarginTrading", "enableFixApiTrade")
# Any other boolean field starting with one of these is a capability; true is refused (future-proof).
_CAPABILITY_PREFIXES = ("enable", "permits")
_ALLOWED_TRUE = frozenset({"enableReading"})


class KeyNotReadOnlyError(CollectAbort):
    """The API key is not provably read-only (or could not be checked). No history call was made."""


def evaluate_restrictions(body: Any, extra_forbidden: tuple[str, ...] = (),
                          require_ip_restrict: bool = False) -> list[str]:
    """Names of the offending settings; empty = read-only. Unknown shapes are offences."""
    if not isinstance(body, dict):
        return ["response shape (not an object)"]
    bad: list[str] = []
    for k in REQUIRED_FALSE:
        if k not in body:
            bad.append(f"{k} (missing from response)")
        elif body[k] is not False:
            bad.append(k)
    forbidden = set(FORBIDDEN_IF_PRESENT) | set(extra_forbidden)
    for k in sorted(forbidden):
        if k in body and body[k] is not False:
            bad.append(k)
    for k in sorted(body):
        if k in REQUIRED_FALSE or k in forbidden or k in _ALLOWED_TRUE:
            continue
        if isinstance(k, str) and k.startswith(_CAPABILITY_PREFIXES) and body[k] is not False:
            bad.append(k)
    if require_ip_restrict and body.get("ipRestrict") is not True:
        bad.append("ipRestrict (key is not IP-restricted)")
    return sorted(set(bad))


def check_read_only(cfg: AppConfig, client: BinanceClient, sig: RecordEmitter) -> None:
    """Run the gate. No credentials: one SKIPPED record, no request. Raises KeyNotReadOnlyError."""
    ep = ENDPOINTS["api_restrictions"]
    base = cfg.binance.spot_base_url
    res = client.signed_request(ep.method, base, ep.path, {})
    status, error, body = res.status, res.error, None
    offences: list[str] = []
    if status == "ok":
        try:
            body = json.loads(res.text or "")
        except ValueError:
            body = None
        h = cfg.binance.history
        offences = evaluate_restrictions(body, h.gate_extra_forbidden, h.gate_require_ip_restrict)
        if offences:
            status = "error"
            error = "API key is not read-only: " + ", ".join(offences)
    sig.emit(endpoint=f"{ep.method} {res.path}", scope=ep.scope, kind=ep.kind, params={},
             status=status, http_status=res.http_status, body_text=res.text, error=error)
    if res.status == "skipped" or client.ban_error:
        return                                     # no credentials / ban: nothing to gate here
    if res.status != "ok":
        raise KeyNotReadOnlyError(
            f"cannot verify that the API key is read-only ({(res.error or 'request failed')[:120]}); "
            "refusing to read history")
    if offences:
        log.error("%s", error)
        raise KeyNotReadOnlyError(f"{error}; create a read-only key (reading only) and retry")
