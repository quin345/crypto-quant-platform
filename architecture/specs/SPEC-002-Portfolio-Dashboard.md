# SPEC-002: Personal Portfolio Dashboard (first build slice of SPEC-001)

| Field | Value |
|---|---|
| Status | Approved (2026-12-06, Portfolio Owner) |
| Date | 2026-12-06 |
| Decider | Portfolio Owner (the user) |
| Consulted | Systems Architect (this spec), Lead (pre-made decisions in §1.4) |
| Supersedes | — |
| Related | SPEC-001 (parent: ledger, labels, perimeters, TWR, security), ADR-001 §2.5 (non-goal: on-chain strategies; this is measurement only), ADR-002 principles (raw-first, provenance) |

> Every Binance path, parameter, field name, window size, weight, status code and every function selector or contract address below is from memory unless stated otherwise and is marked **VERIFY**. Window sizes and limits are config constants, never hard-coded assumptions. SPEC-001 P0 ("verify the source matrix") is an exit criterion of this slice (AC14), not skipped.

**How to read:** §1-4 are the design (objective, acceptance, failure modes, monitoring). §5 is THE CONTRACT: anything in §5 is normative and binds all three work packages. §6 assigns work packages. §7 test plan, §8 security, §9 running it, §10 open questions, §11 tradeoffs.

---

## 1. Objective, Owner, Scope

### 1.1 Objective

Give the Portfolio Owner a correct, honest, offline, single-file HTML view of **current** holdings across Binance wallets and public EVM addresses (incl. concentrated-liquidity LP positions), plus recent exchange income/costs and flows, and start accumulating **snapshots** so NAV history and TWR become available over time. Unknowns are labeled (`UNPRICED`, `UNDECODED`, …), never guessed.

### 1.2 Roles

| Role | Held by | Responsibility |
|---|---|---|
| Decider / Data Steward | User | Owns keys, addresses, config; runs it locally; answers §10 |
| Lead | Lead agent | Integrates WP-A/B/C, runs §7.4 integration check, owns post-merge integration test |
| WP-A / WP-B / WP-C implementers | Implementer agents | Build exactly the files they own (§5.2); never see keys or real addresses |
| Reviewer | Systems Architect role | Reviews contract changes (any edit to §5) |

### 1.3 Position in SPEC-001 phases

This slice is a **current-state cross-section** (balances + short history), not a ledger reconstruction. It takes the cheapest useful part of several SPEC-001 phases and defers the rest.

| SPEC-001 phase | Taken here | Deferred |
|---|---|---|
| P0 verify & set up | `.gitignore`, data root, read-only key, signed balance call; VERIFY list (§5.12) | Secret scanner, import-linter rule (recommended, not built) |
| P1 minimal slice | Deposits, withdrawals, spot+funding balances | Universal transfers, dust, checkpoint reconciliation, daily positions |
| P2 Binance depth | Simple Earn positions+rewards, bounded recent spot trades | Full 5-year backfill, Convert, Pay, fiat, manual exports, XIRR, 4 numeraires |
| P3 analytics | Idle-capital point estimate, concentration | Benchmarks, opportunity cost, fee drag, risk metrics |
| P4 futures | USDⓈ-M balances, positions, income | userTrades, async exports, reconciliation Q13 |
| P5/P6 Web3 | Current native/ERC-20/V3-LP state via public RPC, optional recent log discovery | Etherscan history, on-chain flows, decoders, IL decomposition, Uniswap v4 |

### 1.4 Lead decisions (fixed; refined here, not re-decided)

Package `portfolio` in `tracks/personal-portfolio/` (src layout, Python ≥ 3.11, polars + pyarrow, pytest; stdlib `urllib`, `tomllib`); data root `$PORTFOLIO_DATA_ROOT` (default `~/portfolio-data`) outside repo; Binance read-only HMAC key; public JSON-RPC only; Binance public prices; snapshots + recorded flows → NAV/TWR; single static offline HTML; CLI `collect|build|dashboard|run|demo`.

### 1.5 In scope / non-goals

| In scope | Non-goals (this slice) |
|---|---|
| Binance: Spot, Funding, Simple Earn flexible+locked positions and rewards, USDⓈ-M balances/positions/income, deposits, withdrawals, bounded recent spot trades | Trading, order placement, recommendations (SPEC-001 §1.5) |
| EVM: native + configured ERC-20 balances, V3-compatible LP positions, optional recent Transfer-log discovery, EIP-1967 proxy probe | Tax / cost basis (SPEC-001 §1.5) |
| Prices: Binance public ticker + 1d klines for flow days | Uniswap v4 (positions are not NFTs in a per-owner enumerable PM; enumeration needs `PositionManager` logs/subgraph/indexer and PoolManager `extsload` state reads → separate slice) |
| Snapshot NAV series, Binance-perimeter TWR | Full 5-year backfill (SPEC-001 P2) and reconciliation (SPEC-001 §7.2) |
| Dashboard with 10 sections, `demo` with SAMPLE DATA | XIRR, benchmarks, opportunity cost vs BTC/ETH (SPEC-001 P3) |
| Coverage/gap report per endpoint and network | On-chain historical flows, Etherscan, Solana, NFTs other than V3 positions |
| | Alerts, scheduling, multi-user, any web server |

### 1.6 Deviations from SPEC-001 (deliberate)

| # | SPEC-001 says | SPEC-002 does | Why |
|---|---|---|---|
| D1 | Package `portfolio_history`, `config/portfolio.toml`, `state/ingest.sqlite`, `runs/` | Package `portfolio`; `config.toml` at data-root top; no SQLite; `logs/` holds run summaries | Lead decision; slice has no resumable backfill, so a task DB is unjustified. Every run re-fetches its lookback window; raw is still append-only and dedup is by natural key. |
| D2 | `quantity` decimal(38,18), never float | `quantity` Float64 **plus** `quantity_dec` exact decimal string; on-chain integer strings kept (`liquidity`, `token_id`) | Polars Decimal is still uneven; dashboard math tolerates float. Exactness is preserved in strings for SPEC-001 reconciliation later. Parsing is always string→`Decimal`→float, never float arithmetic on raw strings. |
| D3 | Daily positions from ledger; TWR on daily NAV | NAV from **run snapshots** (irregular times); TWR chain-linked over snapshot sub-periods | No full ledger yet. Same formula (§5.9) with "day" replaced by "sub-period". |
| D4 | Stablecoins priced at market, never 1.0 | Other stablecoins priced at market vs USDT; **USDT itself** = 1 USD unless a `USDTUSD`-like market exists, labeled `USDT_USD_ASSUMED` and listed in assumptions | Binance spot has no USD quote for USDT (VERIFY). USDT depeg is therefore invisible in this slice (FM11). |
| D5 | Prices = UTC daily close | Snapshot prices = ticker last price at fetch time; flows = 1d kline close of flow day | Snapshot is "as of now". Flow convention matches SPEC-001. |
| D6 | Rewards/fees valued at receipt | Income/fees valued at as-of price, labeled `VALUED_AT_ASOF_PRICE`; native quantities shown first | Avoids a kline call per event; most futures income is USDT. |
| D7 | Deposit/withdrawal legs include `external` counter-leg | Only in-perimeter legs; flows derived from `event_type` | Single perimeter with flows (Binance) in this slice. |
| D8 | Four numeraires | USD only | Scope. |
| D9 | Idle cost integrated over days | Point-in-time estimate: current idle balance × current flexible APR, labeled `ESTIMATE` | No position history yet. |
| D10 | On-chain via Etherscan V2 + archive RPC | Public JSON-RPC, latest block only | Lead decision; no keys, no history. |
| D11 | Account ids `web3:<chain>:<addr_hash>` | `web3:<network>:<wallet_label>`; full address in its own column (data root only) | Labels are readable and not linkable; address never rendered unmasked by default. |

---

## 2. Acceptance Criteria (testable)

| # | Criterion | How tested |
|---|---|---|
| AC1 | `python -m portfolio demo --out X.html` succeeds with no data root, no config, no network, and the file contains "SAMPLE DATA", all 10 section ids (§5.15), no `<script`, no `http://`/`https://`, no `src=` attribute | WP-C test + lead |
| AC2 | Rendering is deterministic: same `DashboardModel` → byte-identical HTML (no wall clock in renderer) | WP-C test |
| AC3 | Every model string is HTML-escaped: a token symbol `<img src=x onerror=alert(1)>` renders as text | WP-C test |
| AC4 | No secret (key, secret, signature) appears in raw files, normalized tables, logs, or HTML; `RawStore.write` rejects params containing `signature`, `timestamp`, `recvWindow`, `apikey` (case-insensitive) | WP-A + WP-B tests; lead greps data root after fixture run |
| AC5 | With `mask_addresses = true`, no configured full address and no full tx hash appears in the HTML | WP-A model test + lead grep on live run |
| AC6 | Every planned request (incl. skipped/aborted) yields exactly one `RawRecord` and one `CoverageRow`; every (source, endpoint, scope) appears in the data-quality table, even when fully OK | WP-B + WP-A tests |
| AC7 | `UNPRICED` rows never contribute to `nav_usd`; tokens of kind `unknown`, `spam`, `tokenized_stock`, or `DISCOVERED` are UNPRICED even if their symbol equals a Binance asset | WP-A pricing test |
| AC8 | TWR worked example (§7.1) reproduces to 1e-12; < 2 complete snapshots → `twr=None`, reason `INSUFFICIENT_HISTORY`, dashboard text starts "Insufficient history" | WP-A + WP-C tests |
| AC9 | LP math vectors (§5.13.4) reproduce to relative 1e-12 (amounts) and 1e-9 (tick boundary constants) | WP-B tests |
| AC10 | Re-running `build` with no new raw produces identical sorted-row content hashes of every normalized table and snapshot | WP-A test |
| AC11 | One failing network/endpoint does not abort others; it surfaces as an error row, a `WarningItem`, exit code 1, and a `PARTIAL_SNAPSHOT` label | WP-B + WP-A tests |
| AC12 | Data root inside any git working tree → exit 3 before any network call | WP-A + WP-C test |
| AC13 | No unit test touches the network (autouse guard); live tests only with `-m live` and `PORTFOLIO_LIVE=1` | conftest |
| AC14 | Before first real exchange run, every **VERIFY** item in §5.12/§5.13 is checked against official docs and corrected in this spec (status V) | Lead / user checklist |
| AC15 | Live on-chain integration (§7.4) shows native balances on all enabled networks, BSC/Robinhood LP positions with token amounts and in/out-of-range, and a coverage row per (network, wallet) | Lead |

---

## 3. Failure Modes

| # | Failure mode | Detection | Mitigation |
|---|---|---|---|
| FM1 | API key/secret leaks (log, raw meta, HTML, git) | AC4 tests; log redaction filter; `.gitignore`; lead grep | Secrets only in env or data-root `.env`; `BinanceCredentials` repr hides fields; params sanitized; read-only + IP-restricted key; umask 077 |
| FM2 | Address/wealth leak via dashboard shared or committed | AC5; reports live in data root | Masking default on; HTML has no network calls; `noindex`, `no-referrer` meta; data root outside repo (AC12) |
| FM3 | Unknown/spoofed token priced by symbol (fake "USDT") inflates NAV | AC7 | Pricing only via explicit `price_symbol` in config; discovered/unknown tokens never priced |
| FM4 | Malicious token metadata (HTML/JS, bidi chars) executes or spoofs in HTML | AC3 | WP-B strips control/format chars and caps length; WP-C escapes everything; CSP `default-src 'none'`; zero JavaScript |
| FM5 | Partial run (one venue down) makes NAV drop → fake negative return | `snapshot_complete=False` | Partial snapshots plotted but excluded from TWR; `PARTIAL_SNAPSHOT` critical warning |
| FM6 | Window/page truncation hides history | `truncated=True` / rows == limit at `max_pages_per_window` | Coverage `truncated` → gap `TRUNCATED`; warning; raise config bound |
| FM7 | Endpoint path/field wrong or changed (from-memory spec) | HTTP 4xx, `NormalizeIssue` counts, missing fields | VERIFY list (AC14); raw-first allows re-normalization; one endpoint failure isolated |
| FM8 | Rate limiting / IP ban (Binance 429/418, Robinhood RPC 429) | `http_stats` (`http_429`), `CollectAbort` | Per-client pacing, `Retry-After`, exponential backoff with jitter, weight-header throttle; 418 aborts collect |
| FM9 | Double counting Simple Earn: spot `LD<ASSET>` shadow balances plus Earn positions | LD rows present while Earn positions OK | §5.12.3 LD-shadow rule (drop only when Earn flexible fetch OK and asset matches); else keep with `LD_SHADOW_KEPT` |
| FM10 | Flow missing or unpriced → TWR distorted | Coverage of deposit/withdraw endpoints over sub-period; `FLOW_UNPRICED` | Sub-period excluded with label; TWR reason `PARTIAL_PERIODS` |
| FM11 | USDT depeg invisible (D4) | Assumption listed | Labeled; use `usdt_usd_symbols` if a USD market becomes available |
| FM12 | LP amounts wrong (sign extension, decimals, token order) | AC9 vectors; in-range invariants | Exact decoding rules §5.13; Decimal math; pool-implied price shown as info only |
| FM13 | Pool-implied price used for NAV (manipulable, illiquid pools) | AC7-style test: `POOL_IMPLIED` never sets `value_usd` | Contract forbids it (§5.8) |
| FM14 | Public RPC returns stale/inconsistent state across calls | Block number recorded per record | All `eth_call` of one network pinned to one block number per run |
| FM15 | Clock skew → Binance `-1021` | Error code | Server-time sync at start; resync + retry once |
| FM16 | Running with real keys in the ephemeral cloud sandbox | — (cannot detect reliably) | §9: run only on the user's machine; no key in this session; exchange tested via fixtures only |
| FM17 | Pay/P2P/fiat/Convert flows not collected → Binance TWR wrong if used | Assumption list; §10 Q2 | Labeled in assumptions and TWR notes; out of scope |
| FM18 | Huge HTML (thousands of spam tokens) | Row counts | Dust collapse (`dust_usd`); `MAX_DISCOVERED_TOKENS = 50` |

---

## 4. Monitoring (personal batch)

