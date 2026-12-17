# Physical data model

How the logical entities in [LOGICAL.md](LOGICAL.md) are stored: files, formats, schemas, permissions, rebuild rules. Source of
truth: `src/portfolio/paths.py`, `raw_store.py`, `tables.py`, `snapshot.py`. Items added by SPEC-003 are marked **(SPEC-003)**.

## 1. Storage

There is no database server. Data is files under one **data root** (default `~/portfolio-data`, or `$PORTFOLIO_DATA_ROOT`).
The data root must be outside any git working tree (the tool refuses otherwise).

```
<data root>/                       directories mode 0700
├── config.toml                    settings and public addresses, no secrets
├── .env                           API keys, mode 0600 (BINANCE_*, ETHERSCAN_API_KEY, optional provider key)
├── imports/                       CSV exports the owner drops in (never modified); imports/bnb/*.csv
├── raw/                           L1, append-only
│   └── <run_id>/
│       └── <source>/
│           └── <seq:06d>.json     one record per response, mode 0600, exclusive create
├── normalized/                    L2, one Parquet file per table, rewritten each build
│   ├── ledger.parquet
│   ├── balances.parquet
│   ├── lp_positions.parquet
│   ├── perp_positions.parquet
│   ├── dci_positions.parquet
│   ├── prices.parquet
│   ├── earn_rates.parquet
│   ├── coverage.parquet
│   ├── contract_checks.parquet
│   └── normalize_issues.parquet
├── snapshots/
│   └── holdings/<run_id>.parquet  L3, one file per run
├── reports/                       L4 and exports
│   ├── dashboard.html             the single-file dashboard (name from config)
│   └── *.csv, *.parquet           derived trade and transaction tables (SPEC-003, see §5)
└── logs/                          run logs, secret-free
```

## 2. Raw file format (L1)

One JSON object per file: `{"meta": {...}, "body_text": "<exact response text>"}`, keys sorted, UTF-8.

| meta field | Type | Notes |
| --- | --- | --- |
| run_id, seq, source | string, int, string | file path is derived from these; components are restricted to `[A-Za-z0-9._-]` |
| endpoint, scope, kind | string | e.g. `GET /api/v3/myTrades`, symbol or wallet, coverage kind |
| params | object | sanitised request parameters; the writer rejects keys `signature`, `timestamp`, `recvWindow`, `apiKey`, `X-MBX-APIKEY` |
| window_start_ms, window_end_ms | int or null | the window requested (inclusive end) |
| fetched_ms, status, http_status, error, truncated | | when, outcome, HTTP code, short secret-free error, page bound hit |
| body_sha256 | string | sha256 of the body text, empty if no body |

Writes use exclusive create (`O_EXCL`), so a collision raises instead of overwriting. An unreadable file is logged and skipped on read.

## 3. Normalized and snapshot tables (L2, L3)

### 3.1 Type mapping

| Row field | Parquet type |
| --- | --- |
| `str` | String |
| `int` (name starts with `ts_`) | Datetime(ms, UTC) |
| `int` (other) | Int64 |
| `float` | Float64 |
| `bool` | Boolean |
| `tuple[str, ...]` | List(String) |
| `X | None` | the same type, nullable |

Validation happens before writing: a null in a non-nullable column, or a wrong type, raises an error.

### 3.2 Tables

