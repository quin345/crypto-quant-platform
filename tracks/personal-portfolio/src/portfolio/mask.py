"""Address / hash masking (SPEC-002 section 5.0)."""
from __future__ import annotations

import re

_ELLIPSIS = "…"
_HEX64 = re.compile(r"(?<![0-9a-zA-Z])0x[0-9a-fA-F]{64}(?![0-9a-zA-Z])")
_HEX40 = re.compile(r"(?<![0-9a-zA-Z])0x[0-9a-fA-F]{40}(?![0-9a-zA-Z])")


def mask_address(s: str) -> str:
    """`s[:6] + "…" + s[-4:]` if len(s) >= 12 else s."""
    return s[:6] + _ELLIPSIS + s[-4:] if len(s) >= 12 else s


def mask_hex(s: str) -> str:
    """Same rule as `mask_address`, used for tx hashes."""
    return mask_address(s)


def mask_text(s: str) -> str:
    """Mask every 0x+40-hex address and 0x+64-hex hash embedded in free text."""
    s = _HEX64.sub(lambda m: mask_hex(m.group(0)), s)
    return _HEX40.sub(lambda m: mask_address(m.group(0)), s)
