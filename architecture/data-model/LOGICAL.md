# Logical data model

Entities, identifiers, attributes, relationships and rules, independent of file format. Names follow
[CONCEPTUAL.md](CONCEPTUAL.md); the implemented row types are in `src/portfolio/types.py` (SPEC-002 §5.1 contract). Items added
by SPEC-003 are marked **(SPEC-003)**; their final column lists are fixed when work package WP-G is integrated.

## 1. Conventions

| Topic | Rule |
| --- | --- |
| Time | UTC, integer milliseconds; columns named `ts_*` are timestamps. `ts_event` is the source's time, `ts_ingested` and `ts_fetched` are our fetch time |
| Quantities | Signed (positive in, negative out). `quantity_dec` is the exact decimal text from the source and is authoritative; `quantity` (float) is for aggregation |
| Identity | Every row carries `raw_ref`, a pointer to the raw record it came from |
| Unknowns | A missing value is null or a label, never a guessed value (`UNPRICED`, `UNDECODED`, `INFERRED`) |
| Run | `run_id` identifies one collection run and ties together everything that run produced |
| No declared constraints in files | Keys below are enforced by the code (validation and de-duplication in `tables.py`, normalizer id rules), not by a database |

## 2. Entities and keys

### 2.1 Collection layer

| Entity | Primary key | Foreign keys | Attributes |
| --- | --- | --- | --- |
| RawRecord | (run_id, source, seq) | none | endpoint, scope, kind, params (sanitised), window start and end, fetched time, status, http status, error, truncated, body hash, raw reference. The body is stored in the file |
| CoverageRow | (run_id, source, endpoint, scope, ts_window_start, raw_ref) | raw_ref to RawRecord | kind, window end, status, row count, http status, error, fetched time |
| NormalizeIssue | (run_id, raw_ref, message) | raw_ref to RawRecord | endpoint, severity |

### 2.2 Ledger (trades and transactions)

| Entity | Primary key | Foreign keys | Attributes |
| --- | --- | --- | --- |
| LedgerLeg | ledger_id (hash of source, natural key, leg index) | raw_ref to RawRecord; event_group_id to the economic event | ts_event, ts_source_field, ts_ingested, venue, network, account, asset, quantity, quantity_dec, event_type, event_subtype, leg_role, status, tx_hash, order_id, trade_id, symbol, counterparty, price_hint, source, source_endpoint, raw_sha256, normalizer_version, labels |
| EconomicEvent (not stored) | event_group_id | none | the group of legs with the same event_group_id; materialised as Activity below |

### 2.3 Holdings and positions

| Entity | Primary key | Foreign keys | Attributes |
| --- | --- | --- | --- |
| BalanceRow | (run_id, account, asset_id, asset_kind, position_ref) | raw_ref | ts_fetched, venue, network, wallet_label, address, asset, price_symbol, quantity, quantity_dec, labels, source_endpoint |
| HoldingSnapshotRow | (run_id, account, asset_id, asset_kind, position_ref) | run_id to the run | ts_snapshot, snapshot_complete, venue, network, wallet_label, address, asset, asset_class, price_symbol, quantity, price_usd, value_usd, price_source, labels |
| LpPositionRow | (run_id, network, position_manager, token_id) | raw_ref | block, protocol, pool, token0, token1, symbols and decimals, fee tier, ticks, liquidity, amounts, uncollected fees, in-range, price bounds |
| PerpPositionRow | (run_id, symbol, position_side) | raw_ref | amount, entry and mark price, unrealised PnL, notional, leverage, liquidation price, margin asset |
| ContractCheck | (run_id, network, token) | raw_ref | symbol, result, implementation |

### 2.4 Market reference

| Entity | Primary key | Foreign keys | Attributes |
| --- | --- | --- | --- |
| PriceQuote | (run_id, price_source, symbol, ts_price) | raw_ref | price |
| EarnRate | (run_id, asset, product_id) | raw_ref | ts_fetched, apr, can_purchase, tiers |

### 2.5 Derived trade and transaction tables (SPEC-003)

Computed from LedgerLeg; never edited; rebuilt every build.

