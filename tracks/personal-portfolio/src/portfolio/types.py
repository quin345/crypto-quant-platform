"""Shared contract types (SPEC-002 section 5.1). Normative text lives in SPEC-002.
Do not edit without a spec change. Every WP may create this file verbatim."""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any, Protocol

CONTRACT_VERSION = "2.0.0"


# ----------------------------------------------------------------- errors
class PortfolioError(Exception):
    """Base class for all package errors."""

class ConfigError(PortfolioError):
    """Invalid or missing config.toml content."""

class UnsafeDataRootError(PortfolioError):
    """Data root missing, not a directory, or inside a git working tree."""

class NoDataError(PortfolioError):
    """dashboard requested before any successful build."""

class CollectAbort(PortfolioError):
    """HTTP 418 / IP ban: stop the whole collect run."""


# ----------------------------------------------------------------- enums
class Venue(StrEnum):
    BINANCE = "binance"
    WEB3 = "web3"

class Perimeter(StrEnum):
    BINANCE = "binance"
    WEB3 = "web3"
    PORTFOLIO = "portfolio"

class Source(StrEnum):
    BINANCE_SIGNED = "binance_signed"
    BINANCE_PUBLIC = "binance_public"
    RPC = "rpc"
    ETHERSCAN = "etherscan"     # SPEC-003 WP-E (additive)
    CSV_IMPORT = "csv_import"   # SPEC-003 manual import of explorer CSV exports (additive)
    SAMPLE = "sample"

class RawStatus(StrEnum):
    OK = "ok"                    # HTTP 200 and (RPC) no JSON-RPC error
    ERROR = "error"              # any failure after retries
    UNSUPPORTED = "unsupported"  # endpoint refused by design (HTTP 403 on eth_getLogs, method not found)
    SKIPPED = "skipped"          # planned but not attempted (disabled, no creds, aborted)

class CoverageKind(StrEnum):
    BALANCE = "balance"
    HISTORY = "history"
    PRICE = "price"
    RATE = "rate"
    LP = "lp"
    DISCOVERY = "discovery"
    CONTRACT_CHECK = "contract_check"
    META = "meta"

class CoverageStatus(StrEnum):
    OK = "ok"
    EMPTY = "empty"
    TRUNCATED = "truncated"
    ERROR = "error"
    UNSUPPORTED = "unsupported"
    SKIPPED = "skipped"

class GapReason(StrEnum):
    NOT_FETCHED = "NOT_FETCHED"
    ERROR = "ERROR"
    TRUNCATED = "TRUNCATED"
    UNSUPPORTED = "UNSUPPORTED"
    SKIPPED = "SKIPPED"

class EventType(StrEnum):
    DEPOSIT = "deposit"
    WITHDRAWAL = "withdrawal"
    TRADE = "trade"
    FEE = "fee"
    FUNDING = "funding"
    REALIZED_PNL = "realized_pnl"
    INTEREST = "interest"
    REWARD = "reward"
    TRANSFER = "transfer"
    SWAP = "swap"                    # SPEC-003 (additive): inferred wallet swap, subtype dex_swap
    UNKNOWN = "unknown"

class LegRole(StrEnum):
    PRINCIPAL = "principal"
    COUNTER = "counter"
    FEE = "fee"
    REWARD = "reward"
    FUNDING = "funding"
    PNL = "pnl"

class AssetKind(StrEnum):
    TOKEN = "token"                    # exchange asset or ERC-20 wallet balance
    NATIVE = "native"                  # chain gas token balance
    LP_UNDERLYING = "lp_underlying"    # principal side of a V3 position
    LP_FEES = "lp_fees"                # uncollected fees side of a V3 position
    UNREALIZED_PNL = "unrealized_pnl"  # USD-M futures unrealized PnL, in margin asset

class TokenKind(StrEnum):
    TOKEN = "token"
    TOKENIZED_STOCK = "tokenized_stock"
    UNKNOWN = "unknown"
    SPAM = "spam"

