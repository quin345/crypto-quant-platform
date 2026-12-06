"""Logging setup with secret/address redaction (SPEC-002 sections 5.0, 5.3.1, 8.1)."""
from __future__ import annotations

import logging
import os
import re
import sys
import traceback
from collections.abc import Sequence

from portfolio.mask import mask_address, mask_hex
from portfolio.types import Paths

_SIG_RE = re.compile(r"signature=[0-9a-fA-F]+")
_HEX64 = re.compile(r"(?<![0-9a-zA-Z])0x[0-9a-fA-F]{64}(?![0-9a-zA-Z])")
_HEX40 = re.compile(r"(?<![0-9a-zA-Z])0x[0-9a-fA-F]{40}(?![0-9a-zA-Z])")
_MARK = "_portfolio_handler"


class RedactingFilter(logging.Filter):
    """Replaces secret values, `signature=<hex>`, and masks 0x40-hex addresses / 0x64-hex hashes."""

    def __init__(self, redact: Sequence[str] = ()) -> None:
        super().__init__()
        # longest first so a secret that contains another is fully replaced
        self._secrets = sorted({r for r in redact if r}, key=len, reverse=True)

    def redact(self, text: str) -> str:
        for sec in self._secrets:
            text = text.replace(sec, "***")
        text = _SIG_RE.sub("signature=***", text)
        text = _HEX64.sub(lambda m: mask_hex(m.group(0)), text)
        return _HEX40.sub(lambda m: mask_address(m.group(0)), text)

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = self.redact(record.getMessage())
        record.args = None
        if record.exc_info:
            etype, evalue, etb = record.exc_info
            record.exc_text = self.redact("".join(traceback.format_exception(etype, evalue, etb)))
            record.exc_info = None
        elif record.exc_text:
            record.exc_text = self.redact(record.exc_text)
        if record.stack_info:
            record.stack_info = self.redact(record.stack_info)
        return True


def setup_logging(paths: Paths, run_id: str, redact: Sequence[str] = (), *,
                  verbose: bool = False) -> None:
    """stderr (INFO or DEBUG) + `paths.logs/run-<run_id>.log` (mode 0600), both redacted."""
    logger = logging.getLogger("portfolio")
    for h in list(logger.handlers):
        if getattr(h, _MARK, False):
            logger.removeHandler(h)
            h.close()
    level = logging.DEBUG if verbose else logging.INFO
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    flt = RedactingFilter(redact)

    paths.logs.mkdir(mode=0o700, parents=True, exist_ok=True)
    log_path = paths.logs / f"run-{run_id}.log"
    fd = os.open(log_path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    os.close(fd)
    handlers: list[logging.Handler] = [logging.StreamHandler(sys.stderr),
                                       logging.FileHandler(log_path, encoding="utf-8")]
    for h in handlers:
        h.setLevel(level)
        h.setFormatter(fmt)
        h.addFilter(flt)
        setattr(h, _MARK, True)
        logger.addHandler(h)
    logger.setLevel(level)
