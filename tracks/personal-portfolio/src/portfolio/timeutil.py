"""Clock and calendar helpers. Only the CLI may call `now_ms()` (SPEC-002 section 5.0)."""
from __future__ import annotations

import re
import time
from collections.abc import Collection
from datetime import datetime, timezone

_DAY_MS = 86_400_000
_RUN_ID_RE = re.compile(r"^(\d{8}T\d{6}Z)(?:-\d+)?$")


def now_ms() -> int:
    return time.time_ns() // 1_000_000


def _dt(ts_ms: int) -> datetime:
    return datetime.fromtimestamp(ts_ms // 1000, tz=timezone.utc)


def new_run_id(now_ms: int, existing: Collection[str]) -> str:
    """"YYYYMMDDTHHMMSSZ" (UTC); if taken append "-2", "-3", ..."""
    base = _dt(now_ms).strftime("%Y%m%dT%H%M%SZ")
    if base not in existing:
        return base
    n = 2
    while f"{base}-{n}" in existing:
        n += 1
    return f"{base}-{n}"


def run_id_to_ms(run_id: str) -> int:
    m = _RUN_ID_RE.match(run_id)
    if m is None:
        raise ValueError(f"not a run id: {run_id!r}")
    dt = datetime.strptime(m.group(1), "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
    return int(dt.timestamp()) * 1000


def month_key(ts_ms: int) -> str:
    return _dt(ts_ms).strftime("%Y-%m")


def day_start_ms(ts_ms: int) -> int:
    return (ts_ms // _DAY_MS) * _DAY_MS