class AssetClass(StrEnum):
    STABLECOIN = "stablecoin"
    VOLATILE = "volatile"
    UNPRICED = "unpriced"

class PriceSource(StrEnum):
    BINANCE_TICKER = "binance_ticker"
    BINANCE_KLINE_1D = "binance_kline_1d"
    USDT_PAR_ASSUMED = "usdt_par_assumed"
    POOL_IMPLIED = "pool_implied"      # info only; never used for value_usd
    NONE = "none"
    SAMPLE = "sample"

class IncomeCategory(StrEnum):
    FUNDING_FEE = "funding_fee"
    FUTURES_COMMISSION = "futures_commission"
    REALIZED_PNL = "realized_pnl"
    SPOT_COMMISSION = "spot_commission"
    WITHDRAWAL_FEE = "withdrawal_fee"
    EARN_REWARD = "earn_reward"
    GAS_FEE = "gas_fee"              # SPEC-003 (additive): on-chain gas and network fees
    OTHER_INCOME = "other_income"

class Severity(StrEnum):
    INFO = "info"
    WARN = "warn"
    CRITICAL = "critical"

class Label(StrEnum):
    UNPRICED = "UNPRICED"
    UNDECODED = "UNDECODED"
    UNKNOWN_TOKEN = "UNKNOWN_TOKEN"
    SPAM = "SPAM"
    TOKENIZED_STOCK = "TOKENIZED_STOCK"
    DISCOVERED = "DISCOVERED"
    ONCHAIN_METADATA = "ONCHAIN_METADATA"
    USDT_USD_ASSUMED = "USDT_USD_ASSUMED"
    VALUED_AT_ASOF_PRICE = "VALUED_AT_ASOF_PRICE"
    ESTIMATE = "ESTIMATE"
    BENCHMARK_PROXY = "BENCHMARK_PROXY"
    LP_SIDE = "LP_SIDE"
    OUT_OF_RANGE = "OUT_OF_RANGE"
    FEES_LOWER_BOUND = "FEES_LOWER_BOUND"
    LP_CLOSED = "LP_CLOSED"
    NOT_FINAL = "NOT_FINAL"
    PARTIAL_HISTORY = "PARTIAL_HISTORY"
    MANUAL_IMPORT = "MANUAL_IMPORT"      # SPEC-003 (additive): row came from a CSV the owner imported
    PARTIAL_SNAPSHOT = "PARTIAL_SNAPSHOT"
    EIP1967_PROXY = "EIP1967_PROXY"
    PROXY_NOT_ASSESSED = "PROXY_NOT_ASSESSED"
    LD_SHADOW_KEPT = "LD_SHADOW_KEPT"
    LOW_BASE = "LOW_BASE"
    FLOW_COVERAGE_GAP = "FLOW_COVERAGE_GAP"
    FLOW_UNPRICED = "FLOW_UNPRICED"
    UNPRICED_CHANGED = "UNPRICED_CHANGED"
    STALE = "STALE"
    SAMPLE_DATA = "SAMPLE_DATA"


# ----------------------------------------------------------------- paths, secrets
@dataclass(frozen=True)
class Paths:
    root: Path
    config_file: Path        # root / "config.toml"
    env_file: Path           # root / ".env"
    raw: Path                # root / "raw"
    normalized: Path         # root / "normalized"
    snapshots: Path          # root / "snapshots"
    reports: Path            # root / "reports"
    logs: Path               # root / "logs"

@dataclass(frozen=True)
class BinanceCredentials:
    api_key: str = field(repr=False)
    api_secret: str = field(repr=False)


# ----------------------------------------------------------------- config
@dataclass(frozen=True)
class TokenConfig:
    address: str                    # lowercase 0x + 40 hex
    symbol: str | None              # None -> read on-chain, label ONCHAIN_METADATA
    decimals: int | None            # None -> read on-chain
    price_symbol: str | None        # Binance base asset used for pricing; None -> UNPRICED
    kind: TokenKind = TokenKind.TOKEN
    note: str = ""

