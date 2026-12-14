"""WP-E test kit: synthetic Etherscan V2 fake transport, in-memory sink, config builder.

Everything is synthetic (fake addresses and hashes); nothing touches the network.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from urllib.parse import parse_qsl, urlsplit

from portfolio.config import parse_config
from portfolio.net.http import HttpResponse

WALLET = "0x" + "11" * 20
OTHER = "0x" + "22" * 20
ROUTER = "0x" + "33" * 20
# USDC / WETH are in the default ethereum token registry; FAKE is not.
USDC = "0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48"
WETH = "0xc02aaa39b223fe8d0a0e5c4f27ead9083c756cc2"
FAKE = "0x" + "ee" * 20
SPAMTOK = "0x" + "cc" * 20
NFT = "0x" + "dd" * 20
CANARY = "CANARYKEYZZ9Q8W7E6R5T4Y3U2I1O0P9A8S7D6F5G4H"
NOW = 1_764_547_200_000

UNSUPPORTED_MSG = ("Free API access is not supported for this chain. "
                   "Please upgrade your api plan for full chain coverage.")


def h(n: int) -> str:
    return "0x" + hashlib.sha256(f"tx{n}".encode()).hexdigest()


def cfg_text(chains=("ethereum = 1",), cap=10000, extra_evm="", enabled="true", max_requests=5000):
    return (f'schema_version = 1\n[evm]\nenabled = {enabled}\nresult_cap = {cap}\n'
            f'max_requests = {max_requests}\nrate_per_sec = 1000\nmax_retries = 2\n{extra_evm}\n'
            f'[evm.chains]\n' + "\n".join(chains) +
            f'\n[[wallets]]\nlabel = "main"\naddress = "{WALLET}"\n')


def make_cfg(**kw):
    return parse_config(cfg_text(**kw))


class MemorySink:
    def __init__(self):
        self.records, self._keys = [], set()

    def write(self, rec):
        key = (rec.run_id, rec.source, rec.seq)
        assert key not in self._keys
        self._keys.add(key)
        sha = hashlib.sha256(rec.body_text.encode()).hexdigest() if rec.body_text is not None else ""
        out = replace(rec, raw_ref=f"raw/{rec.run_id}/{rec.source}/{rec.seq:06d}.json", body_sha256=sha)
        self.records.append(out)
        return out


def normal(n, block, *, frm=WALLET, to=OTHER, value=0, gas_used=21000, gas_price=10**9, err="0",
           input_="0x", method="", fname="", ts=1_700_000_000):
    return {"blockNumber": str(block), "timeStamp": str(ts + block), "hash": h(n), "from": frm,
            "to": to, "value": str(value), "gas": "100000", "gasPrice": str(gas_price),
            "gasUsed": str(gas_used), "isError": err, "txreceipt_status": "0" if err == "1" else "1",
            "input": input_, "methodId": method, "functionName": fname, "contractAddress": ""}


def tok(n, block, *, contract=USDC, frm=WALLET, to=OTHER, value=0, symbol="USDC", name="USD Coin",
        decimals=6, ts=1_700_000_000):
    return {"blockNumber": str(block), "timeStamp": str(ts + block), "hash": h(n), "from": frm,
            "to": to, "contractAddress": contract, "value": str(value), "tokenName": name,
            "tokenSymbol": symbol, "tokenDecimal": str(decimals), "gasUsed": "50000",
            "gasPrice": "1000000000"}


def internal(n, block, *, frm=ROUTER, to=WALLET, value=0, trace="0_1", ts=1_700_000_000):
    return {"blockNumber": str(block), "timeStamp": str(ts + block), "hash": h(n), "from": frm,
            "to": to, "value": str(value), "contractAddress": "", "type": "call",
            "traceId": trace, "isError": "0", "errCode": ""}


def nft(n, block, *, contract=NFT, frm=OTHER, to=WALLET, token_id="7", symbol="PUNK", ts=1_700_000_000):
    return {"blockNumber": str(block), "timeStamp": str(ts + block), "hash": h(n), "from": frm,
            "to": to, "contractAddress": contract, "tokenID": token_id, "tokenName": "Punks",
            "tokenSymbol": symbol, "tokenDecimal": "0"}


class FakeEtherscan:
    """Serves {(chainid, action): [rows]} like Etherscan V2: asc by block, page 1, `offset` cap."""

    def __init__(self, data, *, key=CANARY, head=1000, unsupported_chains=(), script=None):
        self.data, self.key, self.head = data, key, head
        self.unsupported = set(unsupported_chains)
        self.script = script or {}          # (chainid, action) -> list of canned (status, text), consumed
        self.calls = []                     # parsed query dicts
        self.urls = []

    def __call__(self, method, url, headers, body, timeout):
        self.urls.append(url)
        if "etherscan" not in url:
            return self._r({"code": -1, "msg": "no fixture"})
        q = dict(parse_qsl(urlsplit(url).query, keep_blank_values=True))
        self.calls.append(q)
        chain, action = int(q["chainid"]), q["action"]
        canned = self.script.get((chain, action))
        if canned:
            st, text = canned.pop(0)
            return HttpResponse(st, {}, text, 1)
        if q.get("apikey") != self.key:
            return self._r({"status": "0", "message": "NOTOK", "result": "Invalid API Key"})
        if chain in self.unsupported:
            return self._r({"status": "0", "message": "NOTOK", "result": UNSUPPORTED_MSG})
        if action == "eth_blockNumber":
            return self._r({"jsonrpc": "2.0", "id": 1, "result": hex(self.head)})
        rows = [r for r in self.data.get((chain, action), [])
                if int(q["startblock"]) <= int(r["blockNumber"]) <= int(q["endblock"])]
        rows.sort(key=lambda r: int(r["blockNumber"]))
        rows = rows[: int(q["offset"])]
        if not rows:
            return self._r({"status": "0", "message": "No transactions found", "result": []})
        return self._r({"status": "1", "message": "OK", "result": rows})

    @staticmethod
    def _r(obj):
        return HttpResponse(200, {}, json.dumps(obj), 1)

    def action_calls(self, action):
        return [c for c in self.calls if c["action"] == action]
