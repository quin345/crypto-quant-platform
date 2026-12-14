"""Config loading, defaults merge and validation (SPEC-002 section 5.7)."""
from __future__ import annotations

import copy
import logging
import re
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from portfolio.defaults import DEFAULT_NETWORKS, DEFAULT_WINDOW_DAYS
from portfolio.types import (
    AppConfig, BinanceConfig, BinanceHistoryConfig, ConfigError, EvmChain, EvmConfig, GeneralConfig, LpManagerConfig,
    NetworkConfig, Paths, PricingConfig, SolanaConfig, SolanaTokenConfig, SolanaWalletConfig, TokenConfig,
    TokenKind, WalletConfig,
)
from portfolio.types import (
    HISTORY_OPTIONAL_PRODUCTS, HISTORY_PAGE_SIZES, HISTORY_PRODUCTS, HISTORY_WINDOW_DAYS,
)

log = logging.getLogger("portfolio.config")

_REQ: Any = object()
_KEY_RE = re.compile(r"^[a-z0-9_]+$")
_ADDR_RE = re.compile(r"^0x[0-9a-fA-F]{40}$")
_FILE_RE = re.compile(r"^[A-Za-z0-9._-]+\.html$")

_TOP_KEYS = {"schema_version", "general", "pricing", "binance", "networks", "wallets", "evm", "solana", "trades"}
_GENERAL_KEYS = {"mask_addresses", "concentration_warn_share", "custody_warn_share", "low_base_usd",
                 "stale_after_hours", "dust_usd", "top_assets_in_chart", "dashboard_filename"}
_PRICING_KEYS = {"public_base_url", "quote", "usdt_usd_symbols", "stablecoins"}
_BINANCE_KEYS = {"enabled", "spot_base_url", "futures_base_url", "recv_window_ms", "min_interval_ms",
                 "max_retries", "timeout_s", "history_lookback_days", "window_days",
                 "max_pages_per_window", "spot_trade_quotes", "spot_trade_symbols_extra",
                 "spot_trades_max_symbols", "spot_trades_max_pages", "futures_enabled", "earn_enabled",
                 "history", "portfolio_margin", "papi_base_url"}
_HISTORY_KEYS = {"history_start", "empty_windows_to_stop", "max_lookback_days", "request_budget",
                 "products", "optional_products", "window_days", "page_sizes", "transfer_types",
                 "discover_from_history", "probe_delisted", "futures_symbols_extra",
                 "margin_symbols", "gate_extra_forbidden", "gate_require_ip_restrict"}
_NETWORK_KEYS = {"enabled", "chain_id", "rpc_url", "native_symbol", "native_price_symbol",
                 "min_interval_ms", "max_retries", "timeout_s", "logs_max_block_range",
                 "discovery_blocks", "check_proxies", "tokens", "lp_managers"}
_TOKEN_KEYS = {"address", "symbol", "decimals", "price_symbol", "kind", "note"}
_LP_KEYS = {"protocol", "position_manager", "factory", "max_positions"}
_WALLET_KEYS = {"label", "address", "networks"}


# ---- SPEC-003 WP-E: [evm] section keys -------------------------------------------------
_EVM_KEYS = {"enabled", "base_url", "key_env", "chains", "native_symbols", "rate_per_sec",
             "max_retries", "timeout_s", "result_cap", "max_requests", "start_block"}
# VERIFY: native gas token per chain id, used when neither [evm.native_symbols] nor a default
# [networks.<name>] gives one.
_NATIVE_BY_CHAIN = {1: "ETH", 10: "ETH", 56: "BNB", 137: "POL", 8453: "ETH", 42161: "ETH",
                    43114: "AVAX", 59144: "ETH", 534352: "ETH"}
_ENV_NAME_RE = re.compile(r"^[A-Z][A-Z0-9_]*$")

# --- WP-F (Solana) config section: keys and validators ---------------------------------------
_SOL_KEYS = {"enabled", "rpc_url", "api_key_env", "wallets", "tokens", "min_interval_ms",
             "max_retries", "timeout_s", "max_requests", "max_signature_pages", "start_date"}
