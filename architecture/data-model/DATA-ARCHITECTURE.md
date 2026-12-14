# Data architecture: personal portfolio trades and transactions

How data moves from the Binance account and the web3 wallets to the dashboard, which layers it passes through, and why. This
document applies the principles of ADR-002 (raw-first, immutable history, provenance, reproducibility) at the scale of one person's
holdings. It covers the existing system (SPEC-002) and the additions of SPEC-003; additions are marked **(SPEC-003)**.

Related: [CONCEPTUAL.md](CONCEPTUAL.md), [LOGICAL.md](LOGICAL.md), [PHYSICAL.md](PHYSICAL.md), SPEC-001, SPEC-002, SPEC-003, ADR-002.

## 1. Principles

| Principle | What it means here |
| --- | --- |
| Raw first | Every API response is stored unchanged, with a hash, before anything interprets it. A normalizer bug can be fixed and the history rebuilt |
| Append-only raw, rebuildable everything else | Raw files are never edited. Normalized and derived tables are a pure function of the raw store plus the code version, and can be deleted and regenerated |
| Idempotent | Re-collecting or re-building produces the same ledger ids and the same tables; duplicates cannot occur |
| Provenance on every row | A ledger row carries its source, endpoint, raw file reference, raw hash and normalizer version |
| Unknowns are labelled, never guessed | `UNPRICED`, `UNDECODED`, `INFERRED`, `PARTIAL_HISTORY`, `UNMATCHED_INTERNAL`; completeness is reported per source |
| Read-only, local-first | Read-only keys only; data on the owner's machine in a data root outside any git tree; no cloud service |
| One time model | UTC millisecond timestamps; event time, ingest time and fetch time are separate fields |

## 2. Layers

| Layer | Content | Format | Mutability | Produced by |
| --- | --- | --- | --- | --- |
| L0 Sources | Binance REST (signed and public), Etherscan V2 **(SPEC-003)**, Solana JSON-RPC **(SPEC-003)**, EVM JSON-RPC, public prices | n/a | external | n/a |
| L1 Raw | One record per response: request metadata, status, window, hash, exact body | JSON files | append-only | collectors |
| L2 Normalized | Typed tables: ledger legs, balances, positions, prices, rates, coverage, issues | Parquet | rebuilt per build | normalizers |
| L3 Derived | Snapshots (holdings by run) and trade and transaction analytics: activity, fills, transfers, costs, realised **(SPEC-003)** | Parquet, CSV | rebuilt per build | metrics |
| L4 Presentation | Dashboard model and the single-file HTML; CSV exports | HTML, CSV | rebuilt per render | dashboard |

## 3. Data flow

```mermaid
flowchart LR
  subgraph L0["L0 Sources"]
    BS[Binance signed REST<br/>read-only key]
    BP[Binance public REST<br/>prices, exchangeInfo]
    ES[Etherscan V2<br/>EVM history]
    SOL[Solana JSON-RPC]
    RPC[EVM JSON-RPC<br/>balances, LP positions]
  end
  subgraph COL["Collectors"]
    CB[binance collector<br/>windows, paging, budget,<br/>key gate]
    CE[evm collector<br/>block-range bisection]
    CS[solana collector]
    CO[onchain collector]
  end
  RAW[(L1 Raw store<br/>raw/run/source/seq.json<br/>append-only, sha256)]
  subgraph NORM["Normalizers"]
    NB[normalize/binance]
    NE[normalize/evm]
    NS[normalize/solana]
    NO[normalize/onchain]
  end
  L2[(L2 Normalized Parquet<br/>ledger, balances, positions,<br/>prices, coverage, issues)]
  subgraph DER["Derived metrics"]
    SNAP[snapshots<br/>holdings per run]
    M1[activity, fills,<br/>transfers, costs,<br/>realised, matching]
  end
  L3[(L3 Derived<br/>snapshots/holdings/*.parquet<br/>reports/*.csv)]
  MODEL[dashboard model]
  HTML[[L4 dashboard.html<br/>single file, offline]]

  BS --> CB
  BP --> CB
  ES --> CE
  SOL --> CS
  RPC --> CO
  CB --> RAW
  CE --> RAW
  CS --> RAW
  CO --> RAW
  RAW --> NB
  RAW --> NE
  RAW --> NS
  RAW --> NO
  NB --> L2
  NE --> L2
  NS --> L2
  NO --> L2
  L2 --> SNAP
  L2 --> M1
  SNAP --> L3
  M1 --> L3
  L3 --> MODEL
  L2 --> MODEL
  MODEL --> HTML
```

Run commands (`python -m portfolio ...`): `collect` (L0 to L1), `build` (L1 to L2 and L3 snapshots), `dashboard` (L2 and L3 to L4), `run` (all three), `demo` (sample data, no data root needed).

## 4. Components

| Component | Module | Responsibility |
| --- | --- | --- |
| HTTP client | `net/http.py` | rate limiting, retries with back-off, 418 and 429 handling, transport seam for tests |
| Raw store | `raw_store.py` | exclusive-create JSON files, sha256, rejects secret or signing parameters in stored request params |
| Binance collector | `binance/` | endpoint table, window planner, pagers; **(SPEC-003)** read-only key gate, symbol discovery, request budget, more endpoints |
| On-chain collector | `onchain/` | EVM balances, tokens, LP positions through JSON-RPC |
| EVM history collector | `evm/` **(SPEC-003)** | Etherscan V2 per chain and action, block-range bisection at the result cap |
| Solana collector | `solana/` **(SPEC-003)** | signatures then parsed transactions, resumable |
| Normalizers | `normalize/` | raw to typed rows; ledger legs with stable ids; coverage and issue rows |
| Tables | `tables.py` | row dataclass to Parquet schema, validation, atomic write, content hash |
| Snapshots | `snapshot.py` | holdings per run and the completeness rule |
| Metrics | `metrics/` | NAV, flows, income, idle capital, quality, warnings; **(SPEC-003)** activity, fills, costs, realised, matching |
| Dashboard | `dashboard/`, `model.py` | dashboard model and the offline single-file HTML renderer |

