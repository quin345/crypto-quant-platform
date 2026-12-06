"""WP-B test kit: in-memory RawSink, fake multiplexed transport, config builders.

Everything is synthetic; nothing touches the network. WP-A pieces (RawStore, parse_config) are
replaced by fakes here, per SPEC-002 section 5.3 (lazy-import / injection seams).
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qsl, urlsplit

import pytest

from portfolio.net.http import HttpResponse
from portfolio.types import (
    AppConfig, BinanceConfig, BinanceCredentials, GeneralConfig, LpManagerConfig, NetworkConfig,
    PricingConfig, TokenConfig, WalletConfig,
)

FX = Path(__file__).parent / "fixtures"
FORBIDDEN_PARAMS = {"signature", "timestamp", "recvwindow", "apikey", "x-mbx-apikey"}

WALLET = "0x" + "11" * 20
PM = "0x46a15b0b27311cedf172ab29e4f4766fbe7f4364"
FACTORY = "0x0bfbcf9fa4f9c56b0f40a671ad40e0805a091865"
USDT_BSC = "0x55d398326f99059ff775485246999027b3197955"
WBNB = "0xbb4cdb9cbd36b01bd1cbaebf2de08d9173bc095c"
POOL = "0x" + "cd" * 20
NOW = 1764547200000 + 86_400_000        # fixture events fall inside the 90 d lookback
SECRET = "NhqPtmdSJYdKjVHjA7PZj4Mge3R5YNiP1e3UZjInClVN65XAbvqqM6A7H5fATj0j"
API_KEY = "FAKEAPIKEYFORTESTS0000000000000000000000000000000000000000000000"


def _walk_keys(obj):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield str(k)
            yield from _walk_keys(v)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            yield from _walk_keys(v)


class MemorySink:
    """RawSink fake mirroring RawStore's contract (raw_ref format, sha256, forbidden params)."""

    def __init__(self) -> None:
        self.records = []
        self._keys = set()

    def write(self, rec):
        if any(k.lower() in FORBIDDEN_PARAMS for k in _walk_keys(rec.params)):
            raise ValueError("secret-bearing key in params")
        key = (rec.run_id, rec.source, rec.seq)
        if key in self._keys:
            raise ValueError("raw file collision")
        self._keys.add(key)
        sha = hashlib.sha256(rec.body_text.encode()).hexdigest() if rec.body_text is not None else ""
        out = replace(rec, raw_ref=f"raw/{rec.run_id}/{rec.source}/{rec.seq:06d}.json", body_sha256=sha)
        self.records.append(out)
        return out

    def by(self, **kw):
        return [r for r in self.records if all(getattr(r, k) == v for k, v in kw.items())]


class FakeTransport:
    """(method, url, headers, body, timeout) -> HttpResponse, for Binance and JSON-RPC.

    binance_overrides: {(method, path): fn(query: dict, n: int) -> (status, headers, body) | None}
    rpc_files: fixture file stems (listed order = match priority, after rpc_extra entries).
    """

    def __init__(self, rpc_files=(), binance_overrides=None, rpc_extra=(), url_rules=None) -> None:
        self.binance = {}
        for p in sorted((FX / "binance").glob("*.json")):
            d = json.loads(p.read_text())
            self.binance[(d["method"], d["path"])] = d
        self.rpc_entries = [{**e, "_used": 0} for e in rpc_extra]
        self.url_rules = url_rules or {}      # {url substring: (status, text)}
        for stem in rpc_files:
            for e in json.loads((FX / "rpc" / f"{stem}.json").read_text()):
                self.rpc_entries.append({**e, "_used": 0})
        self.overrides = binance_overrides or {}
        self.calls = []            # (method, url, headers, body)
        self.binance_calls = []    # (method, path, query dict, headers)
        self.rpc_payloads = []
        self.counts = {}

    def __call__(self, method, url, headers, body, timeout):
        self.calls.append((method, url, dict(headers), body))
        parts = urlsplit(url)
        if parts.hostname and ("binance" in parts.hostname):
            return self._binance(method, parts, headers)
        for frag, (st, text) in self.url_rules.items():
            if frag in url:
                self.rpc_payloads.append(json.loads(body))
                return HttpResponse(st, {}, text, 1)
        return self._rpc(url, body)

    def _binance(self, method, parts, headers):
        query = dict(parse_qsl(parts.query, keep_blank_values=True))
        key = (method, parts.path)
        self.binance_calls.append((method, parts.path, query, dict(headers)))
        n = self.counts[key] = self.counts.get(key, 0) + 1
        if key in self.overrides:
            r = self.overrides[key](query, n)
            if r is not None:
                st, hd, bd = r
                return HttpResponse(st, {k.lower(): v for k, v in hd.items()},
                                    bd if isinstance(bd, str) else json.dumps(bd), 1)
        d = self.binance.get(key)
        if d is None:
            return HttpResponse(404, {}, json.dumps({"code": -1, "msg": "no fixture"}), 1)
        return HttpResponse(d["status"], {k.lower(): v for k, v in d["headers"].items()},
                            json.dumps(d["body"]), 1)

    def _rpc(self, url, body):
        payload = json.loads(body)
        self.rpc_payloads.append(payload)
        method, params = payload["method"], payload["params"]
        to = data = None
        if method == "eth_call":
            to, data = params[0]["to"].lower(), params[0]["data"].lower()
        for e in self.rpc_entries:
            m = e["match"]
            if m["method"] != method:
                continue
            if "to" in m and m["to"].lower() != to:
                continue
            if "data_prefix" in m and not (data or "").startswith(m["data_prefix"].lower()):
                continue
            if "times" in e and e["_used"] >= e["times"]:
                continue
            e["_used"] += 1
            hdrs = {k.lower(): v for k, v in e.get("headers", {}).items()}
            if "text" in e:
                return HttpResponse(e["status"], hdrs, e["text"], 1)
            resp = dict(e["response"])
            resp["id"] = payload["id"]
            return HttpResponse(e["status"], hdrs, json.dumps(resp), 1)
        resp = {"jsonrpc": "2.0", "id": payload["id"],
                "error": {"code": -32000, "message": "no fixture matched"}}
        return HttpResponse(200, {}, json.dumps(resp), 1)