_SOL_ADDR_RE = re.compile(r"^[1-9A-HJ-NP-Za-km-z]{32,44}$")   # base58, 32-44 chars (VERIFY)
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
# Seed registry of well-known mints (VERIFY each address against the issuer before first run).
SOLANA_DEFAULT_TOKENS = (
    SolanaTokenConfig("EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v", "USDC"),
    SolanaTokenConfig("Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB", "USDT"),
    SolanaTokenConfig("So11111111111111111111111111111111111111112", "WSOL"),
)


def _fail(where: str, msg: str) -> ConfigError:
    return ConfigError(f"{where}: {msg}")


def _table(v: Any, where: str) -> Mapping[str, Any]:
    if not isinstance(v, dict):
        raise _fail(where, "must be a table")
    return v


def _only(table: Mapping[str, Any], allowed: set[str], where: str) -> None:
    unknown = sorted(set(table) - allowed)
    if unknown:
        raise _fail(where, f"unknown key(s): {', '.join(map(str, unknown))}")


def _get(table: Mapping[str, Any], key: str, typ: type, default: Any, where: str) -> Any:
    if key not in table:
        if default is _REQ:
            raise _fail(where, f"missing required key {key!r}")
        return default
    v = table[key]
    if typ is bool:
        ok = isinstance(v, bool)
    elif typ is int:
        ok = isinstance(v, int) and not isinstance(v, bool)
    elif typ is float:
        ok = isinstance(v, (int, float)) and not isinstance(v, bool)
        if ok:
            v = float(v)
    else:
        ok = isinstance(v, typ)
    if not ok:
        raise _fail(where, f"key {key!r} must be {typ.__name__}")
    return v


def _str_list(table: Mapping[str, Any], key: str, default: tuple[str, ...], where: str,
              *, upper: bool = False) -> tuple[str, ...]:
    if key not in table:
        return default
    v = table[key]
    if not isinstance(v, list) or not all(isinstance(x, str) and x.strip() for x in v):
        raise _fail(where, f"key {key!r} must be a list of non-empty strings")
    return tuple(x.strip().upper() if upper else x.strip() for x in v)


def _range(v: float, lo: float, hi: float | None, key: str, where: str) -> None:
    if v < lo or (hi is not None and v > hi):
        rng = f">= {lo}" if hi is None else f"in [{lo}, {hi}]"
        raise _fail(where, f"key {key!r} must be {rng}")


def _addr(v: Any, where: str, key: str = "address") -> str:
    if not isinstance(v, str) or not _ADDR_RE.match(v):
        raise _fail(where, f"{key} must match 0x + 40 hex characters")
    return v.lower()


# ---------------------------------------------------------------- sections
def _general(t: Mapping[str, Any]) -> GeneralConfig:
    w = "[general]"
    _only(t, _GENERAL_KEYS, w)
    g = GeneralConfig(
        mask_addresses=_get(t, "mask_addresses", bool, True, w),
        concentration_warn_share=_get(t, "concentration_warn_share", float, 0.40, w),
        custody_warn_share=_get(t, "custody_warn_share", float, 0.60, w),
        low_base_usd=_get(t, "low_base_usd", float, 25.0, w),
        stale_after_hours=_get(t, "stale_after_hours", float, 24.0, w),
        dust_usd=_get(t, "dust_usd", float, 0.0, w),
        top_assets_in_chart=_get(t, "top_assets_in_chart", int, 8, w),
        dashboard_filename=_get(t, "dashboard_filename", str, "dashboard.html", w),
    )
    _range(g.concentration_warn_share, 0.0, 1.0, "concentration_warn_share", w)
    _range(g.custody_warn_share, 0.0, 1.0, "custody_warn_share", w)
    _range(g.low_base_usd, 0.0, None, "low_base_usd", w)
    _range(g.stale_after_hours, 0.0, None, "stale_after_hours", w)
    _range(g.dust_usd, 0.0, None, "dust_usd", w)
    _range(g.top_assets_in_chart, 1, None, "top_assets_in_chart", w)
    if not _FILE_RE.match(g.dashboard_filename):
        raise _fail(w, r"dashboard_filename must match ^[A-Za-z0-9._-]+\.html$")
    return g