| Signal | Where | Threshold / action |
|---|---|---|
| Run summary: records by `RawStatus`, `http_stats`, aborted sources, errors | stdout + `logs/run-<run_id>.json` (WP-C CLI writes from `CollectSummary`/`BuildSummary`) | Any `error` → exit 1 |
| Coverage table (status, gaps, last success) | Dashboard §10 data quality | Any gap in the lookback horizon shown; `truncated` is a warning |
| Freshness per source group | Dashboard header | `STALE` if older than `stale_after_hours` (default 24) |
| UNPRICED / UNDECODED / NormalizeIssue counts | Dashboard header + §10 | Increase vs previous run visible via counts |
| Partial snapshots | Header + warnings | Critical warning; excluded from TWR |
| Logs | `logs/run-<run_id>.log` (redacted) | Inspect on exit ≠ 0 |

---
## 5. THE CONTRACT

### 5.0 Global conventions (normative)

| Topic | Rule |
|---|---|
| Timestamps in Python | `int` epoch **milliseconds UTC**. Field names start with `ts_` (rows) or end with `_ms` (views). No naive datetimes anywhere. |
| Timestamps in Parquet | Every `ts_*` column is `pl.Datetime("ms", "UTC")`. |
| Month key | `"YYYY-MM"` of the UTC timestamp. Day = UTC calendar day (SPEC-001 §6.1). |
| Quantities | Human units (already divided by `10**decimals`). `quantity: float` and `quantity_dec: str` (exact, `format(Decimal, "f")`, no exponent, trailing zeros stripped, `"0"` for zero). Signed: + in / held, − out. |
| On-chain integers | Parsed as Python `int`; uint256/uint128/uint160 values that leave Python are decimal strings (`token_id`, `liquidity`, `sqrt_price_x96`). |
| Money | `value_usd`, `price_usd`: float USD. `None` means unpriced, never 0. |
| Rates | APR as fraction per year (`0.05` = 5 %). Shares in [0, 1] (may exceed range if negative values exist). |
| Addresses | Stored lowercase `0x` + 40 hex. Masked display: `s[:6] + "…" + s[-4:]` (U+2026), e.g. `0x66cf…2e76`. Tx hashes masked the same way. |
| Labels | Values of `Label` (§5.1). Stored as sorted, de-duplicated tuples. |
| Enums | Stored as their string `.value`. Producers must only emit listed values. |
| Determinism | Normalizers and metrics are pure (no wall clock, no network, no randomness). Only the CLI reads the clock (`now_ms()`), and passes it down. |
| Errors: remote/data | Never raise. Collectors write a `RawRecord` with `status=error` (or `unsupported`/`skipped`) and continue. Normalizers emit a `NormalizeIssue` and skip the bad record/row. Metrics emit labels/warnings. |
| Errors: raise | `ConfigError` (bad config), `UnsafeDataRootError`, `NoDataError`, `CollectAbort` (HTTP 418), `ValueError` for programmer contract violations (e.g. secret in params, raw file collision). |
| Logging | stdlib `logging`, logger names `portfolio.<module>`. Never log params of signed requests, headers, or bodies at INFO. |

### 5.1 `src/portfolio/types.py` (verbatim, normative)

Owned by WP-A. WP-B and WP-C **copy this block byte-for-byte** into their branches to build against it. At merge all copies must be identical; any difference is a contract violation. Annotations are strings (`from __future__ import annotations`); use `typing.get_type_hints` when introspecting. Dataclasses that contain `dict` fields are frozen but not hashable; do not hash them.

```python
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

@dataclass(frozen=True)
class AppConfig:
    schema_version: int
    general: GeneralConfig
    pricing: PricingConfig
    binance: BinanceConfig
    networks: dict[str, NetworkConfig]
    wallets: tuple[WalletConfig, ...]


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
```

`src/portfolio/__init__.py` (WP-A, verbatim):

```python
"""Personal portfolio dashboard (SPEC-002)."""
from portfolio.types import CONTRACT_VERSION

__version__ = "0.1.0"
__all__ = ["CONTRACT_VERSION", "__version__"]
```

### 5.2 File tree and ownership

Root of the track: `/root/crypto-quant-platform/tracks/personal-portfolio/`. **A file is written by exactly one WP.** Directories `tests/core`, `tests/collectors`, `tests/dashboard` have no `__init__.py`; test basenames are prefixed `test_a_`, `test_b_`, `test_c_` to avoid collisions.

| Path | Owner | Purpose |
|---|---|---|
| `/root/crypto-quant-platform/.gitignore` | A | Defense-in-depth ignores (§8.2) |
| `pyproject.toml` | A | Build + pytest config (§5.2.1, verbatim) |
| `README.md` | A | Short pointer to SPEC-002 §9 run instructions |
| `config.example.toml` | A | §5.7 example with placeholder addresses only |
| `src/portfolio/__init__.py` | A | Version (verbatim above) |
| `src/portfolio/types.py` | A | Contract types (verbatim §5.1) |
| `src/portfolio/paths.py` | A | `resolve_paths`, `assert_safe_data_root` |
| `src/portfolio/config.py` | A | `load_config`, defaults merge, validation |
| `src/portfolio/defaults.py` | A | Default networks, tokens, LP managers (§5.7.3) |
| `src/portfolio/secrets.py` | A | `load_binance_credentials` |
| `src/portfolio/logutil.py` | A | `setup_logging`, redaction filter |
| `src/portfolio/timeutil.py` | A | `now_ms`, `new_run_id`, `month_key`, `day_start_ms` |
| `src/portfolio/mask.py` | A | `mask_address`, `mask_hex` |
| `src/portfolio/raw_store.py` | A | `RawStore` (implements `RawSink`) |
| `src/portfolio/tables.py` | A | Row dataclasses ↔ polars (dtype rule §5.4), Parquet read/write, content hash |
| `src/portfolio/pricing.py` | A | `PriceBook`, `build_price_book` |
| `src/portfolio/snapshot.py` | A | `build_snapshot`, completeness rule |
| `src/portfolio/metrics/__init__.py` | A | empty |
| `src/portfolio/metrics/nav.py` | A | NAV series, TWR (§5.9) |
| `src/portfolio/metrics/flows.py` | A | Flow extraction and valuation |
| `src/portfolio/metrics/income.py` | A | Income/cost aggregation |
| `src/portfolio/metrics/idle.py` | A | Idle-capital estimate |
| `src/portfolio/metrics/quality.py` | A | Coverage → `CoverageView`, gaps, counts, freshness, assumptions |
| `src/portfolio/metrics/warnings.py` | A | `WarningItem` rules (§5.10) |
| `src/portfolio/build.py` | A | `run_build` orchestration |
| `src/portfolio/model.py` | A | `build_dashboard_model` |
| `tests/conftest.py` | A | Autouse network guard; `live` marker skip logic |
| `tests/core/**` | A | WP-A tests + `tests/core/fixtures/` |
| `src/portfolio/net/__init__.py` | B | empty |
| `src/portfolio/net/http.py` | B | `HttpClient`, `HttpResponse`, `HttpTransportError`, `HttpBanned` |
| `src/portfolio/binance/__init__.py` | B | empty |
| `src/portfolio/binance/client.py` | B | Signed client, time sync, error classification |
| `src/portfolio/binance/endpoints.py` | B | Endpoint table, window planner, pagers |
| `src/portfolio/binance/public.py` | B | Ticker, klines |
| `src/portfolio/binance/collector.py` | B | `collect_binance` |
| `src/portfolio/onchain/__init__.py` | B | empty |
| `src/portfolio/onchain/rpc.py` | B | `RpcClient` |
| `src/portfolio/onchain/abi.py` | B | Selectors, encode/decode, string sanitization |
| `src/portfolio/onchain/lpmath.py` | B | V3 math (§5.13.3) |
| `src/portfolio/onchain/collector.py` | B | `collect_onchain` |
| `src/portfolio/collect.py` | B | `run_collect` |
| `src/portfolio/normalize/__init__.py` | B | `normalize_records`, `NORMALIZER_VERSION` |
| `src/portfolio/normalize/common.py` | B | Decimal parsing, ids, coverage-row derivation |
| `src/portfolio/normalize/binance.py` | B | Binance raw → rows |
| `src/portfolio/normalize/onchain.py` | B | RPC raw → rows |
| `tests/collectors/**` | B | WP-B tests, `conftest.py`, `fixtures/binance/*.json`, `fixtures/rpc/*.json` |
| `src/portfolio/__main__.py` | C | `raise SystemExit(main())` |
| `src/portfolio/cli.py` | C | argparse CLI (§5.16) |
| `src/portfolio/dashboard/__init__.py` | C | re-exports `render_dashboard`, `sample_model` |
| `src/portfolio/dashboard/render.py` | C | `render_dashboard` |
| `src/portfolio/dashboard/svg.py` | C | SVG chart helpers |
| `src/portfolio/dashboard/style.py` | C | `CSS: str` (light/dark) |
| `src/portfolio/dashboard/fmt.py` | C | Number/time formatting (§5.15.3) |
| `src/portfolio/dashboard/sample.py` | C | `sample_model` |
| `tests/dashboard/**` | C | WP-C tests |
| `tests/integration/test_i_pipeline_fixture.py` | Lead (post-merge) | §7.4 fixture pipeline |

#### 5.2.1 `pyproject.toml` (verbatim; WP-A writes it, B and C may copy it locally)

```toml
[build-system]
requires = ["setuptools>=68"]
build-backend = "setuptools.build_meta"

[project]
name = "personal-portfolio"
version = "0.1.0"
requires-python = ">=3.11"
dependencies = ["polars>=1.0", "pyarrow>=14"]

[project.optional-dependencies]
dev = ["pytest>=8"]

[tool.setuptools.packages.find]
where = ["src"]

[tool.pytest.ini_options]
testpaths = ["tests"]
pythonpath = ["src"]
addopts = "-q -m 'not live'"
markers = ["live: hits real public endpoints; needs PORTFOLIO_LIVE=1"]
```

`tests/conftest.py` (WP-A) must: (1) autouse-monkeypatch `urllib.request.urlopen` and `socket.create_connection` to raise `RuntimeError("network disabled in unit tests")` unless the test has the `live` marker; (2) skip `live` tests unless `PORTFOLIO_LIVE=1`.

### 5.3 Cross-package function signatures (normative)

Each function below is called across a WP boundary. Callers import **lazily inside functions** (not at module top) where the callee belongs to another WP, so each WP's tests run with only its own files plus `types.py`.

#### 5.3.1 Provided by WP-A

```python
# portfolio/paths.py
def resolve_paths(env: Mapping[str, str] | None = None, *, data_root: Path | None = None,
                  create: bool = True) -> Paths: ...
    # data_root arg > env["PORTFOLIO_DATA_ROOT"] > ~/portfolio-data; expanduser().resolve();
    # create=True makes root and subdirs with mode 0o700.
def assert_safe_data_root(paths: Paths) -> None: ...
    # raises UnsafeDataRootError if root or any ancestor contains ".git" (dir or file),
    # or root is not a directory.

# portfolio/config.py
def load_config(paths: Paths) -> AppConfig: ...      # raises ConfigError; §5.7
def parse_config(text: str) -> AppConfig: ...        # same, from TOML text (tests)

# portfolio/secrets.py
def load_binance_credentials(paths: Paths, env: Mapping[str, str] | None = None
                             ) -> BinanceCredentials | None: ...
    # env BINANCE_API_KEY + BINANCE_API_SECRET both set -> use env.
    # else both present in paths.env_file -> use file. else None (log a warning if only one present).
    # .env syntax: KEY=VALUE, optional "export ", optional matching quotes, '#' comments.
    # Warn (never fail) if env_file mode & 0o077 != 0.

# portfolio/logutil.py
def setup_logging(paths: Paths, run_id: str, redact: Sequence[str] = (), *,
                  verbose: bool = False) -> None: ...
    # stderr (INFO or DEBUG) + paths.logs / f"run-{run_id}.log"; RedactingFilter replaces each
    # redact value, r"signature=[0-9a-fA-F]+", 0x40-hex addresses and 0x64-hex hashes (masked).

# portfolio/timeutil.py
def now_ms() -> int: ...
def new_run_id(now_ms: int, existing: Collection[str]) -> str: ...
    # "YYYYMMDDTHHMMSSZ" of now_ms (UTC); if taken append "-2", "-3", ...
def run_id_to_ms(run_id: str) -> int: ...
def month_key(ts_ms: int) -> str: ...                 # "YYYY-MM" UTC
def day_start_ms(ts_ms: int) -> int: ...              # UTC 00:00 of that day

# portfolio/mask.py
def mask_address(s: str) -> str: ...                  # s[:6]+"…"+s[-4:] if len(s) >= 12 else s
def mask_hex(s: str) -> str: ...                      # same rule, for tx hashes

# portfolio/raw_store.py
class RawStore:                                       # implements RawSink
    def __init__(self, raw_dir: Path) -> None: ...
    def write(self, rec: RawRecord) -> RawRecord: ...
    def iter_records(self, *, run_id: str | None = None,
                     source: str | None = None) -> Iterator[RawRecord]: ...
    def run_ids(self) -> list[str]: ...               # ascending

# portfolio/build.py
def run_build(cfg: AppConfig, paths: Paths, *, rebuild_snapshots: bool = False,
              normalizer: Callable[[Iterable[RawRecord], AppConfig], NormalizedBatch] | None = None
              ) -> BuildSummary: ...
    # normalizer None -> lazily import portfolio.normalize.normalize_records

# portfolio/model.py
def build_dashboard_model(cfg: AppConfig, paths: Paths, *, now_ms: int) -> DashboardModel: ...
    # raises NoDataError if paths.normalized has no coverage.parquet (build never ran)
```

#### 5.3.2 Provided by WP-B