@dataclass(frozen=True)
class LpManagerConfig:
    protocol: str                   # free text id, e.g. "pancakeswap_v3", "uniswap_v3"
    position_manager: str           # lowercase address
    factory: str | None             # lowercase address; None -> PM.factory()
    max_positions: int = 50

@dataclass(frozen=True)
class NetworkConfig:
    key: str                        # [a-z0-9_]+, e.g. "bsc"
    chain_id: int
    rpc_url: str
    native_symbol: str
    native_price_symbol: str | None
    min_interval_ms: int
    max_retries: int
    timeout_s: float
    logs_max_block_range: int
    discovery_blocks: int           # 0 = discovery off
    check_proxies: bool
    tokens: tuple[TokenConfig, ...]
    lp_managers: tuple[LpManagerConfig, ...]

@dataclass(frozen=True)
class WalletConfig:
    label: str                      # [a-z0-9_]+, used in account ids
    address: str                    # lowercase
    networks: tuple[str, ...]       # NetworkConfig.key values

# --- SPEC-003 WP-D additions (purely additive config; every window/limit is VERIFY) ---
HISTORY_PRODUCTS = ("futures_trades", "convert", "dust", "transfer", "dividend", "earn_history",
                    "dci", "fiat")
HISTORY_OPTIONAL_PRODUCTS = ("margin_trades", "margin_borrow_repay", "pay", "eth_staking")
HISTORY_WINDOW_DAYS = {                     # VERIFY every value against Binance docs
    "futures_user_trades": 7, "convert": 30, "dribblet": 90, "transfer": 30, "dividend": 90,
    "earn_subscriptions": 30, "earn_redemptions": 30, "fiat_orders": 90, "fiat_payments": 90,   # earn 30: 90 refused (-6021), live 2026-12-14
    "margin_trades": 30, "margin_borrow_repay": 30, "pay": 90, "eth_staking": 90,
}
HISTORY_PAGE_SIZES = {                      # VERIFY: per-request row limits
    "futures_user_trades": 1000, "convert": 1000, "transfer": 100, "dividend": 500,
    "earn_history": 100, "fiat": 500, "dci": 100, "margin_trades": 500,
    "margin_borrow_repay": 100, "pay": 100, "eth_staking": 100,
}
HISTORY_TRANSFER_TYPES = (                  # VERIFY: /sapi/v1/asset/transfer `type` values
    "MAIN_UMFUTURE", "UMFUTURE_MAIN", "MAIN_FUNDING", "FUNDING_MAIN", "FUNDING_UMFUTURE",
    "UMFUTURE_FUNDING", "MAIN_MARGIN", "MARGIN_MAIN",
)


@dataclass(frozen=True)
class BinanceHistoryConfig:
    history_start: str | None = None        # "YYYY-MM-DD" (UTC); replaces history_lookback_days as horizon
    empty_windows_to_stop: int = 0          # 0 = off; N > 0 with history_start unset = walk back, stop after N empty
    max_lookback_days: int = 3650           # hard cap of the walk-back
    request_budget: int = 5000              # signed requests per run; the rest is SKIPPED
    products: tuple[str, ...] = HISTORY_PRODUCTS
    optional_products: tuple[str, ...] = ()
    window_days: dict[str, int] = field(default_factory=lambda: dict(HISTORY_WINDOW_DAYS))
    page_sizes: dict[str, int] = field(default_factory=lambda: dict(HISTORY_PAGE_SIZES))
    transfer_types: tuple[str, ...] = HISTORY_TRANSFER_TYPES
    discover_from_history: bool = True      # spot symbols from assets seen in history
    probe_delisted: bool = True             # probe candidate pairs absent from exchangeInfo
    futures_symbols_extra: tuple[str, ...] = ()
    margin_symbols: tuple[str, ...] = ()
    gate_extra_forbidden: tuple[str, ...] = ()   # extra apiRestrictions fields that must be false
    gate_require_ip_restrict: bool = False       # stricter: refuse a key without IP restriction