def _pricing(t: Mapping[str, Any]) -> PricingConfig:
    w = "[pricing]"
    _only(t, _PRICING_KEYS, w)
    quote = _get(t, "quote", str, "USDT", w)
    if quote != "USDT":
        raise _fail(w, 'quote: only "USDT" is accepted in this slice')
    return PricingConfig(
        public_base_url=_get(t, "public_base_url", str, "https://api.binance.com", w),
        quote=quote,
        usdt_usd_symbols=_str_list(t, "usdt_usd_symbols", ("USDTUSD",), w, upper=True),
        stablecoins=_str_list(
            t, "stablecoins",
            ("USDT", "USDC", "FDUSD", "DAI", "TUSD", "USDP", "USD1", "USDE", "PYUSD"), w, upper=True),
    )


_HISTORY_START_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _int_map(t: Mapping[str, Any], key: str, defaults: Mapping[str, int], hi: int | None,
             where: str) -> dict[str, int]:
    raw = _table(t.get(key, {}), f"{where}.{key}")
    _only(raw, set(defaults), f"{where}.{key}")
    out = dict(defaults)
    for k in raw:
        out[k] = _get(raw, k, int, _REQ, f"{where}.{key}")
        _range(out[k], 1, hi, k, f"{where}.{key}")
    return out


def _choice_list(t: Mapping[str, Any], key: str, default: tuple[str, ...], allowed: tuple[str, ...],
                 where: str) -> tuple[str, ...]:
    v = tuple(x.lower() for x in _str_list(t, key, default, where))
    bad = sorted(set(v) - set(allowed))
    if bad:
        raise _fail(where, f"{key}: unknown product(s) {', '.join(bad)}; allowed: {', '.join(allowed)}")
    return v


def _history(t: Mapping[str, Any]) -> BinanceHistoryConfig:
    """[binance.history] (SPEC-003 WP-D). All windows/limits are UNVERIFIED (VERIFY)."""
    w = "[binance.history]"
    _only(t, _HISTORY_KEYS, w)
    start = _get(t, "history_start", str, None, w)
    if start is not None:
        start = start.strip() or None
    if start is not None:
        try:
            if not _HISTORY_START_RE.match(start):
                raise ValueError
            datetime.strptime(start, "%Y-%m-%d")
        except ValueError:
            raise _fail(w, "history_start must be a date YYYY-MM-DD") from None
    d = BinanceHistoryConfig(
        history_start=start,
        empty_windows_to_stop=_get(t, "empty_windows_to_stop", int, 0, w),
        max_lookback_days=_get(t, "max_lookback_days", int, 3650, w),
        request_budget=_get(t, "request_budget", int, 5000, w),
        products=_choice_list(t, "products", HISTORY_PRODUCTS, HISTORY_PRODUCTS, w),
        optional_products=_choice_list(t, "optional_products", (), HISTORY_OPTIONAL_PRODUCTS, w),
        window_days=_int_map(t, "window_days", HISTORY_WINDOW_DAYS, 365, w),
        page_sizes=_int_map(t, "page_sizes", HISTORY_PAGE_SIZES, 5000, w),
        transfer_types=_str_list(t, "transfer_types", BinanceHistoryConfig().transfer_types, w,
                                 upper=True),
        discover_from_history=_get(t, "discover_from_history", bool, True, w),
        probe_delisted=_get(t, "probe_delisted", bool, True, w),
        futures_symbols_extra=_str_list(t, "futures_symbols_extra", (), w, upper=True),
        margin_symbols=_str_list(t, "margin_symbols", (), w, upper=True),
        gate_extra_forbidden=_str_list(t, "gate_extra_forbidden", (), w),
        gate_require_ip_restrict=_get(t, "gate_require_ip_restrict", bool, False, w),
    )
    _range(d.empty_windows_to_stop, 0, None, "empty_windows_to_stop", w)
    _range(d.max_lookback_days, 1, 36500, "max_lookback_days", w)
    _range(d.request_budget, 0, None, "request_budget", w)
    return d