| Entity | Primary key | Derived from | Purpose and main attributes |
| --- | --- | --- | --- |
| Activity | event_group_id | LedgerLeg | one line per economic event: time, venue, network, type, subtype, assets and quantities, tx or order id, flags |
| Fill | (venue, symbol, trade_id) | LedgerLeg of type trade | time, side, quantity, price, quote value, fee, fee asset, realised PnL for futures |
| Transfer | event_group_id | LedgerLeg of type deposit, withdrawal, transfer | direction, asset, quantity, counterparty, tx hash, internal match id |
| InternalMatch | internal_match_id | Transfer pairs | the two event groups that are one movement of the owner's money; method (tx hash or inferred) |
| CostSummary | (month, venue, asset, cost_kind) | LedgerLeg with role fee | trading fees, withdrawal fees, gas; share of traded value |
| RealizedResult | (basis, asset, month, kind) | LedgerLeg of types trade, realized_pnl, funding | futures realised PnL and funding; spot result by FIFO on the analytics basis; unpriced excluded and counted |

## 3. Relationships

| From | To | Cardinality | Through |
| --- | --- | --- | --- |
| RawRecord | LedgerLeg | one to many | raw_ref |
| RawRecord | BalanceRow, LpPositionRow, PerpPositionRow, PriceQuote, EarnRate, ContractCheck, CoverageRow, NormalizeIssue | one to many | raw_ref |
| EconomicEvent | LedgerLeg | one to one or more | event_group_id |
| BalanceRow | HoldingSnapshotRow | one to one per run | run_id and the balance key, after valuation |
| PriceQuote | HoldingSnapshotRow | many to many | price_symbol and run |
| Transfer | InternalMatch | many to one | internal_match_id |
| Fill | LedgerLeg | one to many | (venue, symbol, trade_id) |

```mermaid
erDiagram
    RAW_RECORD {
        string run_id PK
        string source PK
        int seq PK
        string endpoint
        string scope
        string status
        string body_sha256
        string raw_ref
    }
    LEDGER_LEG {
        string ledger_id PK
        string event_group_id
        int ts_event
        string venue
        string network
        string account
        string asset
        decimal quantity_dec
        string event_type
        string event_subtype
        string leg_role
        string tx_hash
        string order_id
        string trade_id
        string symbol
        string raw_ref FK
    }
    BALANCE_ROW {
        string run_id PK
        string account PK
        string asset_id PK
        string asset_kind PK
        string position_ref PK
        decimal quantity_dec
        string raw_ref FK
    }
    HOLDING_SNAPSHOT_ROW {
        string run_id PK
        string account PK
        string asset_id PK
        string asset_kind PK
        string position_ref PK
        float value_usd
        string price_source
        bool snapshot_complete
    }
    PRICE_QUOTE {
        string run_id PK
        string price_source PK
        string symbol PK
        int ts_price PK
        float price
        string raw_ref FK
    }
    LP_POSITION_ROW {
        string run_id PK
        string network PK
        string position_manager PK
        string token_id PK
        string raw_ref FK
    }
    PERP_POSITION_ROW {
        string run_id PK
        string symbol PK
        string position_side PK
        string raw_ref FK
    }
    COVERAGE_ROW {
        string run_id PK
        string source PK
        string endpoint PK
        string scope PK
        int ts_window_start PK
        string status
        int rows
        string raw_ref FK
    }
    NORMALIZE_ISSUE {
        string run_id PK
        string raw_ref PK
        string message PK
        string severity
    }
    ACTIVITY {
        string event_group_id PK
        string event_type
        string flags
    }
    FILL {
        string venue PK
        string symbol PK
        string trade_id PK
        float price
        float quantity
        float fee
    }
    TRANSFER {
        string event_group_id PK
        string internal_match_id FK
    }
    INTERNAL_MATCH {
        string internal_match_id PK
        string method
    }
    COST_SUMMARY {
        string month PK
        string venue PK
        string asset PK
        string cost_kind PK
        float amount
    }
    REALIZED_RESULT {
        string basis PK
        string asset PK
        string month PK
        string kind PK
        float amount
    }

    RAW_RECORD ||--o{ LEDGER_LEG : yields
    RAW_RECORD ||--o{ BALANCE_ROW : yields
    RAW_RECORD ||--o{ PRICE_QUOTE : yields
    RAW_RECORD ||--o{ LP_POSITION_ROW : yields
    RAW_RECORD ||--o{ PERP_POSITION_ROW : yields
    RAW_RECORD ||--o{ COVERAGE_ROW : describes
    RAW_RECORD ||--o{ NORMALIZE_ISSUE : raises
    BALANCE_ROW ||--|| HOLDING_SNAPSHOT_ROW : "valued into"
    PRICE_QUOTE }o--o{ HOLDING_SNAPSHOT_ROW : "values with"
    LEDGER_LEG }o--|| ACTIVITY : "grouped into"
    LEDGER_LEG }o--o| FILL : "makes up"
    LEDGER_LEG }o--o| TRANSFER : "makes up"
    TRANSFER }o--o| INTERNAL_MATCH : "paired by"
    LEDGER_LEG }o--o{ COST_SUMMARY : "fee legs sum into"
    LEDGER_LEG }o--o{ REALIZED_RESULT : "pnl legs sum into"
```