@dataclass(frozen=True)
class BinanceConfig:
    enabled: bool
    spot_base_url: str
    futures_base_url: str
    recv_window_ms: int
    min_interval_ms: int
    max_retries: int
    timeout_s: float
    history_lookback_days: int
    window_days: dict[str, int]     # keys: deposits, withdrawals, futures_income, earn_flexible_rewards, earn_locked_rewards
    max_pages_per_window: int
    spot_trade_quotes: tuple[str, ...]
    spot_trade_symbols_extra: tuple[str, ...]
    spot_trades_max_symbols: int
    spot_trades_max_pages: int
    futures_enabled: bool
    earn_enabled: bool
    history: BinanceHistoryConfig = field(default_factory=BinanceHistoryConfig)   # SPEC-003 WP-D
    # Portfolio Margin accounts (wallets shown as '... (PM)') reach USD-M futures through the papi host, not fapi.
    # Verified live 2026-12-14: a read-only key sees /papi/v1/um/userTrades with no futures permission.
    portfolio_margin: bool = False
    papi_base_url: str = "https://papi.binance.com"

@dataclass(frozen=True)
class PricingConfig:
    public_base_url: str
    quote: str                      # must be "USDT" in this slice
    usdt_usd_symbols: tuple[str, ...]
    stablecoins: tuple[str, ...]

@dataclass(frozen=True)
class GeneralConfig:
    mask_addresses: bool
    concentration_warn_share: float
    custody_warn_share: float
    low_base_usd: float
    stale_after_hours: float
    dust_usd: float
    top_assets_in_chart: int
    dashboard_filename: str

# --- SPEC-003 WP-E (additive): EVM history through the Etherscan V2 multichain API
@dataclass(frozen=True)
class EvmChain:
    name: str                       # [a-z0-9_]+, becomes LedgerLeg.network
    chain_id: int
    native_symbol: str              # gas / native value asset of the chain

@dataclass(frozen=True)
class EvmConfig:
    enabled: bool = False
    base_url: str = "https://api.etherscan.io/v2/api"
    key_env: str = "ETHERSCAN_API_KEY"
    chains: tuple[EvmChain, ...] = ()
    rate_per_sec: float = 5.0       # UNVERIFIED free-tier rate
    max_retries: int = 5
    timeout_s: float = 20.0
    result_cap: int = 10000         # UNVERIFIED per-query result cap
    max_requests: int = 5000        # per run; the rest is SKIPPED
    start_block: int = 0

# --- SPEC-003 WP-F (Solana): additive config, no row type changes ---
@dataclass(frozen=True)
class SolanaWalletConfig:
    label: str                      # [a-z0-9_]+
    address: str                    # base58 public address (case-sensitive)

@dataclass(frozen=True)
class SolanaTokenConfig:
    mint: str                       # base58 mint address
    symbol: str | None
    kind: str = "token"             # TokenKind value

@dataclass(frozen=True)
class SolanaConfig:
    enabled: bool = False
    rpc_url: str = "https://api.mainnet-beta.solana.com"
    api_key_env: str = ""           # NAME of the env var holding a provider key; "" = none
    wallets: tuple[SolanaWalletConfig, ...] = ()
    tokens: tuple[SolanaTokenConfig, ...] = ()
    min_interval_ms: int = 1000
    max_retries: int = 4
    timeout_s: float = 30.0
    max_requests: int = 500         # per run, signatures + transactions
    max_signature_pages: int = 20   # per wallet; page = up to 1000 signatures
    start_date: str = ""            # "YYYY-MM-DD" (UTC) or "" = full history
# --- end WP-F ---

@dataclass(frozen=True)
class AppConfig:
    schema_version: int
    general: GeneralConfig
    pricing: PricingConfig
    binance: BinanceConfig
    networks: dict[str, NetworkConfig]
    wallets: tuple[WalletConfig, ...]
    evm: EvmConfig = field(default_factory=EvmConfig)     # SPEC-003 WP-E (additive)
    solana: SolanaConfig = field(default_factory=SolanaConfig)   # WP-F, additive