def _binance(t: Mapping[str, Any]) -> BinanceConfig:
    w = "[binance]"
    _only(t, _BINANCE_KEYS, w)
    wd_raw = _table(t.get("window_days", {}), "[binance.window_days]")
    _only(wd_raw, set(DEFAULT_WINDOW_DAYS), "[binance.window_days]")
    window_days = dict(DEFAULT_WINDOW_DAYS)
    for k in wd_raw:
        window_days[k] = _get(wd_raw, k, int, _REQ, "[binance.window_days]")
        _range(window_days[k], 1, 365, k, "[binance.window_days]")
    b = BinanceConfig(
        enabled=_get(t, "enabled", bool, True, w),
        spot_base_url=_get(t, "spot_base_url", str, "https://api.binance.com", w),
        futures_base_url=_get(t, "futures_base_url", str, "https://fapi.binance.com", w),
        recv_window_ms=_get(t, "recv_window_ms", int, 5000, w),
        min_interval_ms=_get(t, "min_interval_ms", int, 250, w),
        max_retries=_get(t, "max_retries", int, 5, w),
        timeout_s=_get(t, "timeout_s", float, 20.0, w),
        history_lookback_days=_get(t, "history_lookback_days", int, 90, w),
        window_days=window_days,
        max_pages_per_window=_get(t, "max_pages_per_window", int, 20, w),
        spot_trade_quotes=_str_list(t, "spot_trade_quotes", ("USDT", "USDC", "FDUSD", "BTC", "BNB"),
                                    w, upper=True),
        spot_trade_symbols_extra=_str_list(t, "spot_trade_symbols_extra", (), w, upper=True),
        spot_trades_max_symbols=_get(t, "spot_trades_max_symbols", int, 100_000, w),
        spot_trades_max_pages=_get(t, "spot_trades_max_pages", int, 50, w),
        futures_enabled=_get(t, "futures_enabled", bool, True, w),
        earn_enabled=_get(t, "earn_enabled", bool, True, w),
        history=_history(_table(t.get("history", {}), "[binance.history]")),
        portfolio_margin=_get(t, "portfolio_margin", bool, False, w),
        papi_base_url=_get(t, "papi_base_url", str, "https://papi.binance.com", w),
    )
    _range(b.recv_window_ms, 1, 60000, "recv_window_ms", w)
    _range(b.history_lookback_days, 1, 365, "history_lookback_days", w)
    _range(b.min_interval_ms, 0, None, "min_interval_ms", w)
    _range(b.max_retries, 0, None, "max_retries", w)
    _range(b.timeout_s, 0.001, None, "timeout_s", w)
    _range(b.max_pages_per_window, 1, None, "max_pages_per_window", w)
    _range(b.spot_trades_max_symbols, 0, None, "spot_trades_max_symbols", w)
    _range(b.spot_trades_max_pages, 1, None, "spot_trades_max_pages", w)
    return b


def _token(raw: Any, where: str) -> TokenConfig:
    t = _table(raw, where)
    _only(t, _TOKEN_KEYS, where)
    if "address" not in t:
        raise _fail(where, "address is required")
    address = _addr(t["address"], where)
    kind_raw = _get(t, "kind", str, "token", where)
    try:
        kind = TokenKind(kind_raw)
    except ValueError:
        raise _fail(where, f"kind must be one of {[k.value for k in TokenKind]}") from None
    symbol = _get(t, "symbol", str, None, where)
    decimals = _get(t, "decimals", int, None, where)
    if decimals is not None:
        _range(decimals, 0, 77, "decimals", where)
    price_symbol = _get(t, "price_symbol", str, None, where)
    if price_symbol is not None:
        price_symbol = price_symbol.strip().upper() or None
    return TokenConfig(address=address, symbol=symbol or None, decimals=decimals,
                       price_symbol=price_symbol, kind=kind, note=_get(t, "note", str, "", where))