```python
# portfolio/net/http.py
Transport = Callable[[str, str, dict[str, str], bytes | None, float], "HttpResponse"]
    # (method, full_url, headers, body, timeout_s) -> HttpResponse; raises OSError on transport failure

@dataclass(frozen=True)
class HttpResponse:
    status: int
    headers: dict[str, str]        # lower-cased names
    text: str
    elapsed_ms: int

class HttpTransportError(Exception): ...   # network failure after retries
class HttpBanned(Exception): ...           # HTTP 418

class HttpClient:
    def __init__(self, *, min_interval_ms: int, max_retries: int, timeout_s: float,
                 backoff_base_s: float = 1.0, backoff_max_s: float = 60.0,
                 user_agent: str = "portfolio-dashboard/0.1",
                 transport: Transport | None = None,
                 sleep: Callable[[float], None] = time.sleep,
                 clock: Callable[[], float] = time.monotonic) -> None: ...
    def request(self, method: str, url: str, *, query: Sequence[tuple[str, str]] = (),
                headers: Mapping[str, str] | None = None, json_body: Any = None) -> HttpResponse: ...
    stats: dict[str, int]          # keys: requests, retries, http_429, http_5xx, transport_errors

# portfolio/collect.py
def run_collect(cfg: AppConfig, sink: RawSink, run_id: str, creds: BinanceCredentials | None, *,
                exchange: bool = True, onchain: bool = True, now_ms: int,
                transport: Transport | None = None,
                sleep: Callable[[float], None] = time.sleep) -> CollectSummary: ...
    # Order: public ticker (if exchange or onchain) -> Binance (if exchange) -> each network (if onchain).
    # Raises CollectAbort on HTTP 418 after writing SKIPPED records for the rest of that source.

# portfolio/normalize/__init__.py
NORMALIZER_VERSION: str            # semver, starts "0.1.0"
def normalize_records(records: Iterable[RawRecord], cfg: AppConfig) -> NormalizedBatch: ...
    # Pure. Exactly one CoverageRow per RawRecord. May consume records of all runs at once;
    # per-run logic (LD shadow, decimals lookup) groups by run_id.
```

#### 5.3.3 Provided by WP-C

```python
# portfolio/dashboard/render.py
def render_dashboard(model: DashboardModel) -> str: ...      # full HTML document, UTF-8 text

# portfolio/dashboard/sample.py
def sample_model(variant: str = "full") -> DashboardModel: ...   # "full" | "empty"

# portfolio/cli.py
def main(argv: Sequence[str] | None = None) -> int: ...
```

### 5.4 Normalized storage

Dtype rule (implemented once in `tables.py`, WP-A): column order = dataclass field order; `str`→`pl.String`; `int`→`pl.Int64` except names starting `ts_`→`pl.Datetime("ms","UTC")`; `float`→`pl.Float64`; `bool`→`pl.Boolean`; `tuple[str, ...]`→`pl.List(pl.String)`; `X | None` → nullable, otherwise non-null (validated on write; violation = `ValueError`).

| File (under data root) | Row type | Written by | Sort key (stable) | Dedup rule |
|---|---|---|---|---|
| `normalized/ledger.parquet` | `LedgerLeg` | `run_build`, full rewrite | `ts_event, ledger_id` | by `ledger_id`, keep max `ts_ingested` |
| `normalized/balances.parquet` | `BalanceRow` | same | `run_id, account, asset_id, asset_kind, position_ref` | none (per run) |
| `normalized/lp_positions.parquet` | `LpPositionRow` | same | `run_id, network, position_manager, token_id` | none |
| `normalized/perp_positions.parquet` | `PerpPositionRow` | same | `run_id, symbol, position_side` | none |
| `normalized/prices.parquet` | `PriceQuote` | same | `run_id, price_source, symbol, ts_price` | none |
| `normalized/earn_rates.parquet` | `EarnRate` | same | `run_id, asset, product_id` | none |
| `normalized/coverage.parquet` | `CoverageRow` | same | `run_id, source, endpoint, scope, ts_window_start, raw_ref` | none |
| `normalized/contract_checks.parquet` | `ContractCheck` | same | `run_id, network, token` | none |
| `normalized/normalize_issues.parquet` | `NormalizeIssue` | same | `run_id, raw_ref, message` | none |
| `snapshots/holdings/<run_id>.parquet` | `HoldingSnapshotRow` | `run_build`, only for runs lacking a file (all if `rebuild_snapshots`) | `account, asset_id, asset_kind, position_ref` | none |

Content hash (AC10): sha256 over rows serialized as JSON lines in sort-key order (not Parquet bytes).

### 5.5 Identifiers

| Thing | Format |
|---|---|
| `account` (Binance) | `binance:spot`, `binance:funding`, `binance:earn_flex`, `binance:earn_locked`, `binance:usdm` |
| `account` (wallet) | `web3:<network>:<wallet_label>` |
| `account` (LP) | `web3:<network>:<wallet_label>:lp` |
| `asset_id` | Binance: `binance:<ASSET>`; native: `native:<chain_id>`; ERC-20 / LP side: `evm:<chain_id>:<lowercase address>` |
| `position_ref` | `<protocol>:<token_id>` (LP rows only) |
| `ledger_id` | `sha256(f"{source_endpoint}|{natural_key}|{leg_index}").hexdigest()[:32]` |
| `event_group_id` | `sha256(f"{source_endpoint}|{natural_key}").hexdigest()[:32]` |
| Location display (model) | `binance:spot`→"Binance Spot", `binance:funding`→"Binance Funding", `binance:earn_flex`→"Binance Earn Flexible", `binance:earn_locked`→"Binance Earn Locked", `binance:usdm`→"Binance USDⓈ-M Futures", `web3:<n>:<l>`→"<n> · <l>", `web3:<n>:<l>:lp`→"<n> · <l> · LP" |
| Allocation `by_location` key | Binance: the account; web3: `web3:<network>` (all wallets and LPs of that network) with label = network key |

### 5.6 Raw store format and RawRecord usage

File: `raw/<run_id>/<source>/<seq:06d>.json`, created exclusively (`open(..., "x")`; existing → `ValueError`). Content: `json.dumps({"meta": meta, "body_text": rec.body_text}, sort_keys=True, ensure_ascii=False)` where `meta` = all `RawRecord` fields except `body_text` and `raw_ref`, with `body_sha256` filled. `raw_ref` = the path relative to the data root (POSIX separators). `write` returns `dataclasses.replace(rec, raw_ref=..., body_sha256=...)`. `write` raises `ValueError` if any params key (recursively), lower-cased, is in `{"signature", "timestamp", "recvwindow", "apikey", "x-mbx-apikey"}`.

`body_text` is the exact HTTP response text. For composite RPC records it is `json.dumps({"block": <int>, "calls": {<name>: <JSON-RPC response object as parsed>}}, sort_keys=True)`.

| endpoint | source | kind | scope | params (sanitized) | window |
|---|---|---|---|---|---|
| `GET /api/v3/time` | binance_public | meta | `server` | `{}` | – |
| `GET /api/v3/ticker/price` | binance_public | price | `all` | `{}` | – |
| `GET /api/v3/klines` | binance_public | price | `<SYMBOL>` | `{symbol, interval:"1d", startTime, endTime, limit}` | start/end |
| `GET /api/v3/account` | binance_signed | balance | `spot` | `{omitZeroBalances:"true"}` | – |
| `POST /sapi/v1/asset/get-funding-asset` | binance_signed | balance | `funding` | `{}` | – |
| `GET /sapi/v1/simple-earn/flexible/position` | binance_signed | balance | `earn_flex` | `{current, size}` | – |
| `GET /sapi/v1/simple-earn/locked/position` | binance_signed | balance | `earn_locked` | `{current, size}` | – |
| `GET /sapi/v1/simple-earn/flexible/list` | binance_signed | rate | `earn_flex` | `{current, size}` | – |
| `GET /fapi/v3/account` (or `/fapi/v2/account`) | binance_signed | balance | `usdm` | `{}` | – |
| `GET /fapi/v3/positionRisk` (or v2) | binance_signed | balance | `usdm_positions` | `{}` | – |
| `GET /sapi/v1/capital/deposit/hisrec` | binance_signed | history | `all` | `{startTime, endTime, limit, offset}` | yes |
| `GET /sapi/v1/capital/withdraw/history` | binance_signed | history | `all` | `{startTime, endTime, limit, offset}` | yes |
| `GET /fapi/v1/income` | binance_signed | history | `all` | `{startTime, endTime, limit}` | yes |
| `GET /sapi/v1/simple-earn/flexible/history/rewardsRecord` | binance_signed | history | `flexible:<TYPE>` | `{type, startTime, endTime, current, size}` | yes |
| `GET /sapi/v1/simple-earn/locked/history/rewardsRecord` | binance_signed | history | `locked` | `{startTime, endTime, current, size}` | yes |
| `GET /api/v3/myTrades` | binance_signed | history | `<BASE>/<QUOTE>` | `{symbol, limit, fromId?}` | – |
| `rpc:eth_blockNumber` | rpc | meta | `<network>` | `{network}` | – |
| `rpc:eth_getBalance` | rpc | balance | `<network>:<wallet>` | `{network, wallet_label, address, block}` | – |
| `rpc:erc20_balanceOf` | rpc | balance | `<network>:<wallet>:<token>` | `{network, wallet_label, address, token, block, discovered: bool}` | – |
| `rpc:erc20_meta` (composite: `symbol`, `decimals`) | rpc | meta | `<network>:<token>` | `{network, token, block}` | – |
| `rpc:eth_getLogs` | rpc | discovery | `<network>:<wallet>:<in\|out>` | `{network, wallet_label, address, direction, from_block, to_block}` | – |
| `rpc:lp_enumerate` (composite: `balanceOf`, `tokenOfOwnerByIndex:<i>`) | rpc | lp | `<network>:<wallet>:<protocol>` | `{network, wallet_label, address, protocol, position_manager, block}` | – |
| `rpc:lp_position` (composite, §5.13.2) | rpc | lp | `<network>:<wallet>:<protocol>:<token_id>` | `{network, wallet_label, address, protocol, position_manager, factory, token_id, block}` | – |
| `rpc:eip1967_check` (composite: `impl`, `beacon`) | rpc | contract_check | `<network>:<token>` | `{network, token, block}` | – |

Each RPC record also carries `http_status`; `block` is the run's pinned block number for that network (int). A JSON-RPC `error` member makes `status=error` except as noted in §5.13.

### 5.7 Configuration (`$PORTFOLIO_DATA_ROOT/config.toml`)

#### 5.7.1 Schema

| Key | Type | Default | Validation / meaning |
|---|---|---|---|
| `schema_version` | int | required | must be `1` |
| `[general] mask_addresses` | bool | `true` | mask addresses and tx hashes in the dashboard |
| `[general] concentration_warn_share` | float | `0.40` | asset share of priced NAV that triggers a warning |
| `[general] custody_warn_share` | float | `0.60` | Binance share of priced NAV that triggers an info warning |
| `[general] low_base_usd` | float | `25.0` | TWR denominator floor (SPEC-001 §6.4) |
| `[general] stale_after_hours` | float | `24.0` | freshness threshold |
| `[general] dust_usd` | float | `0.0` | priced holdings with `|value_usd|` below are collapsed (0 = off) |
| `[general] top_assets_in_chart` | int | `8` | `by_asset` keeps top N then "Other" |
| `[general] dashboard_filename` | str | `"dashboard.html"` | file name in `reports/`; must match `^[A-Za-z0-9._-]+\.html$` |
| `[pricing] public_base_url` | str | `"https://api.binance.com"` | public market data (alt: `https://data-api.binance.vision`, VERIFY) |
| `[pricing] quote` | str | `"USDT"` | only `"USDT"` accepted in this slice |
| `[pricing] usdt_usd_symbols` | list[str] | `["USDTUSD"]` | first existing ticker symbol prices USDT in USD; none → `USDT_USD_ASSUMED` |
| `[pricing] stablecoins` | list[str] | `["USDT","USDC","FDUSD","DAI","TUSD","USDP","USD1","USDE","PYUSD"]` | upper-cased `price_symbol`s classed as stablecoin |
| `[binance] enabled` | bool | `true` | false → no signed calls, Binance not required for snapshot completeness |
| `[binance] spot_base_url` | str | `"https://api.binance.com"` | |
| `[binance] futures_base_url` | str | `"https://fapi.binance.com"` | |
| `[binance] recv_window_ms` | int | `5000` | 1..60000 |
| `[binance] min_interval_ms` | int | `250` | pacing between requests per client |
| `[binance] max_retries` | int | `5` | |
| `[binance] timeout_s` | float | `20.0` | |
| `[binance] history_lookback_days` | int | `90` | 1..365 |
| `[binance.window_days]` | table of int | see §5.12.2 | keys exactly: `deposits, withdrawals, futures_income, earn_flexible_rewards, earn_locked_rewards` |
| `[binance] max_pages_per_window` | int | `20` | beyond → `truncated` |
| `[binance] spot_trade_quotes` | list[str] | `["USDT","USDC","FDUSD","BTC","BNB"]` | |
| `[binance] spot_trade_symbols_extra` | list[str] | `[]` | e.g. `["SOLUSDT"]` |
| `[binance] spot_trades_max_symbols` | int | `40` | |
| `[binance] spot_trades_max_pages` | int | `3` | per symbol, 1000 trades/page |
| `[binance] futures_enabled` | bool | `true` | |
| `[binance] earn_enabled` | bool | `true` | |
| `[networks.<key>]` | table | defaults §5.7.3 | key `^[a-z0-9_]+$`; merged over defaults (§5.7.2) |
| `… enabled` | bool | `true` | false → network removed from `AppConfig.networks` |
| `… chain_id, rpc_url, native_symbol, native_price_symbol` | int, str, str, str | defaults | `native_price_symbol = ""` → `None` (UNPRICED) |
| `… min_interval_ms, max_retries, timeout_s` | int, int, float | `200, 6, 20.0` | |
| `… logs_max_block_range` | int | `5000` | max blocks per `eth_getLogs` |
| `… discovery_blocks` | int | `0` | 0 = off; else scan last N blocks |
| `… check_proxies` | bool | `true` | EIP-1967 probe for configured/discovered tokens with balance > 0 |
| `[[networks.<key>.tokens]]` | array | defaults | `address` required; `symbol`, `decimals`, `price_symbol` optional; `kind ∈ token, tokenized_stock, unknown, spam`; `note` |
| `[[networks.<key>.lp_managers]]` | array | defaults | `protocol` `^[a-z0-9_]+$`, `position_manager`, `factory` (omit or `"auto"` → `None`), `max_positions` |
| `[[wallets]]` | array | `[]` | `label` `^[a-z0-9_]+$` unique; `address` `^0x[0-9a-fA-F]{40}$` (stored lowercase); `networks` list of keys (default: all enabled networks); disabled network keys skipped with a log warning; unknown keys → `ConfigError` |

Unknown top-level or section keys → `ConfigError` (typos must not silently disable things).

#### 5.7.2 Merge rules