# ----------------------------------------------------------------- raw layer
@dataclass(frozen=True)
class RawRecord:
    run_id: str
    seq: int                        # unique per (run_id, source); assigned by collector, ascending
    source: str                     # Source value
    endpoint: str                   # e.g. "GET /api/v3/account", "rpc:lp_position"
    scope: str                      # see SPEC-002 section 5.6
    kind: str                       # CoverageKind value
    params: dict[str, Any]          # sanitized request params (JSON-serializable)
    window_start_ms: int | None
    window_end_ms: int | None       # inclusive
    fetched_ms: int
    status: str                     # RawStatus value
    http_status: int | None
    body_text: str | None           # exact response text (or composite JSON, section 5.6)
    error: str | None               # short, secret-free
    truncated: bool = False         # page bound hit for this window/scope
    raw_ref: str = ""               # set by RawSink.write: path relative to data root
    body_sha256: str = ""           # set by RawSink.write: sha256 hex of body_text utf-8 ("" if None)

class RawSink(Protocol):
    def write(self, rec: RawRecord) -> RawRecord: ...


# ----------------------------------------------------------------- normalized rows
# Parquet dtype rule (section 5.4): str->String, int->Int64 (ts_* ->Datetime(ms,UTC)),
# float->Float64, bool->Boolean, tuple[str,...]->List(String), "| None" -> nullable.

@dataclass(frozen=True)
class BalanceRow:
    run_id: str
    ts_fetched: int
    venue: str                      # Venue
    account: str                    # section 5.5
    network: str | None
    wallet_label: str | None
    address: str | None             # full lowercase address; never rendered unmasked
    asset: str                      # display symbol
    asset_id: str                   # section 5.5
    asset_kind: str                 # AssetKind
    price_symbol: str | None
    quantity: float                 # human units, signed
    quantity_dec: str               # exact decimal string, human units
    position_ref: str | None        # "<protocol>:<token_id>" for LP rows
    labels: tuple[str, ...]
    source_endpoint: str
    raw_ref: str

@dataclass(frozen=True)
class LedgerLeg:
    ledger_id: str
    event_group_id: str
    ts_event: int
    ts_source_field: str
    ts_ingested: int
    venue: str
    network: str | None
    account: str
    asset: str
    quantity: float
    quantity_dec: str
    event_type: str                 # EventType
    event_subtype: str
    leg_role: str                   # LegRole
    status: str                     # source status, verbatim as string
    tx_hash: str | None
    order_id: str | None
    trade_id: str | None
    symbol: str | None
    counterparty: str | None
    price_hint: float | None
    source: str
    source_endpoint: str
    raw_ref: str
    raw_sha256: str
    normalizer_version: str
    labels: tuple[str, ...]

@dataclass(frozen=True)
class LpPositionRow:
    run_id: str
    ts_fetched: int
    block_number: int
    network: str
    wallet_label: str
    address: str
    protocol: str
    position_manager: str
    token_id: str                   # uint256 as decimal string
    pool: str | None
    token0: str
    token1: str
    symbol0: str
    symbol1: str
    decimals0: int
    decimals1: int
    fee: int                        # pool fee in hundredths of a bip (500 = 0.05%)
    tick_lower: int
    tick_upper: int
    tick_current: int | None
    liquidity: str                  # uint128 decimal string
    sqrt_price_x96: str | None      # uint160 decimal string
    amount0: float | None           # human units, principal
    amount1: float | None
    fees0: float | None             # human units, uncollected
    fees1: float | None
    fees_method: str                # "collect_static" | "tokens_owed" | "none"
    in_range: bool | None
    price_lower: float | None       # token1 per token0, human
    price_upper: float | None
    price_current: float | None     # pool-implied; info only
    labels: tuple[str, ...]
    raw_ref: str

@dataclass(frozen=True)
class PerpPositionRow:
    run_id: str
    ts_fetched: int
    symbol: str
    position_side: str
    position_amt: float
    entry_price: float | None
    mark_price: float | None
    unrealized_pnl: float | None
    notional: float | None
    leverage: float | None
    liquidation_price: float | None
    margin_asset: str | None
    raw_ref: str