def _lp_manager(raw: Any, where: str) -> LpManagerConfig:
    t = _table(raw, where)
    _only(t, _LP_KEYS, where)
    protocol = _get(t, "protocol", str, _REQ, where)
    if not _KEY_RE.match(protocol):
        raise _fail(where, "protocol must match ^[a-z0-9_]+$")
    if "position_manager" not in t:
        raise _fail(where, "position_manager is required")
    pm = _addr(t["position_manager"], where, "position_manager")
    factory_raw = t.get("factory")
    if factory_raw is None or (isinstance(factory_raw, str) and factory_raw.strip().lower() == "auto"):
        factory = None
    else:
        factory = _addr(factory_raw, where, "factory")
    mp = _get(t, "max_positions", int, 50, where)
    _range(mp, 1, None, "max_positions", where)
    return LpManagerConfig(protocol=protocol, position_manager=pm, factory=factory, max_positions=mp)


def _merge_keyed(defaults: list[dict[str, Any]], user: list[Any], key: str, where: str
                 ) -> list[Any]:
    """Defaults + user entries; a user entry replaces a default with the same lower-cased `key`."""
    if not isinstance(user, list):
        raise _fail(where, "must be an array of tables")
    out: dict[str, Any] = {}
    for entry in (*defaults, *user):
        t = _table(entry, where)
        k = t.get(key)
        if not isinstance(k, str):
            raise _fail(where, f"{key} is required")
        out[k.lower()] = entry
    return list(out.values())


def _networks(t: Mapping[str, Any]) -> tuple[dict[str, NetworkConfig], set[str]]:
    """Returns (enabled networks in deterministic order, all known keys incl. disabled)."""
    _table(t, "[networks]")
    for k in t:
        if not _KEY_RE.match(str(k)):
            raise _fail("[networks]", f"network key {k!r} must match ^[a-z0-9_]+$")
    keys = list(DEFAULT_NETWORKS) + sorted(k for k in t if k not in DEFAULT_NETWORKS)
    out: dict[str, NetworkConfig] = {}
    for key in keys:
        w = f"[networks.{key}]"
        user = _table(t.get(key, {}), w)
        _only(user, _NETWORK_KEYS, w)
        base = copy.deepcopy(DEFAULT_NETWORKS.get(key, {}))
        is_new = key not in DEFAULT_NETWORKS
        if is_new:
            for req in ("chain_id", "rpc_url", "native_symbol"):
                if req not in user:
                    raise _fail(w, f"new network requires {req!r}")
            # SPEC-002 ambiguity: spec does not give a default for native_price_symbol of a new
            # network; None (UNPRICED) is the conservative choice.
            base = {"enabled": True, "native_price_symbol": None, "min_interval_ms": 200,
                    "max_retries": 6, "timeout_s": 20.0, "logs_max_block_range": 5000,
                    "discovery_blocks": 0, "check_proxies": True, "tokens": [], "lp_managers": []}
        merged = {**base, **{k: v for k, v in user.items() if k not in ("tokens", "lp_managers")}}
        enabled = _get(merged, "enabled", bool, True, w)
        tokens_raw = _merge_keyed(base.get("tokens", []), user.get("tokens", []), "address",
                                  f"{w}.tokens")
        lps_raw = _merge_keyed(base.get("lp_managers", []), user.get("lp_managers", []),
                               "position_manager", f"{w}.lp_managers")
        tokens = tuple(_token(x, f"{w}.tokens[{i}]") for i, x in enumerate(tokens_raw))
        lps = tuple(_lp_manager(x, f"{w}.lp_managers[{i}]") for i, x in enumerate(lps_raw))
        nps = merged.get("native_price_symbol")
        if nps is not None and not isinstance(nps, str):
            raise _fail(w, "native_price_symbol must be str")
        nps = (nps.strip().upper() or None) if isinstance(nps, str) else None
        net = NetworkConfig(
            key=key,
            chain_id=_get(merged, "chain_id", int, _REQ, w),
            rpc_url=_get(merged, "rpc_url", str, _REQ, w),
            native_symbol=_get(merged, "native_symbol", str, _REQ, w),
            native_price_symbol=nps,
            min_interval_ms=_get(merged, "min_interval_ms", int, 200, w),
            max_retries=_get(merged, "max_retries", int, 6, w),
            timeout_s=_get(merged, "timeout_s", float, 20.0, w),
            logs_max_block_range=_get(merged, "logs_max_block_range", int, 5000, w),
            discovery_blocks=_get(merged, "discovery_blocks", int, 0, w),
            check_proxies=_get(merged, "check_proxies", bool, True, w),
            tokens=tokens,
            lp_managers=lps,
        )
        _range(net.chain_id, 1, None, "chain_id", w)
        _range(net.min_interval_ms, 0, None, "min_interval_ms", w)
        _range(net.max_retries, 0, None, "max_retries", w)
        _range(net.timeout_s, 0.001, None, "timeout_s", w)
        _range(net.logs_max_block_range, 1, None, "logs_max_block_range", w)
        _range(net.discovery_blocks, 0, None, "discovery_blocks", w)
        if not net.rpc_url.startswith(("https://", "http://")):
            raise _fail(w, "rpc_url must be an http(s) URL")
        if enabled:
            out[key] = net
    return out, set(keys)


