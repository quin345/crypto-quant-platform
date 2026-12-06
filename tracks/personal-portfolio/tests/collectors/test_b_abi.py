import json
from pathlib import Path

import pytest

from portfolio.onchain import abi

FX = Path(__file__).parent / "fixtures" / "rpc"


# ---- test-only pure-Python Keccak-256 (NOT sha3-256: padding byte 0x01), used to check selectors
_RC = [0x0000000000000001, 0x0000000000008082, 0x800000000000808A, 0x8000000080008000,
       0x000000000000808B, 0x0000000080000001, 0x8000000080008081, 0x8000000000008009,
       0x000000000000008A, 0x0000000000000088, 0x0000000080008009, 0x000000008000000A,
       0x000000008000808B, 0x800000000000008B, 0x8000000000008089, 0x8000000000008003,
       0x8000000000008002, 0x8000000000000080, 0x000000000000800A, 0x800000008000000A,
       0x8000000080008081, 0x8000000000008080, 0x0000000080000001, 0x8000000080008008]
_ROT = [[0, 36, 3, 41, 18], [1, 44, 10, 45, 2], [62, 6, 43, 15, 61], [28, 55, 25, 21, 56],
        [27, 20, 39, 8, 14]]
_M = (1 << 64) - 1


def _rol(x, n):
    n %= 64
    return ((x << n) | (x >> (64 - n))) & _M if n else x


def _f(a):
    for rc in _RC:
        c = [a[x][0] ^ a[x][1] ^ a[x][2] ^ a[x][3] ^ a[x][4] for x in range(5)]
        d = [c[(x - 1) % 5] ^ _rol(c[(x + 1) % 5], 1) for x in range(5)]
        a = [[a[x][y] ^ d[x] for y in range(5)] for x in range(5)]
        b = [[0] * 5 for _ in range(5)]
        for x in range(5):
            for y in range(5):
                b[y][(2 * x + 3 * y) % 5] = _rol(a[x][y], _ROT[x][y])
        a = [[b[x][y] ^ ((~b[(x + 1) % 5][y]) & b[(x + 2) % 5][y]) for y in range(5)] for x in range(5)]
        a[0][0] ^= rc
    return a


def keccak256(data: bytes) -> bytes:
    rate = 136
    msg = bytearray(data) + b"\x01"
    msg += b"\x00" * (-len(msg) % rate)
    msg[-1] |= 0x80
    a = [[0] * 5 for _ in range(5)]
    for off in range(0, len(msg), rate):
        for i in range(rate // 8):
            a[i % 5][i // 5] ^= int.from_bytes(msg[off + 8 * i: off + 8 * i + 8], "little")
        a = _f(a)
    out = b"".join(a[i % 5][i // 5].to_bytes(8, "little") for i in range(4))
    return out


def test_keccak_known_answers():
    assert keccak256(b"").hex() == "c5d2460186f7233c927e7db2dcc703c0e500b653ca82273b7bfad8045d85a470"
    assert keccak256(b"transfer(address,uint256)")[:4].hex() == "a9059cbb"


@pytest.mark.parametrize("name", sorted(abi.SIGNATURES))
def test_selectors_match_keccak(name):
    digest = keccak256(abi.SIGNATURES[name].encode())
    const = getattr(abi, name)
    expected = "0x" + (digest.hex() if name == "TRANSFER_TOPIC" else digest[:4].hex())
    assert const == expected


def test_eip1967_slots():
    impl = int.from_bytes(keccak256(b"eip1967.proxy.implementation"), "big") - 1
    beacon = int.from_bytes(keccak256(b"eip1967.proxy.beacon"), "big") - 1
    assert abi.EIP1967_IMPL_SLOT == "0x" + format(impl, "064x")
    assert abi.EIP1967_BEACON_SLOT == "0x" + format(beacon, "064x")


# ---- ABI helpers
def test_to_signed_abi1():
    assert abi.to_signed(0xfffffffffffffffffffffffffffffffffffffffffffffffffffffffffff2764c) == -887220
    assert abi.to_signed(5) == 5


def test_encode_call_token_of_owner_by_index():
    owner = "0x" + "ab" * 20
    data = abi.encode_call(abi.TOKEN_OF_OWNER_BY_INDEX, owner, 3)
    assert data == "0x2f745c59" + "0" * 24 + "ab" * 20 + format(3, "064x")
    with pytest.raises(ValueError):
        abi.encode_call(abi.BALANCE_OF, "0x1234")


def test_decode_words_and_address():
    w = abi.decode_words("0x" + format(1, "064x") + format(2, "064x"))
    assert w == [1, 2]
    assert abi.word_to_address(int("55d398326f99059ff775485246999027b3197955", 16)) == \
        "0x55d398326f99059ff775485246999027b3197955"
    with pytest.raises(ValueError):
        abi.decode_words("0x1234")


def _sym_fixture():
    return {e["match"]["to"]: e["response"]["result"] for e in json.loads((FX / "symbols.json").read_text())}


def test_decode_string_dynamic_bytes32_and_malicious():
    m = _sym_fixture()
    assert abi.decode_string(m["0x" + "a1" * 20]) == "USDT"
    assert abi.decode_string(m["0x" + "a2" * 20]) == "MKR"
    bad = abi.decode_string(m["0x" + "a3" * 20])
    assert bad == "<img src=x onerror=alert(1)>"          # bidi override removed, '<' kept as text
    assert "‮" not in bad and not abi.decode_string("0x")


def test_sanitize_symbol():
    assert abi.sanitize_symbol("A‮B​C\x00D") == "ABCD"
    assert abi.sanitize_symbol("  a \n\t b  ") == "a b"
    assert abi.sanitize_symbol("‮\x00 ") is None
    long = "X" * 100
    out = abi.sanitize_symbol(long)
    assert len(out) == 32 and out.endswith("…") and out[:31] == "X" * 31