@dataclass(frozen=True)
class DciPositionRow:
    """One Binance Dual Investment position as read in one run. Amounts are exact decimal strings."""
    run_id: str
    ts_fetched: int
    position_id: str
    status: str                     # purchaseStatus: PURCHASE_SUCCESS, SETTLED, ...
    option_type: str | None         # CALL | PUT
    invest_coin: str
    target_coin: str | None         # exercisedCoin
    strike_price: str | None
    amount: str                     # subscriptionAmount, in invest_coin
    apr: str | None                 # decimal fraction: 2.2074 = 220.74 % a year
    duration_days: int | None
    ts_subscription: int | None
    ts_purchase_end: int | None
    ts_settle: int | None
    is_exercised: bool | None       # settled positions only
    settle_price: str | None
    settle_asset: str | None
    settle_amount: str | None
    raw_ref: str

@dataclass(frozen=True)
class PriceQuote:
    run_id: str
    symbol: str                     # Binance market symbol, e.g. "ETHUSDT"
    ts_price: int                   # ticker: fetched_ms; kline: candle open time (UTC day start)
    price: float                    # quote units per base unit
    price_source: str               # PriceSource
    raw_ref: str

@dataclass(frozen=True)
class EarnRate:
    run_id: str
    ts_fetched: int
    asset: str
    product_id: str
    apr: float                      # fraction per year (0.05 = 5%)
    can_purchase: bool
    tiers_json: str | None
    raw_ref: str

@dataclass(frozen=True)
class CoverageRow:
    run_id: str
    source: str
    endpoint: str
    scope: str
    kind: str                       # CoverageKind
    ts_window_start: int | None
    ts_window_end: int | None
    status: str                     # CoverageStatus
    rows: int
    http_status: int | None
    error: str | None
    ts_fetched: int
    raw_ref: str

@dataclass(frozen=True)
class ContractCheck:
    run_id: str
    network: str
    token: str
    symbol: str | None
    result: str                     # "eip1967_proxy" | "not_detected" | "error"
    implementation: str | None
    raw_ref: str

@dataclass(frozen=True)
class NormalizeIssue:
    run_id: str
    raw_ref: str
    endpoint: str
    severity: str                   # Severity
    message: str

@dataclass(frozen=True)
class NormalizedBatch:
    ledger: tuple[LedgerLeg, ...] = ()
    balances: tuple[BalanceRow, ...] = ()
    lp_positions: tuple[LpPositionRow, ...] = ()
    perp_positions: tuple[PerpPositionRow, ...] = ()
    prices: tuple[PriceQuote, ...] = ()
    earn_rates: tuple[EarnRate, ...] = ()
    coverage: tuple[CoverageRow, ...] = ()
    contract_checks: tuple[ContractCheck, ...] = ()
    issues: tuple[NormalizeIssue, ...] = ()
    dci_positions: tuple[DciPositionRow, ...] = ()

@dataclass(frozen=True)
class HoldingSnapshotRow:
    run_id: str
    ts_snapshot: int
    snapshot_complete: bool
    venue: str
    account: str
    network: str | None
    wallet_label: str | None
    address: str | None
    asset: str
    asset_id: str
    asset_kind: str
    asset_class: str                # AssetClass
    price_symbol: str | None
    quantity: float
    quantity_dec: str
    price_usd: float | None
    value_usd: float | None         # None iff UNPRICED
    price_source: str               # PriceSource
    position_ref: str | None
    labels: tuple[str, ...]


# ----------------------------------------------------------------- run summaries
@dataclass(frozen=True)
class CollectSummary:
    run_id: str
    started_ms: int
    finished_ms: int
    records_written: int
    by_status: dict[str, int]       # RawStatus value -> count
    http_stats: dict[str, int]      # requests, retries, http_429, http_5xx, transport_errors
    aborted_sources: tuple[str, ...]
    errors: tuple[str, ...]         # short secret-free messages