def _wallets(raw: Any, networks: dict[str, NetworkConfig], known: set[str]) -> tuple[WalletConfig, ...]:
    if not isinstance(raw, list):
        raise _fail("[[wallets]]", "must be an array of tables")
    wallets: list[WalletConfig] = []
    labels: set[str] = set()
    for i, entry in enumerate(raw):
        w = f"[[wallets]][{i}]"
        t = _table(entry, w)
        _only(t, _WALLET_KEYS, w)
        label = _get(t, "label", str, _REQ, w)
        if not _KEY_RE.match(label):
            raise _fail(w, "label must match ^[a-z0-9_]+$")
        if label in labels:
            raise _fail(w, f"duplicate wallet label {label!r}")
        labels.add(label)
        if "address" not in t:
            raise _fail(w, "address is required")
        address = _addr(t["address"], w)
        if "networks" in t:
            req = _str_list(t, "networks", (), w)
            unknown = [n for n in req if n not in known]
            if unknown:
                raise _fail(w, f"unknown network key(s): {', '.join(unknown)}")
            nets = []
            for n in req:
                if n not in networks:
                    log.warning("wallet %s: network %s is disabled; skipped", label, n)
                elif n not in nets:
                    nets.append(n)
            nets_t = tuple(nets)
        else:
            nets_t = tuple(networks)
        wallets.append(WalletConfig(label=label, address=address, networks=nets_t))
    return tuple(wallets)


# ---------------------------------------------------------------- [evm] (SPEC-003 WP-E)
def _evm(t: Mapping[str, Any]) -> EvmConfig:
    w = "[evm]"
    _only(t, _EVM_KEYS, w)
    chains_raw = _table(t.get("chains", {}), "[evm.chains]")
    natives = _table(t.get("native_symbols", {}), "[evm.native_symbols]")
    chains: list[EvmChain] = []
    for name, cid in chains_raw.items():
        cw = f"[evm.chains].{name}"
        if not _KEY_RE.match(str(name)):
            raise _fail("[evm.chains]", f"chain name {name!r} must match ^[a-z0-9_]+$")
        if isinstance(cid, bool) or not isinstance(cid, int) or cid < 1:
            raise _fail(cw, "chain id must be a positive integer")
        native = natives.get(name) or DEFAULT_NETWORKS.get(name, {}).get("native_symbol") \
            or _NATIVE_BY_CHAIN.get(cid)
        if not isinstance(native, str) or not native.strip():
            raise _fail(cw, f"unknown native token: add {name} to [evm.native_symbols]")
        chains.append(EvmChain(name=name, chain_id=cid, native_symbol=native.strip()))
    d = EvmConfig()
    e = EvmConfig(
        enabled=_get(t, "enabled", bool, d.enabled, w),
        base_url=_get(t, "base_url", str, d.base_url, w),
        key_env=_get(t, "key_env", str, d.key_env, w),
        chains=tuple(chains),
        rate_per_sec=_get(t, "rate_per_sec", float, d.rate_per_sec, w),
        max_retries=_get(t, "max_retries", int, d.max_retries, w),
        timeout_s=_get(t, "timeout_s", float, d.timeout_s, w),
        result_cap=_get(t, "result_cap", int, d.result_cap, w),
        max_requests=_get(t, "max_requests", int, d.max_requests, w),
        start_block=_get(t, "start_block", int, d.start_block, w),
    )
    if not _ENV_NAME_RE.match(e.key_env):
        raise _fail(w, "key_env must be an environment variable name (A-Z, 0-9, _)")
    if not e.base_url.startswith("https://"):
        raise _fail(w, "base_url must be an https URL")
    _range(e.rate_per_sec, 0.01, None, "rate_per_sec", w)
    _range(e.max_retries, 0, None, "max_retries", w)
    _range(e.timeout_s, 0.001, None, "timeout_s", w)
    _range(e.result_cap, 2, None, "result_cap", w)
    _range(e.max_requests, 0, None, "max_requests", w)
    _range(e.start_block, 0, None, "start_block", w)
    return e