## 5. Time model

| Field | Meaning |
| --- | --- |
| `ts_event` | time asserted by the source (Binance milliseconds, block timestamp); `ts_source_field` names which source field it came from |
| `ts_ingested` | when the raw record was fetched; never used for ordering events |
| `fetched_ms`, window start and end | on the raw record: when it was fetched and which window it covers |
| `ts_snapshot` | the time of a holdings snapshot (the run) |

All timestamps are UTC milliseconds (`Datetime(ms, UTC)` in Parquet).

## 6. Idempotency and replay

- `ledger_id` is a hash of (source, natural key, leg index). The same raw record always yields the same ids. When several raw records produce the same id (overlapping windows, re-collection), the ledger keeps the one with the latest `ts_ingested`.
- A table file is rewritten whole and atomically (temporary file, then replace). The content hash is computed over sorted JSON lines, not Parquet bytes, so a rebuild with unchanged inputs is verifiably identical.
- Raw files are written with exclusive create; a collision is an error, not an overwrite.
- Replay: delete `normalized/` and `snapshots/` and run `build`; everything comes back from `raw/` and the normalizer version.

## 7. Completeness and data quality

- **Coverage rows** record every planned (source, endpoint, scope, window) with a status: OK, EMPTY, TRUNCATED, ERROR, UNSUPPORTED, SKIPPED, with row counts and errors. They are the basis of the Completeness panel.
- **Normalize issues** record anything a normalizer could not interpret, with severity and the raw reference.
- **Flags** on ledger rows: `UNPRICED`, `UNDECODED`, `INFERRED`, `SPAM`, `PARTIAL_HISTORY`, `UNMATCHED_INTERNAL`, `MANUAL_IMPORT`, `TZ_ASSUMED`.
- **Reconciliation** (SPEC-003 §9): Binance deposits and withdrawals against wallet-side matches; wallet native balance change against its native legs.

## 8. Security architecture

```mermaid
flowchart TB
  subgraph TRUST["Owner's machine (trust boundary)"]
    ENV[".env mode 600<br/>Binance key + secret,<br/>Etherscan key, provider key"]
    CFG["config.toml<br/>public addresses, no secrets"]
    TOOL[portfolio tool]
    DATA[("data root<br/>outside any git tree<br/>dirs 700, files 600")]
  end
  NET[(Internet:<br/>Binance, Etherscan,<br/>RPC providers)]
  ENV --> TOOL
  CFG --> TOOL
  TOOL -->|read-only signed GET,<br/>IP-restricted key| NET
  TOOL --> DATA
```

| Control | Mechanism |
| --- | --- |
| No write capability | Binance restrictions gate refuses a key with withdrawal or trading rights **(SPEC-003)**; the tool issues GET requests only |
| No private keys | wallets are public addresses; a config value that looks like a key or mnemonic aborts the run |
| Secrets out of data and logs | the logging layer redacts known secrets and addresses (`logutil.RedactingFilter`); the raw store refuses signing and key parameters; **(SPEC-003)** request URLs that carry a key are stored redacted and a canary test greps all outputs |
| Data root safety | the tool refuses a data root inside a git working tree |
| Masking | addresses masked in the dashboard by default |

## 9. Technology stack

| Concern | Choice | Reason |
| --- | --- | --- |
| Language | Python 3.11+ | research-first project; fast to change |
| Tables | Polars + PyArrow | typed columnar frames; Parquet read and write |
| Storage | JSON files (raw), Parquet files (normalized, snapshots) on local disk | simple, inspectable, portable; data volume is small (a person's activity) |
| Rendering | static HTML, inline CSS and JavaScript | offline requirement; one file to open or archive |
| Tests | pytest with fixtures, no network by default | reproducible; live tests behind a marker |

Technologies in the platform constitution that this slice does not use: QuestDB, Apache Iceberg, Redpanda, Rust, Kubernetes. They address market-data scale (millions of events per day). A person's transaction history is thousands to low millions of rows, so files are sufficient; the layers above map directly onto a warehouse if the volume or the number of users ever demands it.

### 9.1 Evolution path

| Trigger | Change | What stays the same |
| --- | --- | --- |
| History or query volume outgrows in-memory Parquet | DuckDB over the same Parquet files (and optionally dbt for the SQL-shaped derived tables) | raw store, ledger schema, normalizers |
| Several users or a service | the same Parquet moves to object storage; Iceberg tables for L2 and L3 | raw format, ids, provenance |
| Real-time needs | a stream (Redpanda) in front of the collectors | normalizers read raw events, as now |

## 10. Failure handling (summary)

Detail is in SPEC-003 §8. In short: an error in one source produces an `ERROR` or `UNSUPPORTED` coverage row and the run continues; a ban (HTTP 418) aborts Binance and marks the rest `SKIPPED`; an unreadable raw file is skipped with a log line and reported; derived tables never hide a gap, they state it.