@dataclass(frozen=True)
class BuildSummary:
    latest_run_id: str | None
    snapshots_written: tuple[str, ...]
    latest_snapshot_complete: bool | None
    ledger_rows: int
    balance_rows: int
    normalize_issues: int
    coverage_errors: int            # coverage rows with status error in the latest run


# ----------------------------------------------------------------- dashboard model
@dataclass(frozen=True)
class FreshnessItem:
    source: str                     # display name, e.g. "Binance balances", "bsc RPC"
    last_success_ms: int | None
    age_hours: float | None
    stale: bool
    status: str                     # "ok" | "error" | "not_run" | "disabled"

@dataclass(frozen=True)
class HeaderView:
    title: str
    generated_ms: int
    as_of_ms: int | None
    run_id: str | None
    nav_usd: float | None           # priced only; None if no snapshot
    nav_complete: bool
    priced_count: int
    unpriced_count: int
    warning_counts: dict[str, int]  # Severity value -> count
    freshness: tuple[FreshnessItem, ...]
    is_sample: bool
    masked: bool
    contract_version: str

@dataclass(frozen=True)
class AllocationSlice:
    key: str
    label: str
    value_usd: float                # may be negative (unrealized PnL)
    share: float                    # value_usd / nav_usd; 0.0 if nav_usd <= 0

@dataclass(frozen=True)
class AllocationView:
    by_location: tuple[AllocationSlice, ...]
    by_asset: tuple[AllocationSlice, ...]   # top N then key "other"
    by_class: tuple[AllocationSlice, ...]   # stablecoin, volatile
    unpriced_count: int
    custody_share: float | None             # Binance share of priced NAV

@dataclass(frozen=True)
class HoldingView:
    location: str
    venue: str
    network: str | None
    account: str
    wallet_display: str | None              # "main (0x66cf…2e76)" or label only
    asset: str
    asset_kind: str
    asset_class: str
    quantity: float
    price_usd: float | None
    value_usd: float | None
    share: float | None
    price_source: str
    labels: tuple[str, ...]

@dataclass(frozen=True)
class HoldingsView:
    priced: tuple[HoldingView, ...]         # sorted by value_usd desc
    unpriced: tuple[HoldingView, ...]       # sorted by location, asset
    dust_hidden_count: int
    dust_hidden_value_usd: float

@dataclass(frozen=True)
class PerpView:
    symbol: str
    side: str                               # "LONG" | "SHORT"
    position_amt: float
    entry_price: float | None
    mark_price: float | None
    notional_usd: float | None
    unrealized_pnl_usd: float | None
    leverage: float | None
    liquidation_price: float | None

@dataclass(frozen=True)
class LpView:
    network: str
    protocol: str
    wallet_display: str
    token_id: str
    pair: str                               # "WBNB/USDT"
    fee_tier_pct: float                     # 0.05 for fee=500
    tick_lower: int
    tick_upper: int
    tick_current: int | None
    price_lower: float | None
    price_upper: float | None
    price_current_info: float | None        # pool-implied, info only
    price_unit: str                         # "USDT per WBNB"
    in_range: bool | None
    symbol0: str
    symbol1: str
    amount0: float | None
    amount1: float | None
    value_usd: float | None                 # None unless both sides priced
    fees0: float | None
    fees1: float | None
    fees_value_usd: float | None
    fees_method: str
    labels: tuple[str, ...]

@dataclass(frozen=True)
class IncomeRow:
    month: str                              # "YYYY-MM" UTC
    category: str                           # IncomeCategory
    asset: str
    quantity: float
    value_usd: float | None
    labels: tuple[str, ...]

@dataclass(frozen=True)
class IncomeBar:
    month: str
    category: str
    value_usd: float

@dataclass(frozen=True)
class IncomeView:
    rows: tuple[IncomeRow, ...]             # sorted month desc, category, asset
    monthly: tuple[IncomeBar, ...]          # priced sums; sorted month asc, category
    totals_usd: dict[str, float]            # category -> priced sum over window
    months: tuple[str, ...]                 # ascending
    lookback_days: int
    notes: tuple[str, ...]