# ---------------------------------------------------------------- WP-F: [solana]
def _solana(t: Mapping[str, Any]) -> SolanaConfig:
    w = "[solana]"
    _only(t, _SOL_KEYS, w)
    d = SolanaConfig()
    wallets: list[SolanaWalletConfig] = []
    raw_w = t.get("wallets", [])
    if not isinstance(raw_w, list):
        raise _fail(w, "wallets must be an array of tables")
    for i, entry in enumerate(raw_w):
        ww = f"[[solana.wallets]][{i}]"
        wt = _table(entry, ww)
        _only(wt, {"label", "address"}, ww)
        label = _get(wt, "label", str, _REQ, ww)
        if not _KEY_RE.match(label):
            raise _fail(ww, "label must match ^[a-z0-9_]+$")
        if any(x.label == label for x in wallets):
            raise _fail(ww, f"duplicate wallet label {label!r}")
        addr = _get(wt, "address", str, _REQ, ww)
        if not _SOL_ADDR_RE.match(addr):
            raise _fail(ww, "address must be a base58 Solana public address")
        wallets.append(SolanaWalletConfig(label, addr))
    toks = {tk.mint: tk for tk in SOLANA_DEFAULT_TOKENS}
    raw_t = t.get("tokens", [])
    if not isinstance(raw_t, list):
        raise _fail(w, "tokens must be an array of tables")
    for i, entry in enumerate(raw_t):
        tw = f"[[solana.tokens]][{i}]"
        tt = _table(entry, tw)
        _only(tt, {"mint", "symbol", "kind"}, tw)
        mint = _get(tt, "mint", str, _REQ, tw)
        if not _SOL_ADDR_RE.match(mint):
            raise _fail(tw, "mint must be a base58 address")
        kind = _get(tt, "kind", str, "token", tw)
        try:
            TokenKind(kind)
        except ValueError:
            raise _fail(tw, f"kind must be one of {[k.value for k in TokenKind]}") from None
        toks[mint] = SolanaTokenConfig(mint, _get(tt, "symbol", str, None, tw) or None, kind)
    c = SolanaConfig(
        enabled=_get(t, "enabled", bool, d.enabled, w),
        rpc_url=_get(t, "rpc_url", str, d.rpc_url, w),
        api_key_env=_get(t, "api_key_env", str, d.api_key_env, w),
        wallets=tuple(wallets), tokens=tuple(toks.values()),
        min_interval_ms=_get(t, "min_interval_ms", int, d.min_interval_ms, w),
        max_retries=_get(t, "max_retries", int, d.max_retries, w),
        timeout_s=_get(t, "timeout_s", float, d.timeout_s, w),
        max_requests=_get(t, "max_requests", int, d.max_requests, w),
        max_signature_pages=_get(t, "max_signature_pages", int, d.max_signature_pages, w),
        start_date=_get(t, "start_date", str, d.start_date, w))
    if not c.rpc_url.startswith(("https://", "http://")):
        raise _fail(w, "rpc_url must be an http(s) URL")
    if c.api_key_env and not _ENV_NAME_RE.match(c.api_key_env):
        # Guard against pasting the key itself: only an env var NAME is accepted.
        raise _fail(w, "api_key_env must be an environment variable NAME (A-Z, 0-9, _)")
    _range(c.min_interval_ms, 0, None, "min_interval_ms", w)
    _range(c.max_retries, 0, None, "max_retries", w)
    _range(c.timeout_s, 0.001, None, "timeout_s", w)
    _range(c.max_requests, 0, None, "max_requests", w)
    _range(c.max_signature_pages, 1, None, "max_signature_pages", w)
    if c.start_date:
        if not _DATE_RE.match(c.start_date):
            raise _fail(w, "start_date must be YYYY-MM-DD")
        try:
            date.fromisoformat(c.start_date)
        except ValueError:
            raise _fail(w, "start_date is not a valid date") from None
    return c