## 4. Enumerations

| Enumeration | Values |
| --- | --- |
| Venue | `binance` and the networks (`ethereum`, `bsc`, `arbitrum`, `base`, ...; `solana` **(SPEC-003)**) in the network field |
| Source | `binance_signed`, `binance_public`, `rpc`, `sample`; **(SPEC-003)** adds `etherscan`, the Solana RPC source and `csv_import` (manual explorer export) as additive values |
| RawStatus | `ok`, `error`, `unsupported`, `skipped` |
| CoverageKind | `balance`, `history`, `price`, `rate`, `lp`, `discovery`, `contract_check`, `meta` |
| CoverageStatus | `ok`, `empty`, `truncated`, `error`, `unsupported`, `skipped` |
| EventType | `deposit`, `withdrawal`, `trade`, `fee`, `funding`, `realized_pnl`, `interest`, `reward`, `transfer`, `swap` **(SPEC-003, additive)**, `unknown`; an inferred wallet swap is `swap` with subtype `dex_swap` |
| LegRole | `principal`, `counter`, `fee`, `reward`, `funding`, `pnl` |
| AssetKind | `token`, `native`, `lp_underlying`, `lp_fees`, `unrealized_pnl` |
| AssetClass | `stablecoin`, `volatile`, `unpriced` |
| TokenKind | `token`, `tokenized_stock`, `unknown`, `spam` |
| PriceSource | `binance_ticker`, `usdt_par_assumed`, `pool_implied` (information only), `none` |

## 5. Business rules

| # | Rule |
| --- | --- |
| R1 | Quantities are signed; a trade has a principal leg and a counter leg of opposite sign, and a separate fee leg |
| R2 | A fee is always its own leg with role `fee`, in the asset the fee was paid in |
| R3 | The same raw data always yields the same `ledger_id`; if several raw records produce one id, the latest `ts_ingested` wins |
| R4 | Every row has a `raw_ref`; a row without provenance is invalid |
| R5 | A value that cannot be priced is `UNPRICED` and excluded from totals, and the count is reported |
| R6 | A holdings snapshot is `snapshot_complete` only if every required source was collected in that run |
| R7 | A movement between the owner's own accounts is `internal`, not income or spend; matched by tx hash first, then by asset, amount, address and time window (flagged `INFERRED`) |
| R8 | Spam tokens are labelled `SPAM` and excluded from totals; they stay in the ledger |
| R9 | Realised results are an analytics basis, labelled as such; they are not tax figures |
| R10 | A wallet is identified by public address only; a private key or mnemonic is never an attribute |

## 6. Differences between SPEC-001 §4.2 and the implemented LedgerLeg

SPEC-001 describes a larger target schema. The implemented `LedgerLeg` (above) is the contract; where they differ, the implemented
one wins until a spec change is approved.

| SPEC-001 §4.2 | Implemented |
| --- | --- |
| `chain` | `network` |
| `asset_id`, `asset_raw`, `asset_kind` | one `asset` column (canonical id in balances only) |
| `quantity_raw` and decimals | `quantity_dec` (exact text) and `quantity` (float) |
| `block_number` | not stored on the leg |
| `flags` | `labels` |
| `note` | not stored |