| File | Row type | Sort key (also the logical key where noted) |
| --- | --- | --- |
| `normalized/ledger.parquet` | LedgerLeg | ts_event, ledger_id (key: ledger_id) |
| `normalized/balances.parquet` | BalanceRow | run_id, account, asset_id, asset_kind, position_ref |
| `normalized/lp_positions.parquet` | LpPositionRow | run_id, network, position_manager, token_id |
| `normalized/perp_positions.parquet` | PerpPositionRow | run_id, symbol, position_side |
| `normalized/dci_positions.parquet` | DciPositionRow | run_id, position_id |
| `normalized/prices.parquet` | PriceQuote | run_id, price_source, symbol, ts_price |
| `normalized/earn_rates.parquet` | EarnRate | run_id, asset, product_id |
| `normalized/coverage.parquet` | CoverageRow | run_id, source, endpoint, scope, ts_window_start, raw_ref |
| `normalized/contract_checks.parquet` | ContractCheck | run_id, network, token |
| `normalized/normalize_issues.parquet` | NormalizeIssue | run_id, raw_ref, message |
| `snapshots/holdings/<run_id>.parquet` | HoldingSnapshotRow | account, asset_id, asset_kind, position_ref |

### 3.3 Write rules

- Each table file is **rewritten whole and atomically**: write `<name>.parquet.tmp`, set mode 0600, then `os.replace`. A reader never sees a half-written file.
- Rows are sorted by the sort key, with ties broken by the row's JSON text, so the file content does not depend on input order.
- The **content hash** is a sha256 over the JSON lines in sort order (not over Parquet bytes), so it is stable across library versions. It is recorded in the build summary.
- The ledger is de-duplicated by `ledger_id` before writing (latest `ts_ingested` wins).

### 3.4 Indexing, partitioning, size

| Topic | Current choice | Note |
| --- | --- | --- |
| Indexes | none (Parquet scans) | row counts are small enough to scan |
| Partitioning | none: one file per table | if the ledger exceeds a few million rows, partition by year of `ts_event` and keep the same schema |
| Compression | Polars default | |
| Rough size | thousands to a few hundred thousand ledger rows, a few MB of Parquet | raw JSON is larger and dominates disk use |
| Raw file count | one file per response page, per run | a full-history Binance collection can create many small files; a later consolidation step is possible without changing the format |

## 4. Permissions and safety

| Item | Rule |
| --- | --- |
| Directories | mode 0700, created on demand |
| Files | mode 0600 |
| Data root | must not be inside a git tree |
| Secrets | `.env` only; the raw store refuses secret or signing parameters; logs are redacted by `logutil.RedactingFilter`; **(SPEC-003)** request URLs that carry a key are stored redacted |
| Backup | not automated; back up the whole data root (raw is the irreplaceable part) to encrypted storage |

## 5. Additions by SPEC-003

| Item | Physical form |
| --- | --- |
| New raw sources | directories `raw/<run_id>/<source>/` for the Etherscan, Solana and `csv_import` sources (additive values of the `Source` enum). A `csv_import` record is one parsed export (rows as JSON, file name and sha256) and is attached to the newest run |
| Ledger rows for the new sources | same `normalized/ledger.parquet` and schema; no new row type |
| Derived tables (Activity, Fill, Transfer, InternalMatch, CostSummary, RealizedResult and their helpers) | written at `dashboard` time to `reports/trades_<table>.csv` and `.parquet` (unmasked, mode 0600, full rows): `trades_activity`, `trades_fills`, `trades_transfers`, `trades_unmatched_internal`, `trades_costs`, `trades_cost_share`, `trades_realized`, `trades_spot_disposals`. Tables with no rows have a CSV header only |
| Dashboard | the same `reports/dashboard.html` with the Trades and Transactions section; at most `activity_embed_rows` (default 5,000) detail rows per table are embedded, the full tables are the CSV files |
| New config sections | `[binance]` additions (history start, request budget, optional endpoints), `[evm]`, `[solana]` in `config.toml` |

## 6. Rebuild and recovery

| Situation | Action |
| --- | --- |
| Normalizer bug fixed | delete `normalized/` and `snapshots/`, run `build`; the ledger and snapshots are rebuilt from `raw/` |
| A table file is corrupt | delete it and rebuild |
| A raw file is corrupt | it is skipped and logged; re-collect the window (a new raw record is appended; the ledger de-duplicates) |
| Data root lost | collect again; history older than the sources' retention windows may not be recoverable, so back up `raw/` |