1. Start from `defaults.DEFAULT_NETWORKS: dict[str, dict]`.
2. For each user `[networks.<key>]`: scalar keys override; `tokens` = defaults + user, user entry replaces a default with the same lower-cased `address`; `lp_managers` likewise keyed by lower-cased `position_manager`. Unknown network keys are new networks and must give `chain_id`, `rpc_url`, `native_symbol`.
3. Drop networks with `enabled = false`.
4. All addresses lower-cased. `symbol`/`price_symbol` upper-cased except `symbol` case preserved for display (only `price_symbol` upper-cased).

#### 5.7.3 Defaults (`defaults.py`; all addresses and chain facts VERIFY)

| key | chain_id | rpc_url | native | native_price | logs_max_block_range | discovery_blocks |
|---|---|---|---|---|---|---|
| `ethereum` | 1 | `https://ethereum-rpc.publicnode.com` | ETH | ETH | 5000 | 0 |
| `bsc` | 56 | `https://bsc-rpc.publicnode.com` | BNB | BNB | 5000 | 0 |
| `base` | 8453 | `https://base-rpc.publicnode.com` | ETH | ETH | 5000 | 0 |
| `arbitrum` | 42161 | `https://arbitrum-one-rpc.publicnode.com` | ETH | ETH | 5000 | 0 |
| `robinhood` | 4663 | `https://rpc.mainnet.chain.robinhood.com` | ETH (VERIFY) | ETH | 30000 | 0 |

`robinhood` default `min_interval_ms = 500` (known HTTP 429 rate limiting). Discovery is off by default everywhere; the user enables it per network (lead: "default off for chains that 403"; we do not know which do, so off is the safe default and a 403 is recorded as `unsupported`).

Default tokens (`kind = "token"`):

| network | symbol | address | decimals | price_symbol |
|---|---|---|---|---|
| ethereum | USDC | `0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48` | 6 | USDC |
| ethereum | USDT | `0xdac17f958d2ee523a2206206994597c13d831ec7` | 6 | USDT |
| ethereum | WETH | `0xc02aaa39b223fe8d0a0e5c4f27ead9083c756cc2` | 18 | ETH |
| bsc | USDT | `0x55d398326f99059ff775485246999027b3197955` | 18 | USDT |
| bsc | USDC | `0x8ac76a51cc950d9822d68b83fe1ad97b32cd580d` | 18 | USDC |
| bsc | WBNB | `0xbb4cdb9cbd36b01bd1cbaebf2de08d9173bc095c` | 18 | BNB |
| bsc | BTCB | `0x7130d2a12b9bcbfae4f2634d864a1ee1ce3ead9c` | 18 | BTC |
| base | USDC | `0x833589fcd6edb6e08f4c7c32d4f71b54bda02913` | 6 | USDC |
| base | WETH | `0x4200000000000000000000000000000000000006` | 18 | ETH |
| arbitrum | USDC | `0xaf88d065e77c8cc2239327c5edb3a432268e5831` | 6 | USDC |
| arbitrum | USDT | `0xfd086bc7cd5c481dcc9c85ebe478a1c0b69fcbb9` | 6 | USDT |
| arbitrum | WETH | `0x82af49447d8a07e3bd95bd0d56f35241523fbab1` | 18 | ETH |

Pricing a wrapped token (WETH, WBNB, BTCB) by its underlying is a deliberate, labeled-in-config mapping by the user/defaults; it is not a symbol guess.

Default LP managers:

| network | protocol | position_manager | factory |
|---|---|---|---|
| bsc | `pancakeswap_v3` | `0x46a15b0b27311cedf172ab29e4f4766fbe7f4364` | `0x0bfbcf9fa4f9c56b0f40a671ad40e0805a091865` |
| bsc | `uniswap_v3` | `0x7b8a01b39d58278b5de7e48c8449c9f4f5170613` | `0xdb1d10011ad0ff90774d0c6bb92e5c5c8b4461f7` |
| robinhood | `v3_compatible` | `0x73991a25c818bf1f1128deaab1492d45638de0d3` | `None` (read `factory()`; one observed pool reported `0x1f7d7550b1b028f7571e69a784071f0205fd2efa`) |

#### 5.7.4 Full example `config.toml` (placeholders; `config.example.toml` in repo is identical)

```toml
schema_version = 1

[general]
mask_addresses = true
concentration_warn_share = 0.40
custody_warn_share = 0.60
low_base_usd = 25.0
stale_after_hours = 24.0
dust_usd = 1.0
top_assets_in_chart = 8
dashboard_filename = "dashboard.html"

[pricing]
public_base_url = "https://api.binance.com"
quote = "USDT"
usdt_usd_symbols = ["USDTUSD"]
stablecoins = ["USDT", "USDC", "FDUSD", "DAI", "TUSD", "USDP", "USD1", "USDE", "PYUSD"]

[binance]
enabled = true
spot_base_url = "https://api.binance.com"
futures_base_url = "https://fapi.binance.com"
recv_window_ms = 5000
min_interval_ms = 250
max_retries = 5
timeout_s = 20.0
history_lookback_days = 90
max_pages_per_window = 20
spot_trade_quotes = ["USDT", "USDC", "FDUSD", "BTC", "BNB"]
spot_trade_symbols_extra = []
spot_trades_max_symbols = 40
spot_trades_max_pages = 3
futures_enabled = true
earn_enabled = true

[binance.window_days]          # UNVERIFIED maxima; see SPEC-002 §5.12.2
deposits = 90
withdrawals = 90
futures_income = 7
earn_flexible_rewards = 30
earn_locked_rewards = 30

[networks.ethereum]
enabled = true

[networks.base]
enabled = false

[networks.robinhood]
discovery_blocks = 200000      # last ~N blocks; chunked by logs_max_block_range
logs_max_block_range = 30000
min_interval_ms = 500

[[networks.robinhood.tokens]]
address = "0x0000000000000000000000000000000000000001"   # placeholder: tokenized stock
symbol = "COIN"
decimals = 18
kind = "tokenized_stock"
note = "Robinhood Chain stock token; no Binance price"

[[networks.bsc.tokens]]
address = "0x0000000000000000000000000000000000000002"   # placeholder: unknown airdrop
kind = "unknown"
note = "Unsolicited token; do not interact"

[[wallets]]
label = "main"
address = "0x0000000000000000000000000000000000000000"   # your public address
networks = ["ethereum", "bsc", "arbitrum", "robinhood"]
```

### 5.8 Pricing (WP-A, `pricing.py`)

```python
@dataclass(frozen=True)
class PricedValue:
    price_usd: float | None
    source: str                    # PriceSource value
    labels: tuple[str, ...]

class PriceBook:
    def usdt_usd(self) -> PricedValue: ...
    def price(self, price_symbol: str) -> PricedValue: ...
    def kline_close_usd(self, price_symbol: str, day_start_ms: int) -> PricedValue: ...

def build_price_book(quotes: Iterable[PriceQuote], cfg: PricingConfig, run_id: str) -> PriceBook: ...
    # ticker quotes: only those with this run_id; kline quotes: all runs (latest run wins per symbol/day)
```

Rules, in order, for a holding/balance row:

1. If `price_symbol is None` or labels ∩ {`UNKNOWN_TOKEN`, `SPAM`, `TOKENIZED_STOCK`, `DISCOVERED`} ≠ ∅ → `price_usd=None`, `source=none`, add `UNPRICED`.
2. `usdt_usd`: first symbol in `usdt_usd_symbols` present in this run's ticker → that price, source `binance_ticker`; else `1.0`, source `usdt_par_assumed`, label `USDT_USD_ASSUMED`.
3. `price_symbol == "USDT"` → `usdt_usd`.
4. `f"{price_symbol}USDT"` in ticker → `ticker_price × usdt_usd.price_usd`, source `binance_ticker`, labels of `usdt_usd`.
5. Else → `UNPRICED`. No inverse markets, no cross rates, no pool prices, no symbol similarity.

`value_usd = quantity × price_usd`. `POOL_IMPLIED` is only ever stored in `LpView.price_current_info`; it never produces `value_usd` (manipulable with little capital, often illiquid, and it would make NAV depend on the very position being valued). Asset class: `UNPRICED` → `unpriced`; `price_symbol ∈ stablecoins` → `stablecoin`; else `volatile`.

### 5.9 Snapshot, NAV, flows, TWR (WP-A)

**Snapshot of run R** (`snapshot.py`): one `HoldingSnapshotRow` per `BalanceRow` of run R, priced with `build_price_book(prices, cfg.pricing, R)`. `ts_snapshot = max(ts_fetched)` of R's balance rows. Built for every run that has ≥ 1 `BalanceRow` or any `kind=balance` coverage row.

**Completeness** (`snapshot_complete`): true iff all *required groups* of run R have coverage status in {`ok`, `empty`}:

| Group | Required when | Coverage rows (run R) |
|---|---|---|
| prices | always | `GET /api/v3/ticker/price` |
| binance core | `binance.enabled` | `GET /api/v3/account`, `POST /sapi/v1/asset/get-funding-asset` |
| binance earn | `binance.enabled and earn_enabled` | both `simple-earn/*/position` |
| binance futures | `binance.enabled and futures_enabled` | `/fapi/v*/account` |
| each (wallet, network) | per config | `rpc:eth_getBalance`, every `rpc:erc20_balanceOf` with `discovered=false`, every `rpc:lp_enumerate` and `rpc:lp_position` |

Missing row = not ok. Incomplete → every row of that snapshot gets `PARTIAL_SNAPSHOT`.

**NAV points**: for each snapshot and each perimeter P (`binance`: venue binance; `web3`: venue web3; `portfolio`: all) → `NavPoint(nav_usd = Σ value_usd where not None, complete, unpriced_count)`. Perimeters with no rows in config scope are omitted.

**Flows** (`metrics/flows.py`): ledger legs with `event_type ∈ {deposit, withdrawal}`, `leg_role = principal`, `venue = binance`, without `NOT_FINAL`. `value_usd = quantity × PriceBook.kline_close_usd(asset, day_start_ms(ts_event))` (USDT → `usdt_usd`); missing → `None` + `FLOW_UNPRICED`. Withdrawal fee legs are costs (income section), not flows.

**TWR** for perimeter P over complete snapshots `t_0 < … < t_n`:

```
F_i  = Σ value_usd of flows in P with t_{i-1} < ts_event <= t_i           (deposits +, withdrawals −)
r_i  = (NAV_i − NAV_{i−1} − F_i) / (NAV_{i−1} + F_i)                      (flows at start of sub-period)
TWR  = Π_{included i} (1 + r_i) − 1
TWR_annualized = (1 + TWR)^(365 / days) − 1   only if (t_n − t_0) >= 365 days, else None
```

Sub-period i is **excluded** (`included=False`, `ret=None`) when any of these holds; the label is added to the sub-period and to `TwrResult.labels`:

| Label | Condition |
|---|---|
| `FLOW_UNPRICED` | any flow in (t_{i−1}, t_i] has `value_usd None` |
| `FLOW_COVERAGE_GAP` | (t_{i−1}, t_i] not fully inside the union of `ok`/`empty` windows (window end clipped to `ts_fetched`, across all runs) of **both** deposit and withdrawal endpoints |
| `LOW_BASE` | `NAV_{i−1} + F_i < low_base_usd` |
| `UNPRICED_CHANGED` | some `(account, asset_id, asset_kind, position_ref)` with non-zero quantity in both snapshots is priced in one and UNPRICED in the other |

`TwrResult.reason` codes: `None` (all sub-periods included), `PARTIAL_PERIODS`, `NO_VALID_PERIODS`, `INSUFFICIENT_HISTORY` (< 2 complete snapshots), `ONCHAIN_FLOWS_NOT_COLLECTED` (perimeters `web3`, and `portfolio` when ≥ 1 wallet is configured), `PERIMETER_EMPTY`. For `portfolio` with zero wallets, compute exactly as `binance`. `PerformanceView.insufficient_history` = fewer than 2 complete snapshots for every perimeter. `flow_convention` (exact text): `"External flows (Binance deposits and withdrawals) are applied at the start of each sub-period between consecutive complete snapshots and valued at the UTC daily close of the flow day (SPEC-001 §6.1, §6.4)."`

### 5.10 Income, idle capital, warnings (WP-A)

**Income** (`metrics/income.py`) from ledger, all months present:

| Ledger filter | `IncomeCategory` |
|---|---|
| `event_type=funding` | `funding_fee` |
| `event_type=fee`, `event_subtype=futures_commission` | `futures_commission` |
| `event_type=realized_pnl` | `realized_pnl` |
| `event_type=fee`, `event_subtype=spot_commission` | `spot_commission` |
| `event_type=fee`, `event_subtype=withdraw_fee` | `withdrawal_fee` |
| `event_type=interest` | `earn_reward` |
| `event_type ∈ {reward, unknown}` | `other_income` |

`transfer`, `deposit`, `withdrawal`, `trade` principal/counter legs are excluded. Rows grouped by (month, category, asset): `quantity = Σ`, `value_usd = quantity × latest PriceBook.price(asset)` (None if unpriced), labels ∪ {`VALUED_AT_ASOF_PRICE`}. `IncomeBar` and `totals_usd` sum priced rows only. `lookback_days = binance.history_lookback_days`. Notes include "Negative funding = paid; commissions are negative."

**Idle capital** (`metrics/idle.py`) from the latest snapshot: rows with `asset_class = stablecoin`, `value_usd > 0`, and (`account ∈ {binance:spot, binance:funding}` or (`venue = web3` and `asset_kind ∈ {token, native}` and account not ending `:lp`)). `apr` = latest-run `EarnRate.apr` for same asset with `can_purchase` (max if several products), else None. `est_annual_usd = value_usd × apr`, `est_monthly_usd = est_annual_usd / 12`; labels `ESTIMATE`, plus `BENCHMARK_PROXY` for web3 rows. Futures wallet and Earn excluded. Notes (exact topics): advertised vs realized APR (SPEC-001 A3), tier caps not modeled, web3 rows compared to a Binance rate with different risk, futures margin excluded.

**Warnings** (`metrics/warnings.py`), sorted critical → warn → info, then category, subject:

| category | severity | trigger | title (template) |
|---|---|---|---|
| `PARTIAL_SNAPSHOT` | critical | latest snapshot incomplete | "Latest snapshot is partial" |
| `COVERAGE_ERROR` | warn | any coverage `error` in latest run | "{n} request(s) failed" |
| `COVERAGE_TRUNCATED` | warn | any `truncated` | "History truncated for {endpoint} {scope}" |
| `STALE_DATA` | warn | freshness item stale | "{source} data is {h:.0f} h old" |
| `UNKNOWN_TOKEN` | warn | holding with `UNKNOWN_TOKEN` or `DISCOVERED` | "Unknown token {asset} on {network}: do not interact (no approvals, swaps, or links)" |
| `SPAM` | info | holding with `SPAM` | "Spam token {asset} excluded" |
| `TOKENIZED_STOCK` | info | holding with `TOKENIZED_STOCK` | "{asset}: tokenized stock, unpriced" |
| `CONCENTRATION` | warn | priced asset (by `price_symbol`) share > `concentration_warn_share` | "{asset} is {share:.0%} of priced NAV" |
| `CUSTODY` | info | Binance share > `custody_warn_share` | "{share:.0%} of priced NAV is on one exchange" |
| `PROXY` | warn | `ContractCheck.result = eip1967_proxy` for a held token | "{symbol} on {network} is an upgradeable proxy" |
| `PROXY_NOT_ASSESSED` | info | always, once | "Upgradeability of other token contracts was not assessed (only EIP-1967 slots probed)" |
| `LP_OUT_OF_RANGE` | warn | `LpView.in_range is False` | "{pair} #{token_id} out of range: earning no fees" |
| `FUTURES_EXPOSURE` | info | any open perp | "Open futures: {symbol} notional {usd}" |
| `LOCKED_EARN` | info | any `binance:earn_locked` holding | "{asset} locked in Simple Earn" |
| `FLOWS_INCOMPLETE` | info | always when Binance enabled | "Binance Pay, P2P, fiat, Convert and sub-account transfers are not collected" |
| `USDT_ASSUMPTION` | info | `USDT_USD_ASSUMED` used | "USDT valued at 1 USD (no USD market)" |

### 5.11 Data quality (WP-A, `metrics/quality.py`)

`CoverageView`: one per (source, endpoint, scope) seen in any run. `status` = worst status in the latest run that attempted it (order: error > unsupported > truncated > skipped > empty > ok). For `kind=history` with windows: `horizon = [latest_run_ts − history_lookback_days, latest_run_ts]`; gaps = horizon minus union of `ok`/`empty` windows across runs; each gap piece gets the reason of the latest overlapping non-ok window (`error`→ERROR, `truncated`→TRUNCATED, `unsupported`→UNSUPPORTED, `skipped`→SKIPPED) else `NOT_FETCHED`. Non-windowed kinds: no horizon; gap list empty; status carries the information.

`counts` keys (all present, 0 if none): `holdings_priced`, `holdings_unpriced`, `ledger_undecoded`, `unknown_tokens`, `discovered_tokens`, `normalize_issues`, `coverage_errors`, `coverage_truncated`, `coverage_skipped`, `coverage_unsupported`, `snapshots_total`, `snapshots_partial`, `lp_positions`, `lp_out_of_range`, `lp_closed`.

`errors`: one `ErrorView` per coverage row of the latest run with status `error`/`unsupported` (message = `CoverageRow.error`, already secret-free).

`assumptions` (include each line when applicable; first four always):
1. "Holdings are priced at Binance last-trade prices at fetch time (USDT markets)."
2. "Income and fees are valued at the as-of price, not at receipt."
3. "Flows are valued at the UTC daily close of the flow day."
4. "Endpoint limits and retention windows are unverified (SPEC-002 §5.12)."
5. "USDT is assumed to equal 1 USD." (if used)
6. "On-chain external flows are not collected; web3 and portfolio TWR are not computed." (if wallets)
7. "Idle-capital cost is an estimate: current balance × current flexible APR." (if idle rows)
8. "Pool-implied LP prices are informational and never used for NAV." (if LPs)
9. "Futures are valued as wallet balance plus exchange-reported unrealized PnL." (if futures)

**Freshness** items, in order: "Prices", "Binance balances", "Binance history", then "<network> RPC" per enabled network. `last_success_ms` = max `ts_fetched` over ok/empty coverage of that group; `status`: `disabled` (config), `not_run` (no rows ever), `error` (latest attempt not ok), else `ok`; `stale` = `age_hours > stale_after_hours`, with `age_hours = (now_ms − last_success_ms)/3.6e6`.

**Header**: `nav_usd` = portfolio-perimeter NAV of the latest snapshot (or binance if no wallets); `nav_complete` = its `snapshot_complete`; `title = "Portfolio Dashboard"`; `generated_ms = now_ms`; `as_of_ms = ts_snapshot`.

**Holdings**: priced rows sorted by `value_usd` desc; rows with `0 < |value_usd| < dust_usd` are counted in `dust_hidden_*` instead. `share = value_usd / nav_usd` (None if nav ≤ 0). Unrealized PnL rows appear as holdings with `asset_kind=unrealized_pnl`.

**LpView** from latest-run `LpPositionRow` (excluding `LP_CLOSED`) joined to snapshot rows by `position_ref`: `value_usd` = sum of both `lp_underlying` sides iff both priced; `fees_value_usd` likewise for `lp_fees` (0-quantity side counts as priced); `fee_tier_pct = fee / 10000`; `pair = f"{symbol0}/{symbol1}"`; `price_unit = f"{symbol1} per {symbol0}"`.

**PerpView**: latest-run `PerpPositionRow` with `position_amt ≠ 0`; `side` = LONG if > 0 else SHORT; `notional_usd = |notional| × price(margin_asset or "USDT")`; `unrealized_pnl_usd` likewise.

**Masking** happens in `build_dashboard_model`: when `mask_addresses`, every address and tx hash placed in any view string is masked; `wallet_display = f"{label} ({mask_address(address)})"`, else full address. The renderer never sees an unmasked address when masking is on.

### 5.12 Binance (WP-B)

#### 5.12.1 Signed client (`binance/client.py`)

| Item | Rule |
|---|---|
| Signing | `query = urlencode(params + [("recvWindow", ...), ("timestamp", local_ms + offset)])`; `signature = hmac.new(secret.encode(), query.encode(), sha256).hexdigest()`; URL = `base + path + "?" + query + "&signature=" + signature`; header `X-MBX-APIKEY`. All methods (incl. the POST) send params in the query string, empty body. VERIFY. |
| Time sync | `GET /api/v3/time` once per run (raw `meta` record); `offset = serverTime − local_ms`. On failure use offset 0 and log a warning. On error code `-1021`: resync, retry once. |
| Sanitized params | `RawRecord.params` = request params **without** `timestamp`, `recvWindow`, `signature`; never headers. |
| Auth failure | HTTP 4xx with code ∈ {`-2014`, `-2015`, `-1022`} (VERIFY) → that record `error` ("auth failed (code N): check key, IP whitelist, permissions"); every remaining planned signed request in this run → `skipped` with the same error. Public requests continue. |
| Other 4xx | record `error` with `"HTTP {status} code {code}: {msg[:200]}"`; continue with the next window/endpoint. |
| 418 | `HttpBanned` → write `skipped` for remaining Binance requests, then raise `CollectAbort`. |
| Futures version | Try `/fapi/v3/…`; on HTTP 404 try `/fapi/v2/…` once; the record's `endpoint` is the path actually used. |
| Weight throttle | If header `x-mbx-used-weight-1m` > 0.8 × `SPOT_WEIGHT_LIMIT_1M = 6000` (VERIFY), sleep to the next minute boundary. |
| No creds | If `binance.enabled` and `creds is None`: every signed request planned → `skipped`, error `"no credentials"`. |

#### 5.12.2 Endpoints, windows, paging (all VERIFY; numbers are config constants)

| Endpoint (base) | Window key / default days | Page rule | Stop | Normalizes to |
|---|---|---|---|---|
| `GET /api/v3/ticker/price` (public) | – | – | – | `PriceQuote` per symbol, `ts_price = fetched_ms`, `binance_ticker` |
| `GET /api/v3/klines` (public) | – | `startTime` = last openTime + 1 d | rows < 1000 | `PriceQuote`, `ts_price = openTime`, `price = float(row[4])`, `binance_kline_1d` |
| `GET /api/v3/account` (spot) | – | – | – | `BalanceRow` `binance:spot`, qty = free + locked |
| `POST /sapi/v1/asset/get-funding-asset` (spot) | – | – | – | `binance:funding`, qty = free + locked + freeze + withdrawing |
| `GET /sapi/v1/simple-earn/flexible/position` | – | `current += 1`, `size = 100` | rows < 100 | `binance:earn_flex`, qty = `totalAmount` |
| `GET /sapi/v1/simple-earn/locked/position` | – | same | same | `binance:earn_locked`, qty = `amount` |
| `GET /sapi/v1/simple-earn/flexible/list` | – | same | same | `EarnRate`: `asset`, `productId`, `apr=float(latestAnnualPercentageRate)`, `canPurchase`, `tiers_json=json.dumps(tierAnnualPercentageRate, sort_keys=True)` if present |
| `GET /fapi/v3/account` (futures) | – | – | – | per `assets[]`: `binance:usdm` token row qty = `walletBalance`; if `unrealizedProfit ≠ 0` an `unrealized_pnl` row (asset = margin asset, `price_symbol` = asset) |
| `GET /fapi/v3/positionRisk` | – | – | – | `PerpPositionRow` for `positionAmt ≠ 0` (`unRealizedProfit`, `markPrice`, `entryPrice`, `notional`, `leverage`, `liquidationPrice`, `marginAsset`; absent fields → None) |
| `GET /sapi/v1/capital/deposit/hisrec` | `deposits` / 90 | `offset += 1000`, `limit = 1000` | rows < 1000 | ledger (§5.12.3) |
| `GET /sapi/v1/capital/withdraw/history` | `withdrawals` / 90 | same | same | ledger |
| `GET /fapi/v1/income` | `futures_income` / 7 | `startTime = max(time) + 1`, `limit = 1000` | rows < 1000 | ledger |
| `GET /sapi/v1/simple-earn/flexible/history/rewardsRecord` × `type ∈ {BONUS, REALTIME, REWARDS}` | `earn_flexible_rewards` / 30 | `current += 1`, `size = 100` | rows < 100 | ledger `interest` |
| `GET /sapi/v1/simple-earn/locked/history/rewardsRecord` | `earn_locked_rewards` / 30 | same | same | ledger `interest` |
| `GET /api/v3/myTrades` per symbol | – (no time window) | page 1 without `fromId` (most recent 1000); next `fromId = max(0, min_id − 1000)` | rows < 1000 or `fromId == 0` or `spot_trades_max_pages` reached (→ `truncated=True` on last record) | ledger `trade`, dedupe by trade id |

Window planning: `horizon_start = now_ms − lookback_days × 86_400_000`; windows `[s, min(s + W×86_400_000 − 1, now_ms)]` consecutive from `horizon_start`. Pages per window > `max_pages_per_window` → stop, `truncated=True`. One `RawRecord` per HTTP response (page); records of one window share `window_start_ms/window_end_ms`.

Spot trade symbols: assets with non-zero spot/funding/earn quantity in this run (after LD-shadow stripping) × `spot_trade_quotes`, `asset ≠ quote`, kept only if the symbol is in this run's ticker; plus `spot_trade_symbols_extra`; de-duplicated; sorted (extras first, then alphabetical); beyond `spot_trades_max_symbols` → one `skipped` record each. Scope `"<BASE>/<QUOTE>"` (extras: split by longest matching suffix in `spot_trade_quotes`; unsplittable → skip with error).

Flow klines: after deposits/withdrawals, for each asset ≠ USDT with ≥ 1 success/pending row in the horizon and `f"{asset}USDT"` in ticker: one klines request (`interval=1d`, `startTime = day_start(min ts)`, `endTime = day_start(max ts) + 86_399_999`, `limit=1000`), chunked by 1000 days.

#### 5.12.3 Normalization rules (`normalize/binance.py`)

All numeric strings → `Decimal` → `quantity_dec`, then `float`. Zero quantities produce no `BalanceRow`. `price_symbol = asset` for every Binance balance row.

| Topic | Rule |
|---|---|
| LD shadow | In run R, if `simple-earn/flexible/position` is `ok`: drop spot rows whose asset is `"LD" + X` where X is an asset in R's flexible positions. If not ok: keep spot `LD*` rows unchanged with label `LD_SHADOW_KEPT` (they will be UNPRICED). Never strip by prefix alone (`LDO` is a real token). VERIFY that LD assets still appear. |
| Deposit | status ∈ {1, 6} → final; {0, 8} → leg with `NOT_FINAL`; other → no leg (count as issue severity info). Leg: +`amount` `coin`, `event_type=deposit`, subtype `onchain`, role principal, account by `walletType` (0/missing → spot, 1 → funding), `ts_event = insertTime` (`ts_source_field="insertTime"`), `tx_hash = txId`, natural key `deposit:{id or txId+coin+amount+insertTime}`. |
| Withdrawal | status 6 → final; {0, 2, 4} → `NOT_FINAL`; {1, 3, 5} → no leg. Legs: −`amount` (`event_type=withdrawal`, role principal) and, if `transactionFee > 0`, −fee (`event_type=fee`, subtype `withdraw_fee`, role fee). `ts_event` = `completeTime` if present else `applyTime`, both parsed as UTC `"%Y-%m-%d %H:%M:%S"` (VERIFY tz). `counterparty = address`. Natural key `withdraw:{id}`. VERIFY whether `amount` excludes the fee (if it includes it, the principal leg must be `amount − fee`). |
| Income | key `income:{tranId}:{incomeType}:{asset}:{time}:{symbol}`; account `binance:usdm`; mapping: `FUNDING_FEE`→funding/`funding_fee`/funding; `COMMISSION`→fee/`futures_commission`/fee; `REALIZED_PNL`→realized_pnl/`realized_pnl`/pnl; `TRANSFER`→transfer/`futures_transfer`/principal; `COMMISSION_REBATE`, `API_REBATE`, `REFERRAL_KICKBACK`→reward/lowercase type/reward; anything else→unknown/lowercase type/principal + `UNDECODED`. |
| Earn rewards | flexible: `+rewards` `asset`, account `binance:earn_flex`, `event_type=interest`, subtype `earn_flex_<type lower>`, role reward, key `earn_flex:{type}:{asset}:{time}:{projectId}:{rewards}`. Locked: `+amount`, `binance:earn_locked`, subtype `earn_locked`, key `earn_locked:{positionId}:{time}:{asset}:{amount}`. |
| Spot trade | key `trade:{symbol}:{id}`; base/quote from scope; buyer: +qty base (principal), −quoteQty quote (counter); seller: reverse; −commission `commissionAsset` (fee, subtype `spot_commission`) if > 0; account spot; `price_hint = price`; `trade_id = id`, `order_id = orderId`. |
| Coverage | one `CoverageRow` per record: status `ok`→`empty` if 0 data rows, `truncated` if `rec.truncated`; `rows` = len(list) / len(`rows`) / len(`balances`) / len(`assets`) / 1. |
| Malformed | missing field or unparsable number → `NormalizeIssue(severity="warn")`, skip that item, keep the rest of the record. |

