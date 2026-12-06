"""Append-only raw store (SPEC-002 section 5.6). Implements `RawSink`."""
from __future__ import annotations

import dataclasses
import hashlib
import json
import logging
import os
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from portfolio.types import RawRecord

log = logging.getLogger("portfolio.raw_store")

FORBIDDEN_PARAM_KEYS = frozenset({"signature", "timestamp", "recvwindow", "apikey", "x-mbx-apikey"})
_SAFE_COMPONENT = re.compile(r"^[A-Za-z0-9._-]+$")
_META_EXCLUDE = ("body_text", "raw_ref")


def _check_params(obj: Any, path: str = "params") -> None:
    if isinstance(obj, dict):
        for k, v in obj.items():
            if str(k).lower() in FORBIDDEN_PARAM_KEYS:
                raise ValueError(f"secret/signing parameter {str(k)!r} must not be stored in raw params")
            _check_params(v, f"{path}.{k}")
    elif isinstance(obj, (list, tuple)):
        for i, v in enumerate(obj):
            _check_params(v, f"{path}[{i}]")


def _component(name: str, what: str) -> str:
    if not _SAFE_COMPONENT.match(name) or name in (".", ".."):
        raise ValueError(f"unsafe {what} for raw path: {name!r}")
    return name


class RawStore:
    """`raw/<run_id>/<source>/<seq:06d>.json`, created exclusively, mode 0600."""

    def __init__(self, raw_dir: Path) -> None:
        self.raw_dir = Path(raw_dir)
        self._base = self.raw_dir.parent   # raw_ref is relative to the data root

    def write(self, rec: RawRecord) -> RawRecord:
        _check_params(rec.params)
        run_id = _component(rec.run_id, "run_id")
        source = _component(rec.source, "source")
        if rec.seq < 0:
            raise ValueError("seq must be >= 0")
        sha = hashlib.sha256(rec.body_text.encode("utf-8")).hexdigest() if rec.body_text is not None else ""
        directory = self.raw_dir / run_id / source
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        path = directory / f"{rec.seq:06d}.json"
        out = dataclasses.replace(rec, raw_ref=path.relative_to(self._base).as_posix(), body_sha256=sha)
        meta = {f.name: getattr(out, f.name) for f in dataclasses.fields(out)
                if f.name not in _META_EXCLUDE}
        payload = json.dumps({"meta": meta, "body_text": rec.body_text}, sort_keys=True,
                             ensure_ascii=False)
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            raise ValueError(f"raw file collision: {out.raw_ref}") from None
        with open(fd, "w", encoding="utf-8") as fh:
            fh.write(payload)
        return out

    def run_ids(self) -> list[str]:
        if not self.raw_dir.is_dir():
            return []
        return sorted(p.name for p in self.raw_dir.iterdir() if p.is_dir())

    def iter_records(self, *, run_id: str | None = None,
                     source: str | None = None) -> Iterator[RawRecord]:
        """Ascending by (run_id, source, seq). Unreadable files are logged and skipped."""
        runs = [run_id] if run_id is not None else self.run_ids()
        for rid in runs:
            rdir = self.raw_dir / rid
            if not rdir.is_dir():
                continue
            sources = [source] if source is not None else sorted(
                p.name for p in rdir.iterdir() if p.is_dir())
            for src in sources:
                sdir = rdir / src
                if not sdir.is_dir():
                    continue
                for path in sorted(sdir.glob("*.json")):
                    rec = self._read(path)
                    if rec is not None:
                        yield rec

    def _read(self, path: Path) -> RawRecord | None:
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
            meta = dict(doc["meta"])
            return RawRecord(body_text=doc.get("body_text"),
                             raw_ref=path.relative_to(self._base).as_posix(), **meta)
        except (OSError, ValueError, KeyError, TypeError) as e:
            # SPEC-002 ambiguity: spec silent on corrupt raw files; skip loudly instead of
            # bricking every later build (the file name is logged, never its content).
            log.error("skipping unreadable raw file %s (%s)", path.name, type(e).__name__)
            return None
