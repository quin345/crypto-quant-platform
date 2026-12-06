"""Minimal ABI helpers: selectors, encode/decode, string sanitization (SPEC-002 section 5.13.2)."""
from __future__ import annotations

import unicodedata

BALANCE_OF = "0x70a08231"
DECIMALS = "0x313ce567"
SYMBOL = "0x95d89b41"
TOKEN_OF_OWNER_BY_INDEX = "0x2f745c59"
POSITIONS = "0x99fbab88"
FACTORY = "0xc45a0155"
GET_POOL = "0x1698ee82"
SLOT0 = "0x3850c7bd"
COLLECT = "0xfc6f7865"
TRANSFER_TOPIC = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"
EIP1967_IMPL_SLOT = "0x360894a13ba1a3210667c828492db98dca3e2076cc3735a920a3ca505d382bbc"
EIP1967_BEACON_SLOT = "0xa3f0ad74e5423aebfd80d3ef4346578335a9a72aeaee59ff6cb3582b35133d50"

# name -> canonical signature, for the optional keccak self-check in tests
SIGNATURES = {
    "BALANCE_OF": "balanceOf(address)",
    "DECIMALS": "decimals()",
    "SYMBOL": "symbol()",
    "TOKEN_OF_OWNER_BY_INDEX": "tokenOfOwnerByIndex(address,uint256)",
    "POSITIONS": "positions(uint256)",
    "FACTORY": "factory()",
    "GET_POOL": "getPool(address,address,uint24)",
    "SLOT0": "slot0()",
    "COLLECT": "collect((uint256,address,uint128,uint128))",
    "TRANSFER_TOPIC": "Transfer(address,address,uint256)",
}

ZERO_ADDRESS = "0x" + "00" * 20
MAX_DECIMALS = 77
MAX_UINT128 = 2 ** 128 - 1


def _pad_address(addr: str) -> str:
    a = addr.lower()
    a = a[2:] if a.startswith("0x") else a
    if len(a) != 40 or any(c not in "0123456789abcdef" for c in a):
        raise ValueError("invalid address")
    return a.rjust(64, "0")


def pad_topic(addr: str) -> str:
    return "0x" + _pad_address(addr)


def encode_call(selector: str, *args: int | str) -> str:
    """str arg = address (left-padded to 32 bytes); int arg = uint256."""
    out = [selector]
    for a in args:
        if isinstance(a, str):
            out.append(_pad_address(a))
        else:
            if a < 0 or a >= 2 ** 256:
                raise ValueError("uint256 out of range")
            out.append(format(a, "064x"))
    return "".join(out)


def decode_words(hexdata: str) -> list[int]:
    h = hexdata[2:] if hexdata[:2] in ("0x", "0X") else hexdata
    if len(h) % 64 != 0:
        raise ValueError("ABI data length is not a multiple of 32 bytes")
    int(h or "0", 16)  # ValueError on non-hex
    return [int(h[i:i + 64], 16) for i in range(0, len(h), 64)]


def to_signed(word: int, bits: int = 256) -> int:
    # SPEC-002: sign-extended 256-bit words; `bits` kept for API symmetry.
    return word - 2 ** bits if word >= 2 ** (bits - 1) else word


def word_to_address(word: int) -> str:
    return "0x" + format(word & ((1 << 160) - 1), "040x")


def sanitize_symbol(s: str) -> str | None:
    s = "".join(" " if ch.isspace() else ch for ch in s)
    s = "".join(ch for ch in s if unicodedata.category(ch) not in ("Cc", "Cf", "Co", "Cs"))
    s = " ".join(s.split()).strip()
    if not s:
        return None
    if len(s) > 32:
        s = s[:31] + "…"
    return s


def decode_string(hexdata: str) -> str | None:
    """Dynamic string (offset 32) or bytes32; sanitized. None if undecodable/empty."""
    try:
        h = hexdata[2:] if hexdata[:2] in ("0x", "0X") else hexdata
        raw = bytes.fromhex(h)
        words = decode_words(hexdata)
    except ValueError:
        return None
    if len(words) >= 2 and words[0] == 32:
        n = words[1]
        if n > len(raw) - 64:
            return None
        data = raw[64:64 + n]
    elif len(words) == 1:
        data = raw.rstrip(b"\x00")
    else:
        return None
    return sanitize_symbol(data.decode("utf-8", errors="replace"))