#### 5.12.4 Fixture format (WP-B tests; shapes from memory, VERIFY)

`tests/collectors/fixtures/binance/<name>.json` = `{"_note": "from memory; VERIFY", "method": "GET", "path": "/api/v3/account", "status": 200, "headers": {}, "body": <JSON>}`. Fake `Transport` matches (method, path) and, where listed, query params. Minimum shapes:

```json
{"path":"/api/v3/account","body":{"balances":[{"asset":"BTC","free":"0.01000000","locked":"0.00000000"},{"asset":"LDUSDT","free":"100.0","locked":"0"},{"asset":"LDO","free":"5","locked":"0"}]}}
{"path":"/sapi/v1/asset/get-funding-asset","method":"POST","body":[{"asset":"USDT","free":"50","locked":"0","freeze":"0","withdrawing":"0","btcValuation":"0"}]}
{"path":"/sapi/v1/simple-earn/flexible/position","body":{"rows":[{"asset":"USDT","totalAmount":"100.0","latestAnnualPercentageRate":"0.05","productId":"USDT001"}],"total":1}}
{"path":"/sapi/v1/simple-earn/locked/position","body":{"rows":[{"positionId":1,"asset":"BNB","amount":"1.5","duration":"30","status":"HOLDING"}],"total":1}}
{"path":"/sapi/v1/simple-earn/flexible/list","body":{"rows":[{"asset":"USDT","productId":"USDT001","latestAnnualPercentageRate":"0.0475","canPurchase":true,"tierAnnualPercentageRate":{"0-200USDT":"0.05"}}],"total":1}}
{"path":"/fapi/v3/account","body":{"assets":[{"asset":"USDT","walletBalance":"200.0","unrealizedProfit":"-3.5","marginBalance":"196.5"}],"positions":[]}}
{"path":"/fapi/v3/positionRisk","body":[{"symbol":"BTCUSDT","positionSide":"BOTH","positionAmt":"0.002","entryPrice":"60000","markPrice":"58250","unRealizedProfit":"-3.5","liquidationPrice":"0","notional":"116.5","marginAsset":"USDT"}]}
{"path":"/sapi/v1/capital/deposit/hisrec","body":[{"id":"d1","amount":"0.5","coin":"ETH","network":"ETH","status":1,"address":"0xabc...","txId":"0xdef...","insertTime":1764547200000,"walletType":0}]}
{"path":"/sapi/v1/capital/withdraw/history","body":[{"id":"w1","amount":"100","transactionFee":"1","coin":"USDT","status":6,"address":"0x123...","txId":"0x456...","applyTime":"2025-12-02 10:00:00","completeTime":"2025-12-02 10:05:00","network":"BSC","walletType":0}]}
{"path":"/fapi/v1/income","body":[{"symbol":"BTCUSDT","incomeType":"FUNDING_FEE","income":"-0.0123","asset":"USDT","time":1764547200000,"info":"","tranId":9001,"tradeId":""}]}
{"path":"/sapi/v1/simple-earn/flexible/history/rewardsRecord","body":{"rows":[{"asset":"USDT","rewards":"0.0137","projectId":"USDT001","type":"REALTIME","time":1764547200000}],"total":1}}
{"path":"/sapi/v1/simple-earn/locked/history/rewardsRecord","body":{"rows":[{"positionId":"1","time":1764547200000,"asset":"BNB","lockPeriod":"30","amount":"0.0004"}],"total":1}}
{"path":"/api/v3/myTrades","body":[{"symbol":"BTCUSDT","id":28457,"orderId":100234,"price":"60000.00","qty":"0.01","quoteQty":"600.00","commission":"0.0005","commissionAsset":"BNB","time":1764547200000,"isBuyer":true,"isMaker":false}]}
{"path":"/api/v3/ticker/price","body":[{"symbol":"BTCUSDT","price":"60000.00"},{"symbol":"ETHUSDT","price":"3000.00"},{"symbol":"BNBUSDT","price":"600.00"},{"symbol":"USDCUSDT","price":"0.9998"}]}
{"path":"/api/v3/klines","body":[[1764547200000,"2990","3010","2980","3000.5","1000",1764633599999,"0",1,"0","0","0"]]}
{"path":"/api/v3/time","body":{"serverTime":1764547200000}}
```

Signing test vector (Binance docs example, recomputed 2026-12-06): secret `NhqPtmdSJYdKjVHjA7PZj4Mge3R5YNiP1e3UZjInClVN65XAbvqqM6A7H5fATj0j`, query `symbol=LTCBTC&side=BUY&type=LIMIT&timeInForce=GTC&quantity=1&price=0.1&recvWindow=5000&timestamp=1499827319559` → `c8db56825ae71d6d79447849e617115f4a920fa2acdcab2b053c4b2838bd6b71`.

### 5.13 On-chain (WP-B)

#### 5.13.1 RPC client (`onchain/rpc.py`)

```python
@dataclass(frozen=True)
class RpcResult:
    ok: bool
    result: Any                  # JSON "result" when ok
    error: dict | None           # JSON-RPC error object, or {"http": status} / {"transport": msg}
    http_status: int | None
    response: dict | None        # full parsed JSON-RPC response (stored in raw)
    text: str | None             # exact response text

class RpcClient:
    def __init__(self, network: NetworkConfig, http: HttpClient) -> None: ...
    def call(self, method: str, params: list[Any]) -> RpcResult: ...
    def block_number(self) -> RpcResult: ...
    def eth_call(self, to: str, data: str, block: int | str, from_: str | None = None) -> RpcResult: ...
```