# ---------------------------------------------------------------- entry points
def parse_config(text: str) -> AppConfig:
    try:
        doc = tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"config.toml is not valid TOML: {e}") from None
    _only(doc, _TOP_KEYS, "config")
    if "schema_version" not in doc:
        raise _fail("config", "missing required key 'schema_version'")
    sv = doc["schema_version"]
    if isinstance(sv, bool) or sv != 1:
        raise _fail("config", "schema_version must be 1")
    general = _general(_table(doc.get("general", {}), "[general]"))
    pricing = _pricing(_table(doc.get("pricing", {}), "[pricing]"))
    binance = _binance(_table(doc.get("binance", {}), "[binance]"))
    networks, known = _networks(_table(doc.get("networks", {}), "[networks]"))
    wallets = _wallets(doc.get("wallets", []), networks, known)
    evm = _evm(_table(doc.get("evm", {}), "[evm]"))
    _trades(_table(doc.get("trades", {}), "[trades]"))      # validated here, read via load_trades_settings
    return AppConfig(schema_version=1, general=general, pricing=pricing, binance=binance,
                     networks=networks, wallets=wallets, evm=evm,
                     solana=_solana(_table(doc.get("solana", {}), "[solana]")))


def load_config(paths: Paths) -> AppConfig:
    try:
        text = paths.config_file.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise ConfigError(
            f"config file not found: {paths.config_file} (copy config.example.toml there)") from None
    except OSError as e:
        raise ConfigError(f"cannot read config file: {e.strerror or e}") from None
    return parse_config(text)


# ---------------------------------------------------------------- SPEC-003 WP-G: [trades] section
# Settings for the Trades and Transactions dashboard section. Kept out of AppConfig (SPEC-002
# contract row types do not change); read with `load_trades_settings` / `parse_trades_settings`.
_TRADES_KEYS = {"activity_embed_rows", "page_size", "match_time_tolerance_minutes",
                "match_amount_tolerance"}


@dataclass(frozen=True)
class TradesSettings:
    activity_embed_rows: int = 5000          # newest detail rows embedded per table
    page_size: int = 50                      # rows per page in the browser
    match_time_tolerance_minutes: int = 120  # internal-match fallback window
    match_amount_tolerance: float = 0.001    # internal-match fallback, relative


def _trades(t: Mapping[str, Any]) -> TradesSettings:
    w = "[trades]"
    _only(t, _TRADES_KEYS, w)
    d = TradesSettings()
    s = TradesSettings(
        activity_embed_rows=_get(t, "activity_embed_rows", int, d.activity_embed_rows, w),
        page_size=_get(t, "page_size", int, d.page_size, w),
        match_time_tolerance_minutes=_get(t, "match_time_tolerance_minutes", int,
                                          d.match_time_tolerance_minutes, w),
        match_amount_tolerance=_get(t, "match_amount_tolerance", float, d.match_amount_tolerance, w))
    _range(s.activity_embed_rows, 0, None, "activity_embed_rows", w)
    _range(s.page_size, 1, 1000, "page_size", w)
    _range(s.match_time_tolerance_minutes, 0, None, "match_time_tolerance_minutes", w)
    _range(s.match_amount_tolerance, 0.0, 1.0, "match_amount_tolerance", w)
    return s


def parse_trades_settings(text: str) -> TradesSettings:
    try:
        doc = tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"config.toml is not valid TOML: {e}") from None
    return _trades(_table(doc.get("trades", {}), "[trades]"))


def load_trades_settings(paths: Paths) -> TradesSettings:
    try:
        return parse_trades_settings(paths.config_file.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return TradesSettings()
    except OSError as e:
        raise ConfigError(f"cannot read config file: {e.strerror or e}") from None