@dataclass(frozen=True)
class FlowView:
    ts_ms: int
    kind: str                               # "deposit" | "withdrawal"
    asset: str
    quantity: float                         # signed: + deposit, - withdrawal
    value_usd: float | None                 # at flow-day close
    fee_quantity: float | None
    network: str | None
    status: str
    tx_display: str | None                  # masked tx hash if masking on
    labels: tuple[str, ...]

@dataclass(frozen=True)
class FlowMonth:
    month: str
    deposits_usd: float
    withdrawals_usd: float                  # negative or zero
    net_usd: float
    unpriced_count: int

@dataclass(frozen=True)
class FlowsView:
    rows: tuple[FlowView, ...]              # ts desc
    monthly: tuple[FlowMonth, ...]          # month asc
    notes: tuple[str, ...]

@dataclass(frozen=True)
class IdleRow:
    location: str
    asset: str
    quantity: float
    value_usd: float
    apr: float | None
    est_annual_usd: float | None
    est_monthly_usd: float | None
    rate_source: str                        # "binance_simple_earn_flexible" | "none"
    labels: tuple[str, ...]

@dataclass(frozen=True)
class IdleView:
    rows: tuple[IdleRow, ...]
    total_idle_usd: float
    total_est_annual_usd: float | None   # None when no row has a reference rate
    notes: tuple[str, ...]

@dataclass(frozen=True)
class NavPoint:
    ts_ms: int
    perimeter: str                          # Perimeter
    nav_usd: float
    complete: bool
    unpriced_count: int

@dataclass(frozen=True)
class SubPeriodReturn:
    perimeter: str
    start_ms: int
    end_ms: int
    nav_start: float
    nav_end: float
    flow_usd: float | None
    ret: float | None
    included: bool
    labels: tuple[str, ...]

@dataclass(frozen=True)
class TwrResult:
    perimeter: str
    twr: float | None
    twr_annualized: float | None
    start_ms: int | None
    end_ms: int | None
    periods_total: int
    periods_used: int
    reason: str | None                      # section 5.9 reason codes
    labels: tuple[str, ...]

@dataclass(frozen=True)
class PerformanceView:
    nav_points: tuple[NavPoint, ...]        # ts asc
    twr: tuple[TwrResult, ...]              # one per Perimeter, order binance, web3, portfolio
    sub_periods: tuple[SubPeriodReturn, ...]
    snapshot_count: int
    insufficient_history: bool              # True iff < 2 complete snapshots
    flow_convention: str

@dataclass(frozen=True)
class WarningItem:
    severity: str                           # Severity
    category: str                           # section 5.10
    title: str
    detail: str
    subject: str | None

@dataclass(frozen=True)
class GapView:
    start_ms: int
    end_ms: int
    reason: str                             # GapReason

@dataclass(frozen=True)
class CoverageView:
    source: str
    endpoint: str
    scope: str
    kind: str
    status: str                             # worst CoverageStatus in latest run
    horizon_start_ms: int | None
    horizon_end_ms: int | None
    gaps: tuple[GapView, ...]
    last_success_ms: int | None
    windows_ok: int
    windows_empty: int
    windows_error: int
    windows_truncated: int
    rows: int

@dataclass(frozen=True)
class ErrorView:
    ts_ms: int
    source: str
    endpoint: str
    scope: str
    message: str

@dataclass(frozen=True)
class DataQualityView:
    coverage: tuple[CoverageView, ...]
    errors: tuple[ErrorView, ...]
    counts: dict[str, int]                  # keys in section 5.11
    assumptions: tuple[str, ...]
    normalizer_version: str | None

@dataclass(frozen=True)
class DashboardModel:
    header: HeaderView
    allocation: AllocationView
    holdings: HoldingsView
    perps: tuple[PerpView, ...]
    lps: tuple[LpView, ...]
    income: IncomeView
    flows: FlowsView
    idle: IdleView
    performance: PerformanceView
    warnings: tuple[WarningItem, ...]       # sorted critical, warn, info
    quality: DataQualityView