POST JSON-RPC 2.0, one request per call (no batching: several public RPCs reject batches), `id` increments per client. Pacing/429/5xx via `HttpClient` (per-network instance with that network's `min_interval_ms`, `max_retries`). Classification: HTTP 403 or JSON-RPC code `-32601` → `unsupported`; other non-200 / JSON-RPC error / null result where a value is required → `error`. **Block pinning:** `eth_blockNumber` first; all `eth_getBalance`, `eth_call`, `eth_getStorageAt` of that network in the run use `hex(block)`. If that call fails with an error message containing `"header not found"` or `"missing trie node"`, retry once with `"latest"` and set params `block_fallback: true`. If `eth_blockNumber` fails, every planned record for that network is `skipped` with error "block number unavailable"; other networks continue.

#### 5.13.2 ABI (`onchain/abi.py`; selectors VERIFY)

| Name | Signature | Selector / constant |
|---|---|---|
| `BALANCE_OF` | `balanceOf(address)` | `0x70a08231` |
| `DECIMALS` | `decimals()` | `0x313ce567` |
| `SYMBOL` | `symbol()` | `0x95d89b41` |
| `TOKEN_OF_OWNER_BY_INDEX` | `tokenOfOwnerByIndex(address,uint256)` | `0x2f745c59` |
| `POSITIONS` | `positions(uint256)` | `0x99fbab88` |
| `FACTORY` | `factory()` | `0xc45a0155` |
| `GET_POOL` | `getPool(address,address,uint24)` | `0x1698ee82` |
| `SLOT0` | `slot0()` | `0x3850c7bd` |
| `COLLECT` | `collect((uint256,address,uint128,uint128))` | `0xfc6f7865` |
| `TRANSFER_TOPIC` | `Transfer(address,address,uint256)` | `0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef` |
| `EIP1967_IMPL_SLOT` | – | `0x360894a13ba1a3210667c828492db98dca3e2076cc3735a920a3ca505d382bbc` |
| `EIP1967_BEACON_SLOT` | – | `0xa3f0ad74e5423aebfd80d3ef4346578335a9a72aeaee59ff6cb3582b35133d50` |

```python
def encode_call(selector: str, *args: int | str) -> str: ...  # str arg = address -> left-padded 32 bytes
def decode_words(hexdata: str) -> list[int]: ...              # 32-byte unsigned words
def to_signed(word: int, bits: int = 256) -> int: ...         # two's complement: w - 2**256 if w >= 2**255
def word_to_address(word: int) -> str: ...                    # lowercase 0x + 40 hex (low 20 bytes)
def decode_string(hexdata: str) -> str | None: ...            # dynamic string, else bytes32; sanitized
def sanitize_symbol(s: str) -> str | None: ...
```

Decoding rules: `int24` ticks and every signed field are sign-extended to 256 bits in ABI → `to_signed(word)`. `positions` returns 12 words: `nonce, operator, token0, token1, fee, tickLower, tickUpper, liquidity, feeGrowthInside0LastX128, feeGrowthInside1LastX128, tokensOwed0, tokensOwed1`. `slot0`: use word 0 (`sqrtPriceX96`, uint160) and word 1 (`tick`, signed) only (PancakeSwap V3 differs in later fields; VERIFY). `decode_string`: if ≥ 2 words and word0 == 32 → length = word1, bytes follow; elif exactly 1 word → bytes32 right-stripped of `\x00`; UTF-8 with `errors="replace"`. `sanitize_symbol`: drop chars whose `unicodedata.category` ∈ {Cc, Cf, Co, Cs} (removes bidi overrides), collapse whitespace, strip, cap at 32 chars (`s[:31] + "…"`), empty → None. **Do not HTML-escape here** (WP-C does). `decimals` > 77 → treated as unavailable.

**LP enumeration** (`rpc:lp_enumerate`): `n = balanceOf(owner)` on the PM; ids = `tokenOfOwnerByIndex(owner, i)` for `i < min(n, max_positions)`; `n > max_positions` → `truncated=True`.

**LP position composite** (`rpc:lp_position`), calls in order, names = keys in `body_text["calls"]`:

| name | call | when |
|---|---|---|
| `positions` | PM `positions(tokenId)` | always; if it fails the record is `error` |
| `factory` | PM `factory()` | only if config `factory is None` |
| `getPool` | factory `getPool(token0, token1, fee)` | always |
| `slot0` | pool `slot0()` | pool ≠ zero address |
| `collect` | PM `collect((tokenId, owner, 2**128−1, 2**128−1))` via `eth_call` with `from = owner` (static simulation, no transaction; returns `amount0, amount1` = uncollected fees incl. accrued) | liquidity > 0 or tokensOwed > 0 |
| `token{0,1}_symbol`, `token{0,1}_decimals` | ERC-20 metadata | only for sides not in config tokens |

Record `status = ok` iff `positions` succeeded; other call failures are stored as their JSON-RPC responses and handled by the normalizer.

**LP normalization** (`normalize/onchain.py`): `liquidity == 0` and no fees → `LpPositionRow` with `LP_CLOSED`, no `BalanceRow`. Else amounts via §5.13.3 from `sqrtPriceX96` and ticks; `in_range = tick_lower <= tick_current < tick_upper`; `OUT_OF_RANGE` if false. Fees: `collect` ok → `fees_method="collect_static"`; else tokensOwed → `"tokens_owed"` + `FEES_LOWER_BOUND`; else `"none"`. Missing pool/slot0/decimals → amounts `None`, label `UNDECODED`, `NormalizeIssue`, no `BalanceRow`. `BalanceRow`s: up to four (`lp_underlying` × 2, `lp_fees` × 2 when > 0), account `web3:<network>:<wallet>:lp`, `position_ref`, labels `LP_SIDE` (+ `OUT_OF_RANGE`), `price_symbol` from config token else None, `asset_id = evm:<chain_id>:<token>`, plus `ONCHAIN_METADATA` when symbol/decimals came from chain. `price_current = (sqrtPriceX96 / 2**96)**2 × 10**(dec0 − dec1)` (info only).

**Wallet balances**: native via `eth_getBalance` (wei, 18 decimals; `asset_kind=native`, `asset = native_symbol`, `price_symbol = native_price_symbol`, `asset_id = native:<chain_id>`). Configured tokens via `balanceOf`; decimals/symbol from config, else from the run's `rpc:erc20_meta` (label `ONCHAIN_METADATA`); unknown decimals → issue, no row. Token `kind` → labels: `unknown` → `UNKNOWN_TOKEN`; `spam` → `SPAM`; `tokenized_stock` → `TOKENIZED_STOCK`; and `price_symbol` forced to None for those three.

**Discovery** (`discovery_blocks > 0`): range `[max(0, B − discovery_blocks + 1), B]` in chunks of `logs_max_block_range`; per chunk two `eth_getLogs` (`topics=[TRANSFER_TOPIC, null, pad(addr)]` = in, `[TRANSFER_TOPIC, pad(addr)]` = out). Only logs with exactly 3 topics (ERC-20 shape; 4 = ERC-721) count. Discovered = log `address` values not in config tokens and not a configured PM, ordered by latest block desc then address, capped at `MAX_DISCOVERED_TOKENS = 50`; each gets `balanceOf` (`discovered=true`) + `erc20_meta`. Their `BalanceRow`s (balance > 0) get `DISCOVERED`, `UNKNOWN_TOKEN`, `price_symbol=None`. A chunk returning `unsupported` stops further chunks for that network (remaining → `skipped`). No ledger legs are produced from logs in this slice.

**Proxy probe** (`check_proxies`): for tokens with balance > 0 in this run, `eth_getStorageAt(token, slot, block)` for impl and beacon slots; any non-zero → `ContractCheck(result="eip1967_proxy", implementation = low 20 bytes)`; both zero → `not_detected`; failure → `error`.

#### 5.13.3 V3 math (`onchain/lpmath.py`)

All in `decimal.Decimal` with a local context of precision 80.

```python
def sqrt_ratio_at_tick(tick: int) -> Decimal: ...   # sqrt(1.0001 ** tick) = Decimal("1.0001") ** (Decimal(tick) / 2)
def amounts_for_liquidity(liquidity: int, sqrt_price_x96: int, tick_lower: int, tick_upper: int
                          ) -> tuple[Decimal, Decimal]: ...   # raw token units (not divided by decimals)
def price_at_tick(tick: int, dec0: int, dec1: int) -> Decimal: ...          # token1 per token0, human
def price_from_sqrt_x96(sqrt_price_x96: int, dec0: int, dec1: int) -> Decimal: ...
def in_range(tick_current: int, tick_lower: int, tick_upper: int) -> bool: ...  # tl <= tc < tu
```

With `P = sqrt_price_x96 / 2**96`, `A = sqrt_ratio_at_tick(tick_lower)`, `B = sqrt_ratio_at_tick(tick_upper)`, `L = liquidity`:

```
if P <= A:      amount0 = L·(B − A)/(A·B),   amount1 = 0
elif P >= B:    amount0 = 0,                 amount1 = L·(B − A)
else:           amount0 = L·(B − P)/(P·B),   amount1 = L·(P − A)
human_i = amount_i / 10**decimals_i
price_at_tick = 1.0001**tick · 10**(dec0 − dec1)
```

These are the standard Uniswap V3 `LiquidityAmounts` formulas in real numbers; on-chain integer rounding differs by ≤ 1 raw unit, which is irrelevant for display.

#### 5.13.4 Test vectors (derived 2026-12-06 with Decimal precision 60–80)

| ID | Input | Expected |
|---|---|---|
| LP-V1 | `L=10**18`, `sqrt_price_x96 = 2**96` (P=1), ticks `[-6932, 6932]` | `amount0 = amount1 = 292899639932783119.3832813…` raw (equal by symmetry) |
| LP-V2 | `L=10**18`, P=1, ticks `[6932, 13864]` (below range) | `amount0 = 207109440860029119.6478829…`, `amount1 = 0` |
| LP-V3 | `L=10**18`, P=1, ticks `[-13864, -6932]` (above range) | `amount0 = 0`, `amount1 = 207109440860029119.6478829…` |
| LP-V4 | `L=10**15`, `sqrt_price_x96 = 3543191142285914205922034`, ticks `[-207240, -196320]`, dec0=18 (WETH), dec1=6 (USDC) | human `amount0 = 4.0450651589881398…`, `amount1 = 13093.808056582982…`; `price_from_sqrt_x96 = 1999.99999999999…`; `price_at_tick(-207240) = 1000.3020134684…`, `price_at_tick(-196320) = 2980.9658880618…` |
| LP-V5 | full decode: `positions` hex and `slot0` hex below, decimals 18/18, `collect` hex below | `token0=0x55d398326f99059ff775485246999027b3197955`, `token1=0xbb4cdb9cbd36b01bd1cbaebf2de08d9173bc095c`, `fee=500`, `tick_lower=-66000`, `tick_upper=-62000`, `liquidity=10**20`, `tokensOwed0=0.123`, `tokensOwed1=0.000456` (human), `sqrt_price_x96=3234476190304153087556629471`, `tick=-63973`, `in_range=True`, `amount0=230.03863328735770…`, `amount1=0.39355758261767166…`, `price_lower=0.00136081700314474…`, `price_upper=0.00203005981536578…`, `price_current=0.00166666666666666…`, `fees0=0.2`, `fees1=0.0003` |
| ABI-1 | `to_signed(0xfffffffffffffffffffffffffffffffffffffffffffffffffffffffffff2764c)` | `-887220` |
| TICK-1 | `sqrt_ratio_at_tick(-887272) × 2**96` | `≈ 4295128739` (TickMath MIN_SQRT_RATIO), rel. tol 1e-9 |
| TICK-2 | `sqrt_ratio_at_tick(887272) × 2**96` | `≈ 1461446703485210103287273052203988822378723970342` (MAX_SQRT_RATIO), rel. tol 1e-9 |

LP-V5 raw hex (no line breaks in fixtures):

```
positions: 0x0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000055d398326f99059ff775485246999027b3197955000000000000000000000000bb4cdb9cbd36b01bd1cbaebf2de08d9173bc095c00000000000000000000000000000000000000000000000000000000000001f4fffffffffffffffffffffffffffffffffffffffffffffffffffffffffffefe30ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff0dd00000000000000000000000000000000000000000000000056bc75e2d631000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000001b4fbd92b5f800000000000000000000000000000000000000000000000000000019ebac6048000
slot0:     0x00000000000000000000000000000000000000000a737ef99e7818cb34deb3dfffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff061b00000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000001000000000000000000000000000000000000000000000000000000000000000100000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000001
collect:   0x00000000000000000000000000000000000000000000000002c68af0bb140000000000000000000000000000000000000000000000000000000110d9316ec000
```

RPC fixture format: `tests/collectors/fixtures/rpc/<name>.json` = list of `{"match": {"method": "...", "to": "0x..", "data_prefix": "0x...."}, "status": 200, "response": {"jsonrpc":"2.0","id":1,"result":"0x..."}}`; the fake transport returns the first match (id rewritten to the request id). Include fixtures for: `eth_blockNumber`, `eth_getBalance`, `balanceOf`, `symbol` (dynamic string, bytes32, and a malicious `"<img src=x onerror=alert(1)>‮"`), `decimals`, LP-V5 calls, `collect` revert (`{"error":{"code":3,"message":"execution reverted"}}`), `eth_getLogs` HTTP 403, and an HTTP 429 with `Retry-After: 1` followed by 200.

### 5.14 HTTP client behaviour (WP-B, `net/http.py`)

| Situation | Behaviour |
|---|---|
| Pacing | Before each attempt, sleep so attempt starts are ≥ `min_interval_ms` apart (per client instance). |
| 2xx, other 4xx | Return `HttpResponse` (no retry). |
| 429, 5xx | Retry up to `max_retries`; delay = `Retry-After` seconds if header present (capped at `backoff_max_s`), else `min(backoff_max_s, backoff_base_s × 2**attempt) × U(0.5, 1.0)`. After the last retry return the last response. Count in `stats`. |
| 418 | Raise `HttpBanned` immediately. |
| `OSError` / timeout | Retry as above; after the last retry raise `HttpTransportError(str(exc)[:200])`. |
| Default transport | `urllib.request.Request` + `urlopen(timeout=…)`; `HTTPError` is converted to a response (status, headers, body text), not raised. |
| Logging | DEBUG: method, URL path (no query string), status, elapsed. Never headers, never query of signed requests, never bodies. |
| Headers sent | `User-Agent: portfolio-dashboard/0.1`, `Accept: application/json`; no personal data. |

### 5.15 Dashboard (WP-C)

#### 5.15.1 Document rules

| Rule | Requirement |
|---|---|
| Head | `<!DOCTYPE html>`, `<html lang="en">`, `<meta charset="utf-8">`, viewport meta, `<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; img-src data:">`, `<meta name="referrer" content="no-referrer">`, `<meta name="robots" content="noindex,nofollow">`, `<title>` = header title (+ " (SAMPLE DATA)" if sample), one inline `<style>` with `style.CSS`. |
| Forbidden | `<script`, `on*=` attributes, `<link`, `<img`, `<iframe`, `@import`, `url(`, any `http://`/`https://` string, `src=` attributes. |
| Escaping | Every model string through `html.escape(s, quote=True)`, including inside SVG `<text>`/`<title>`. |
| Theme | CSS variables for light; `@media (prefers-color-scheme: dark)` overrides. Chart colors via classes `.c0`…`.c9` (fill/stroke from variables), not inline colors. |
| Determinism | No clock, no randomness, no dict-order dependence beyond the model's tuple order; floats in SVG formatted `f"{x:.2f}"`. |
| Navigation | A top `<nav>` with in-page anchors to the 10 sections. No JavaScript; use `<details>` for long tables (> 25 rows: first 25 visible, rest inside `<details>`). |
| Labels | `<span class="lbl lbl-{LABEL}">{LABEL}</span>`; `UNPRICED`, `UNKNOWN_TOKEN`, `PARTIAL_SNAPSHOT`, `OUT_OF_RANGE` styled as warnings. |
| Sample | If `header.is_sample`: a full-width banner containing the exact text "SAMPLE DATA — synthetic numbers, not a real portfolio" at the top of `<body>`. |

#### 5.15.2 Sections (order, ids, content)

| # | id | Content (all from the model; renderer computes nothing but formatting) |
|---|---|---|
| 1 | `sec-overview` | NAV (`nav_usd`, "partial" badge if `!nav_complete`), priced/unpriced counts, as-of, generated, run id, warning counts by severity (link to `#sec-risk`), freshness table (source, last success, age, status, STALE badge), masking note |
| 2 | `sec-allocation` | Donut by class, h-bar by location, h-bar by asset; table of each with value and share; custody share; unpriced count note |
| 3 | `sec-holdings` | Priced table (location, wallet, asset, kind, qty, price, value, share, source, labels); dust note; open futures table (`perps`); separate "Unpriced holdings" table (qty + labels, no value) |
| 4 | `sec-lp` | One row per `LpView`: pair, protocol, network, wallet, token id, fee tier, range `price_lower–price_upper` + unit, current (info) price, In/Out badge, amounts, value, uncollected fees + method, labels; note that pool prices are informational |
| 5 | `sec-income` | Stacked monthly bars from `income.monthly`; totals by category; detail table; notes |
| 6 | `sec-flows` | Monthly deposits/withdrawals table; detail table (time, kind, asset, qty, value, fee, network, status, tx); notes |
| 7 | `sec-idle` | Table of idle rows; totals; every estimate labeled "estimate"; notes |
| 8 | `sec-performance` | If `insufficient_history`: text beginning "Insufficient history" with snapshot count. Else line chart of NAV per perimeter (partial points hollow); TWR table per perimeter (value or reason); sub-period table; `flow_convention` |
| 9 | `sec-risk` | Warnings grouped by severity (title, detail, subject) |
| 10 | `sec-quality` | Coverage table (source, endpoint, scope, kind, status, horizon, gaps, last success, window counts, rows), errors table, counts table, assumptions list, normalizer/contract versions |

Every section renders a one-line empty state when it has no rows (e.g. "No LP positions found for the configured position managers.").

#### 5.15.3 Formatting (`dashboard/fmt.py`)

| Value | Format |
|---|---|
| USD | `|v| ≥ 1`: `"$12,345.67"`; `0 < |v| < 1`: 4 significant digits (`"$0.004321"`); negative `"-$1,234.00"`; `None` → `"—"` |
| Quantity | up to 8 decimals, trailing zeros stripped, thousands separators; ≥ 1e9 → scientific `"1.23e+09"` |
| Price | like USD but up to 8 significant digits for < 1 |
| Share / rate / return | `"12.34%"`; `None` → `"—"` |
| Timestamp | `"2026-12-06 10:15 UTC"` from ms |
| Age | `"3.2 h"` |

#### 5.15.4 SVG helpers (`dashboard/svg.py`)

```python
def donut(slices: Sequence[tuple[str, float]], *, title: str, size: int = 220) -> str: ...
def hbar(items: Sequence[tuple[str, float]], *, title: str, width: int = 560, bar_h: int = 18,
         fmt: Callable[[float], str] | None = None) -> str: ...
def line(series: Sequence[tuple[str, Sequence[tuple[int, float, bool]]]], *, title: str,
         width: int = 720, height: int = 240) -> str: ...            # points: (ts_ms, value, complete)
def stacked_bars(months: Sequence[str], series: Sequence[tuple[str, Sequence[float]]], *, title: str,
                 width: int = 720, height: int = 260) -> str: ...    # positives stack up, negatives down
```

Each returns one inline `<svg …>` element **without** an `xmlns` attribute (HTML5 inline SVG does not need it; this keeps the no-`http` rule absolute). Each has `role="img"`, `aria-label`, a `<title>`, per-element `<title>` tooltips. `donut` ignores values ≤ 0; empty input or a single point in `line` returns an SVG containing the text "No data". Series index i uses class `c{i % 10}`.

#### 5.15.5 `sample_model()`

`"full"`: `is_sample=True`, every string synthetic (addresses `0x1111…1111` style, already masked), every section non-empty, including: 2 Binance accounts + 2 networks, an UNPRICED tokenized stock, an `UNKNOWN_TOKEN`, an out-of-range LP with `FEES_LOWER_BOUND`, an in-range LP, a short perp, 3 months of income, deposits and withdrawals, idle rows, 4 snapshots with one partial and TWR for `binance`, `ONCHAIN_FLOWS_NOT_COLLECTED` for others, one coverage error and one truncated gap, all assumptions. `"empty"`: `is_sample=True`, `nav_usd=None`, every tuple empty, `insufficient_history=True`. Both must satisfy every type in §5.1 (no `None` where not allowed).

### 5.16 CLI (WP-C, `cli.py`)

Global option: `--data-root PATH` (overrides env), `-v/--verbose`. On start: `os.umask(0o077)` (POSIX).

| Command | Steps | Exit |
|---|---|---|
| `collect [--exchange] [--onchain]` (neither → both) | `resolve_paths` → `assert_safe_data_root` → `load_config` → creds if exchange → `new_run_id(now_ms(), RawStore(paths.raw).run_ids())` → `setup_logging(redact=[key, secret])` → `run_collect(..., now_ms=now)` → write `logs/run-<run_id>.json` (CollectSummary as JSON) → print summary | 0; 1 if `by_status["error"] > 0`; 5 on `CollectAbort` |
| `build [--rebuild-snapshots]` | paths, safety, config → `run_build` → append BuildSummary to `logs/build-<latest_run_id>.json` → print | 0; 1 if `coverage_errors > 0` in latest run |
| `dashboard [--out PATH]` | paths, safety, config → `build_dashboard_model(now_ms=now_ms())` → `render_dashboard` → write (default `reports/<dashboard_filename>`, mode 0600) → print path | 0; 4 on `NoDataError` |
| `run [--exchange] [--onchain]` | collect → build → dashboard (dashboard still rendered after collect errors; not after `CollectAbort`) | max of step codes |
| `demo --out PATH` | `render_dashboard(sample_model("full"))` → write. No data root, config, or network. | 0 |

All commands: `ConfigError` → 2, `UnsafeDataRootError` → 3; message to stderr, no traceback unless `-v`. Printed summaries never include addresses (use wallet labels) or secrets.

---

## 6. Work Packages

All three start from §5.1 (`types.py`) and §5.2.1 (`pyproject.toml`) copied verbatim. None may edit a file owned by another WP. None may change §5 without a spec change reviewed by the Reviewer; if a WP finds the contract unworkable it stops and reports, it does not improvise an interface.

| WP | Owns | May import at module top | Must not |
|---|---|---|---|
| **A core & analytics** | §5.2 rows marked A | stdlib, polars, pyarrow, `portfolio.types`, own modules | import `portfolio.net`, `.binance`, `.onchain`, `.normalize`, `.collect`, `.dashboard`, `.cli` at module top (lazy import of `normalize_records` in `build.py` only) |
| **B collectors** | rows marked B | stdlib, `portfolio.types`, own modules | import polars; read the clock in normalizers; read files outside what it is passed; write anything except through `RawSink` |
| **C dashboard** | rows marked C | stdlib, `portfolio.types`, own modules | import polars; read the clock in the renderer; compute metrics (only formatting/aggregation for charts already provided by the model); import A/B modules at top of `cli.py` (lazy only) |

Definition of done per WP: own tests green with only own files + `types.py` + `pyproject.toml` present; `python -m compileall src` clean; no network in unit tests (AC13); no TODO in contract-facing code.

---

## 7. Test Plan

### 7.1 WP-A (tests/core)

| Test | Content |
|---|---|
| config | Example §5.7.4 parses; defaults merged (bsc has 4 default tokens + 1 user token; `base` removed); unknown key → `ConfigError`; bad address → `ConfigError`; wallet with unknown network → `ConfigError` |
| paths | `assert_safe_data_root` raises for a tmp dir containing `.git` and for a subdir of it; passes for a clean tmp dir |
| secrets | env beats `.env`; only-one-present → None; quotes/`export` parsed; `repr(creds)` contains neither value |
| raw store | write/read round trip; `raw_ref` format; sha256 of `body_text`; second write same seq → `ValueError`; params with `signature`/`Timestamp`/nested `apiKey` → `ValueError` |
| tables | dtype rule incl. `ts_*` → `Datetime("ms","UTC")`, list columns, nullability violation → `ValueError`; content hash stable across two writes (AC10) |
| pricing | USDT par label; `USDCUSDT` × usdt; `price_symbol=None` → UNPRICED; token labeled `UNKNOWN_TOKEN` with `price_symbol="USDT"` → UNPRICED (AC7); `TOKENIZED_STOCK` → UNPRICED; missing market → UNPRICED; kline lookup by day |
| snapshot | completeness per §5.9 table (missing futures row → partial when `futures_enabled`; not when disabled); `PARTIAL_SNAPSHOT` labels |
| TWR worked example | Binance perimeter, complete snapshots: t0 = 2026-11-01 NAV 1000; deposit +50 USDT on 2026-11-10; t1 = 2026-11-15 NAV 1100; withdrawal −100 USDT on 2026-11-20; t2 = 2026-11-30 NAV 990. Expect `r1 = 50/1050 = 0.047619047619…`, `r2 = −10/1000 = −0.01`, `TWR = 1.047619047619… × 0.99 − 1 = 0.037142857142857…` (tol 1e-12), `twr_annualized=None`, reason None |
| TWR exclusions | same with withdrawal-coverage error over (t1, t2] → only r1, reason `PARTIAL_PERIODS`, label `FLOW_COVERAGE_GAP`; NAV_prev 10 → `LOW_BASE`; unpriced flow → `FLOW_UNPRICED`; 1 snapshot → `INSUFFICIENT_HISTORY`; web3 → `ONCHAIN_FLOWS_NOT_COLLECTED` |
| income | Legs in 2026-11: funding −0.5 and +0.2 USDT, commission −1.0 USDT (futures), interest +0.01 BNB (BNB 600, USDT par) → rows `(2026-11, funding_fee, USDT, −0.3, −0.3)`, `(2026-11, futures_commission, USDT, −1.0, −1.0)`, `(2026-11, earn_reward, BNB, 0.01, 6.0)`; transfer legs excluded |
| idle | spot USDT 1000 with flexible APR 0.05 → `est_annual_usd=50.0`, `est_monthly_usd=4.1666…`; web3 USDC 200 without USDC rate → apr None, labels `ESTIMATE`,`BENCHMARK_PROXY`; usdm USDT excluded |
| gaps | lookback 90 d, horizon [T−90d, T]; deposit windows ok [T−90d, T−60d), error [T−60d, T−30d), ok [T−30d, T] → one gap with reason `ERROR`; zero-gap endpoint still listed (AC6) |
| warnings | each trigger in §5.10 produces exactly one item of the right severity |
| model | hand-built tables (no WP-B) → `build_dashboard_model`; masked: no configured full address in any string field (recursive walk) (AC5); unmasked shows it; `NoDataError` on empty dir |
| build | `run_build` with injected fake `normalizer` returning a fixed `NormalizedBatch`; second run identical hashes; snapshot only written once unless `rebuild_snapshots` |
| logging | redaction filter masks secrets, `signature=…`, addresses |

### 7.2 WP-B (tests/collectors)

| Test | Content |
|---|---|
| http | fake transport + recorded sleeps: 429 with `Retry-After: 1` then 200 → one retry, slept ≥ 1 s; 503 ×(max+1) → last response returned; 418 → `HttpBanned`; `OSError` ×(max+1) → `HttpTransportError`; pacing honoured with fake clock |
| signing | §5.12.4 vector; signed URL ends with `&signature=<hex>`; `RawRecord.params` lacks `timestamp`/`recvWindow`/`signature` |
| planner | 90 d lookback, 7 d windows → 13 windows, contiguous, last ends at `now_ms`; exactly-limit pages paginate; `max_pages_per_window` → `truncated` |
| auth abort | `-2015` on first signed call → that `error` + all other signed planned requests `skipped`; ticker still `ok` |
| no creds | all signed → `skipped` "no credentials" |
| collect fixture run | fake transport with all §5.12.4 fixtures → records via an in-memory `RawSink` fake; one record per request (AC6) |
| normalizers | each fixture → expected rows: LD shadow (`LDUSDT` dropped, `LDO` kept); deposit/withdrawal legs + fee leg; income mapping incl. an unknown `incomeType` → `UNDECODED`; trade legs (+0.01 BTC, −600 USDT, −0.0005 BNB); futures `unrealized_pnl` row −3.5; Earn rates |
| abi | ABI-1, string dynamic/bytes32 decoding, malicious symbol sanitized (bidi removed, length capped, `<` kept as text), `encode_call` of `tokenOfOwnerByIndex` |
| lpmath | LP-V1…V4, TICK-1, TICK-2 |
| lp composite | LP-V5 fixtures → `LpPositionRow` + 4 `BalanceRow`s; `collect` revert → `tokens_owed` + `FEES_LOWER_BOUND`; liquidity 0 → `LP_CLOSED` |
| onchain flow | pinned block used in every `eth_call`; `eth_getLogs` 403 → `unsupported` and remaining chunks `skipped`; chunking 200 000 blocks / 30 000 → 7 chunks × 2 directions; 4-topic logs ignored; Robinhood 429 then 200 |
| determinism | `normalize_records` twice on the same records → equal batches |

### 7.3 WP-C (tests/dashboard)

| Test | Content |
|---|---|
| render full/empty | both variants render; 10 section ids present; "SAMPLE DATA" present; "Insufficient history" present for `empty` |
| forbidden content | no `<script`, `on…=` attribute, `http://`, `https://`, `src=`, `<link`, `<img`, `url(` (AC1) |
| escaping | model with asset `<img src=x onerror=alert(1)>` → appears only escaped (AC3) |
| determinism | render twice → identical (AC2) |
| svg | donut ignores ≤ 0; hbar with negatives; line with 1 point → "No data"; labels escaped |
| fmt | table of §5.15.3 examples |
| cli | `demo --out tmp` writes file, exit 0, no network; `dashboard` with monkeypatched `build_dashboard_model` raising `NoDataError` → 4; `--data-root` inside a tmp git dir → 3 |

### 7.4 Integration (lead, after merge)

1. **Fixture pipeline** (`tests/integration/test_i_pipeline_fixture.py`): all §5.12.4 + §5.13.4 fixtures through `run_collect` → `RawStore` → `run_build` → `build_dashboard_model` → `render_dashboard`. Expect: Binance NAV = 0.01×60000 + 50 + 100 + 1.5×600 + 200 − 3.5 = **1846.5** USD (USDT par), `LDO` UNPRICED, snapshot complete, AC4 grep of the tmp data root for the fake key/secret finds nothing, AC5 holds.
2. **Live on-chain** (manual, `-m live` optional): scratch data root outside the repo; config with the user's address supplied out-of-band (never committed, never echoed into chat/logs); `binance.enabled = false`; networks ethereum, bsc, base, arbitrum, robinhood; `python -m portfolio run --onchain`; check AC15, exit code ≤ 1, Robinhood 429s absorbed (`http_stats`), `grep -c <full address>` on the HTML = 0, dashboard opens offline.
3. **Exchange live**: only on the user's machine with their key (§9), after AC14.

---

## 8. Security

### 8.1 Checklist

| Area | Control |
|---|---|
| Keys | Read-only Binance key (no trading, no withdrawal), IP-restricted; only from env or data-root `.env` (mode 600); never in config.toml, raw, normalized, logs, HTML, CLI output, exceptions; `BinanceCredentials` hides repr; redaction filter as backstop |
| Signed requests | `timestamp`, `recvWindow`, `signature` and headers never stored (enforced by `RawStore.write`) or logged |
| Addresses | Only in data-root config and data; dashboard masked by default; logs masked; CLI prints labels only; sample data synthetic |
| HTML | Escape everything; zero JS; CSP `default-src 'none'`; no external references; `noindex`, `no-referrer`; file mode 0600 |
| Untrusted chain data | Symbols sanitized (WP-B) and escaped (WP-C); unknown tokens never priced, never called beyond read-only `eth_call`/`eth_getStorageAt`; dashboard tells the user not to interact |
| Read-only on-chain | Only `eth_blockNumber`, `eth_getBalance`, `eth_call`, `eth_getLogs`, `eth_getStorageAt`; never `eth_sendRawTransaction`, no signing code exists in the package |
| Git | Data root refused inside any git work tree (AC12); `.gitignore` defense in depth; fixtures synthetic only |
| Environment | Never run with real keys in the cloud sandbox; this session has no keys |

### 8.2 `.gitignore` (repo root, WP-A, verbatim)

```gitignore
# Personal portfolio track (SPEC-002): data lives outside the repo; these are defense in depth.
.env
.env.*
portfolio-data/
tracks/personal-portfolio/data/
tracks/personal-portfolio/config.toml
*.parquet
*.json.gz
*.sqlite
dashboard*.html
# Python
__pycache__/
*.py[cod]
.venv/
venv/
.pytest_cache/
*.egg-info/
build/
dist/
```

---

## 9. Running It (user's machine)

```bash
cd /path/to/crypto-quant-platform/tracks/personal-portfolio
python3 -m venv .venv && . .venv/bin/activate
pip install -e '.[dev]'
pytest                                   # unit tests, no network

python -m portfolio demo --out /tmp/portfolio-demo.html   # preview with SAMPLE DATA

mkdir -p ~/portfolio-data && chmod 700 ~/portfolio-data
cp config.example.toml ~/portfolio-data/config.toml       # edit wallets/tokens; set [binance] enabled=false if no key
printf 'BINANCE_API_KEY=%s\nBINANCE_API_SECRET=%s\n' 'your-key' 'your-secret' > ~/portfolio-data/.env
chmod 600 ~/portfolio-data/.env          # or export the two variables in your shell instead

python -m portfolio run                  # collect + build + dashboard
xdg-open ~/portfolio-data/reports/dashboard.html          # macOS: open …
```

Binance key: API Management → create key → enable **reading only** (VERIFY that Simple Earn and futures reads need no extra permission), restrict to your IP. Run `run` once a day (manually or via cron) so snapshots accumulate; TWR needs ≥ 2 complete snapshots. Use `collect --onchain` alone only for checks: it produces partial snapshots when Binance is enabled.

---

## 10. Open Questions

1. Robinhood Chain PM `0x7399…`: which protocol (Uniswap v3 deployment or fork)? Confirm factory, native gas token (ETH?) and token addresses (e.g. COIN) to configure.
2. Addresses/networks for PQC, MONTRA, QI so they can be configured as `kind = "unknown"`.
3. Binance products used beyond this slice (Pay, P2P, fiat, Convert, sub-accounts)? If yes, Binance TWR is distorted until added.
4. Next slice: manual on-chain flows file (to unlock web3/portfolio TWR) vs Etherscan history (SPEC-001 P5)?
5. Enable discovery by default on any network (once we know which public RPCs allow `eth_getLogs`)?
6. Is pricing wrapped tokens by underlying (WETH→ETH, WBNB→BNB, BTCB→BTC) acceptable as a default?

---

## 11. Tradeoffs and Alternatives

| Decision | Alternatives | Why |
|---|---|---|
| WP-B emits dataclass rows; WP-A converts to Parquet | WP-B emits polars frames | Keeps collectors polars-free and fixtures readable; conversion cost negligible at personal scale; schema enforced once (dtype rule) |
| Verbatim shared `types.py` in the spec | Each WP defines its own stubs; protocol-only interfaces | Only byte-identical types guarantee zero-coordination parallel builds |
| Uncollected fees via static `collect` `eth_call` | feeGrowth math (`feeGrowthGlobal`, `ticks()` outside values) | Exact, fewer selectors and fork differences; fallback `tokensOwed` is labeled lower bound |
| Snapshot-based TWR now | Wait for SPEC-001 ledger | Returns become available after two runs; formula identical; honest exclusions |
| Pool-implied price info only | Use pool price for unpriced LP sides | Manipulable, illiquid, circular with the valued position (§5.8) |
| No JavaScript | Small inline JS for sorting/tooltips | Removes the whole XSS class with untrusted token metadata; `<title>` tooltips and `<details>` suffice |
| Public RPC, latest block | Etherscan V2, indexers | No keys or vendors in this slice; history deferred to SPEC-001 P5 |
| Uniswap v4 excluded | Read v4 PositionManager | v4 positions need `PositionManager` event logs or an indexer to enumerate and PoolManager `extsload` state reads; different math surface; separate slice |
| Re-fetch lookback each run, no task DB | SQLite planner (SPEC-001 §3.4) | ≤ a few hundred requests/run; append-only raw + natural-key dedup gives idempotent results without state |
