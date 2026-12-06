"""Minimal paced/retrying HTTP client over urllib (SPEC-002 sections 5.3.2, 5.14).

Stdlib only. Never logs headers, query strings or bodies. Also hosts RecordEmitter,
the small helper collectors use to turn each request into exactly one RawRecord.
"""
from __future__ import annotations

import http.client
import json
import logging
import random
import re
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode, urlsplit

from portfolio.types import RawRecord, RawSink

log = logging.getLogger("portfolio.net.http")

USER_AGENT = "portfolio-dashboard/0.1"


@dataclass(frozen=True)
class HttpResponse:
    status: int
    headers: dict[str, str]        # lower-cased names
    text: str
    elapsed_ms: int


Transport = Callable[[str, str, dict[str, str], "bytes | None", float], HttpResponse]


class HttpTransportError(Exception):
    """Network failure after retries."""


class HttpBanned(Exception):
    """HTTP 418 (IP ban)."""


def _urllib_transport(method: str, url: str, headers: dict[str, str],
                      body: bytes | None, timeout_s: float) -> HttpResponse:
    req = urllib.request.Request(url, data=body, method=method, headers=headers)
    t0 = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:  # noqa: S310
            status = resp.status
            hdrs = {k.lower(): v for k, v in resp.headers.items()}
            raw = resp.read()
    except urllib.error.HTTPError as exc:
        status = exc.code
        hdrs = {k.lower(): v for k, v in (exc.headers.items() if exc.headers else [])}
        try:
            raw = exc.read()
        except Exception:  # noqa: BLE001 - body of an error response is best effort
            raw = b""
        finally:
            exc.close()
    except http.client.HTTPException as exc:
        raise OSError(str(exc)) from None
    return HttpResponse(status, hdrs, raw.decode("utf-8", errors="replace"),
                        int((time.monotonic() - t0) * 1000))


_LONG_TOKEN = re.compile(r"[A-Za-z0-9_-]{20,}")


def _loggable_path(url: str) -> str:
    # Some RPC providers embed an API key in the URL path: hide long opaque segments.
    return _LONG_TOKEN.sub("<redacted>", urlsplit(url).path)


class HttpClient:
    def __init__(self, *, min_interval_ms: int, max_retries: int, timeout_s: float,
                 backoff_base_s: float = 1.0, backoff_max_s: float = 60.0,
                 user_agent: str = USER_AGENT,
                 transport: Transport | None = None,
                 sleep: Callable[[float], None] = time.sleep,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self._min_interval_s = max(0, min_interval_ms) / 1000.0
        self._max_retries = max(0, max_retries)
        self._timeout_s = timeout_s
        self._backoff_base_s = backoff_base_s
        self._backoff_max_s = backoff_max_s
        self._user_agent = user_agent
        self._transport: Transport = transport or _urllib_transport
        self._sleep = sleep
        self._clock = clock
        self._rng = random.Random()
        self._last_start: float | None = None
        self.stats: dict[str, int] = {"requests": 0, "retries": 0, "http_429": 0,
                                      "http_5xx": 0, "transport_errors": 0}

    # ------------------------------------------------------------------ internals
    def _pace(self) -> None:
        if self._last_start is not None and self._min_interval_s > 0:
            wait = self._min_interval_s - (self._clock() - self._last_start)
            if wait > 0:
                self._sleep(wait)
        self._last_start = self._clock()

    def _retry_delay(self, attempt: int, retry_after: str | None) -> float:
        if retry_after is not None:
            try:
                return min(self._backoff_max_s, max(0.0, float(retry_after.strip())))
            except ValueError:
                pass  # HTTP-date form is not supported: fall back to backoff
        base = min(self._backoff_max_s, self._backoff_base_s * (2 ** attempt))
        return base * self._rng.uniform(0.5, 1.0)

    # ------------------------------------------------------------------ public
    def request(self, method: str, url: str, *, query: Sequence[tuple[str, str]] = (),
                headers: Mapping[str, str] | None = None, json_body: Any = None) -> HttpResponse:
        full = url
        if query:
            full += ("&" if "?" in url else "?") + urlencode(list(query))
        hdrs = {"User-Agent": self._user_agent, "Accept": "application/json"}
        if headers:
            hdrs.update(headers)
        body: bytes | None = None
        if json_body is not None:
            body = json.dumps(json_body).encode("utf-8")
            hdrs["Content-Type"] = "application/json"
        path = _loggable_path(full)
        attempt = 0
        while True:
            self._pace()
            self.stats["requests"] += 1
            try:
                resp = self._transport(method, full, hdrs, body, self._timeout_s)
            except OSError as exc:
                self.stats["transport_errors"] += 1
                if attempt >= self._max_retries:
                    raise HttpTransportError(str(exc)[:200]) from None
                self.stats["retries"] += 1
                self._sleep(self._retry_delay(attempt, None))
                attempt += 1
                continue
            log.debug("%s %s -> %s (%d ms)", method, path, resp.status, resp.elapsed_ms)
            if resp.status == 418:
                raise HttpBanned("HTTP 418")
            if resp.status == 429 or 500 <= resp.status <= 599:
                self.stats["http_429" if resp.status == 429 else "http_5xx"] += 1
                if attempt >= self._max_retries:
                    return resp
                self.stats["retries"] += 1
                self._sleep(self._retry_delay(attempt, resp.headers.get("retry-after")))
                attempt += 1
                continue
            return resp


class RecordEmitter:
    """Builds and writes one RawRecord per request for one (run_id, source)."""

    def __init__(self, sink: RawSink, run_id: str, source: str,
                 clock_ms: Callable[[], int]) -> None:
        self._sink = sink
        self._run_id = run_id
        self._source = source
        self._clock_ms = clock_ms
        self._seq = 0
        self.counts: dict[str, int] = {}
        self.errors: list[str] = []

    def emit(self, *, endpoint: str, scope: str, kind: str, params: Mapping[str, Any],
             status: str, http_status: int | None = None, body_text: str | None = None,
             error: str | None = None, window: tuple[int, int] | None = None,
             truncated: bool = False) -> RawRecord:
        self._seq += 1
        rec = RawRecord(
            run_id=self._run_id, seq=self._seq, source=self._source, endpoint=endpoint,
            scope=scope, kind=kind, params=dict(params),
            window_start_ms=window[0] if window else None,
            window_end_ms=window[1] if window else None,
            fetched_ms=self._clock_ms(), status=status, http_status=http_status,
            body_text=body_text, error=error, truncated=truncated)
        written = self._sink.write(rec)
        self.counts[status] = self.counts.get(status, 0) + 1
        if status == "error" and len(self.errors) < 50:
            self.errors.append(f"{endpoint} {scope}: {(error or '')[:160]}")
        return written

    @property
    def total(self) -> int:
        return self._seq