def make_binance_cfg(**kw) -> BinanceConfig:
    d = dict(enabled=True, spot_base_url="https://api.binance.com",
             futures_base_url="https://fapi.binance.com", recv_window_ms=5000, min_interval_ms=0,
             max_retries=1, timeout_s=5.0, history_lookback_days=90,
             window_days={"deposits": 90, "withdrawals": 90, "futures_income": 7,
                          "earn_flexible_rewards": 30, "earn_locked_rewards": 30},
             max_pages_per_window=20, spot_trade_quotes=("USDT", "USDC", "FDUSD", "BTC", "BNB"),
             spot_trade_symbols_extra=(), spot_trades_max_symbols=40, spot_trades_max_pages=3,
             futures_enabled=True, earn_enabled=True)
    d.update(kw)
    return BinanceConfig(**d)


def make_network(key="bsc", **kw) -> NetworkConfig:
    d = dict(key=key, chain_id=56, rpc_url="https://rpc.example.invalid/KEYSEGMENT0123456789ABCDEF",
             native_symbol="BNB", native_price_symbol="BNB", min_interval_ms=0, max_retries=2,
             timeout_s=5.0, logs_max_block_range=5000, discovery_blocks=0, check_proxies=True,
             tokens=(TokenConfig(USDT_BSC, "USDT", 18, "USDT"),
                     TokenConfig("0x8ac76a51cc950d9822d68b83fe1ad97b32cd580d", "USDC", 18, "USDC"),
                     TokenConfig(WBNB, "WBNB", 18, "BNB"),
                     TokenConfig("0x7130d2a12b9bcbfae4f2634d864a1ee1ce3ead9c", "BTCB", 18, "BTC")),
             lp_managers=(LpManagerConfig("pancakeswap_v3", PM, FACTORY, 50),))
    d.update(kw)
    return NetworkConfig(**d)


def make_cfg(networks=None, wallets=None, binance=None) -> AppConfig:
    nets = networks if networks is not None else {"bsc": make_network()}
    wl = wallets if wallets is not None else (WalletConfig("main", WALLET, tuple(nets)),)
    return AppConfig(
        schema_version=1,
        general=GeneralConfig(True, 0.4, 0.6, 25.0, 24.0, 0.0, 8, "dashboard.html"),
        pricing=PricingConfig("https://api.binance.com", "USDT", ("USDTUSD",), ("USDT", "USDC")),
        binance=binance or make_binance_cfg(), networks=nets, wallets=wl)


class FakeClock:
    """Manual clock whose sleep() advances it; records sleeps."""

    def __init__(self) -> None:
        self.t = 1000.0
        self.sleeps = []

    def now(self) -> float:
        return self.t

    def sleep(self, s: float) -> None:
        self.sleeps.append(s)
        self.t += s


@pytest.fixture(scope="session")
def kit():
    return SimpleNamespace(
        MemorySink=MemorySink, FakeTransport=FakeTransport, FakeClock=FakeClock, make_cfg=make_cfg,
        make_network=make_network, make_binance_cfg=make_binance_cfg, NOW=NOW, WALLET=WALLET,
        PM=PM, FACTORY=FACTORY, POOL=POOL, USDT_BSC=USDT_BSC, WBNB=WBNB, SECRET=SECRET,
        API_KEY=API_KEY, creds=BinanceCredentials(API_KEY, SECRET),
        ALL_RPC=("01_lp_v5", "02_wallet", "90_generic"), rpc_entry=rpc_entry, load_rpc=load_rpc)


def rpc_entry(method, result=None, *, to=None, data_prefix=None, status=200, error=None, text=None,
              headers=None, times=None):
    m = {"method": method}
    if to:
        m["to"] = to
    if data_prefix:
        m["data_prefix"] = data_prefix
    e = {"match": m, "status": status}
    if error is not None:
        e["response"] = {"jsonrpc": "2.0", "id": 1, "error": error}
    elif result is not None:
        e["response"] = {"jsonrpc": "2.0", "id": 1, "result": result}
    if text is not None:
        e["text"] = text
    if headers:
        e["headers"] = headers
    if times:
        e["times"] = times
    return e


def load_rpc(stem):
    return json.loads((FX / "rpc" / f"{stem}.json").read_text())
