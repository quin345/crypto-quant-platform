# SPEC-001: Personal Portfolio History and Return / Opportunity-Cost Analytics

| Field | Value |
|---|---|
| Status | Approved (2026-12-06, Portfolio Owner) |
| Date | 2026-12-03 |
| Decider | Portfolio Owner (the user) |
| Consulted | Systems Architect (design review), Data Engineering (schema principles) |
| Supersedes | — |
| Related | ADR-001 §2.5 (non-goals), ADR-002 §2.2, §2.3, §2.6 (principles reused, not coupled), RESEARCH_GOVERNANCE §4 (honest research), LEARNING_ROADMAP |

> Binance endpoint limits, retention depths, explorer pricing and rate limits in this document were compiled from memory. Every item marked **UNVERIFIED** must be checked against current official documentation in Phase 0 before any code is written. Treat the Source Matrix (§5) as a checklist, not as a reference.

---

## 0. How to Read This

- §1-2: what this is, what it is not, and which beliefs are probably wrong.
- §3-4: how data flows and what the ledger looks like.
- §5: where the data comes from and what can go wrong per source.
- §6: the formulas.
- §7-8: how we know the numbers are right.
- §9: the order to build it in, plus the DeFi learning path.
- §10-11: open decisions and the alternatives we rejected.
- §12: glossary.

---

## 1. Objective, Owner, Scope

### 1.1 Objective

Produce a reproducible, reconciled daily ledger and valuation of the Portfolio Owner's Binance accounts and Binance Web3 Wallet addresses over up to five years, and from it measure return (TWR, XIRR) and opportunity cost against fixed benchmarks, with every gap and unknown labeled rather than guessed.

### 1.2 Roles

| Role | Held by | Responsibility |
|---|---|---|
| Portfolio Owner / Decider | The user | Approves scope, benchmarks, perimeters; owns API keys and address list; answers §10 |
| Data Steward | The user | Runs ingestion on own machine; reviews gap and reconciliation reports; authors manual adjustments with evidence |
| Implementer | Implementation agent | Builds modules per §3 and §9; never sees keys |
| Reviewer | Systems Architect role | Reviews spec changes, benchmark-map changes, and phase exit evidence |

### 1.3 Relationship to the platform (separation)

ADR-001 §2.5 lists on-chain/DEX strategies as a non-goal for Phase 1-2. This track is **not** an exception to that: it is a **separate, read-only measurement track** of the user's own historical activity. Consequences:

- No module in this track is platform infrastructure. Platform code must not import it, and it must not import platform code (one-way isolation; see §3.3).
- It reuses ADR-002 *principles* (raw-first, provenance, fixed-point decimals, explicit quality flags, never silently fix) but not ADR-002 *machinery* (no Iceberg, no Redpanda, no schema registry, no platform canonical event types). The personal ledger is a different schema with a different purpose.
- Findings from this track may inform the learning roadmap or later hypotheses, but any hypothesis must enter through ADR-003 / RESEARCH_GOVERNANCE like any other.

### 1.4 In scope

- Binance: spot, Funding wallet, USDⓈ-M futures, cross/isolated margin (if used), Simple Earn (flexible, locked), ETH staking / WBETH (if used), deposits, withdrawals, internal transfers, Convert, dust-to-BNB, Binance Pay, fiat buys (if used), trading fees, funding payments, current balances.
- Binance Web3 Wallet: on-chain history of user-listed public addresses on user-listed chains, from first transaction to present.
- Daily positions and valuation in USD, BTC, ETH, and one stablecoin numeraire.
- TWR, XIRR, benchmarks, opportunity cost, idle-capital cost, fee/gas drag, impermanent loss, reward decay; risk metrics reported separately.
- Gap reports and reconciliation reports.

### 1.5 Non-goals

- **Not tax software.** No jurisdiction-specific cost basis (FIFO/HIFO/share pooling), no tax forms. The analytics cost basis in §6.10 is average-cost for insight only. Tax-ready cost basis is a **possible later extension** (flagged, not designed here); the raw-first ledger keeps it possible.
- **Not trading.** No order placement, no strategy, no recommendations of what to buy. The API key has no trade or withdrawal permission.
- **Not live monitoring.** Batch runs on demand (daily at most). No alerts on prices or positions.
- **Not platform infrastructure** (§1.3).
- Not a general multi-user portfolio product; one owner, one machine.
- No NFT valuation (NFTs are recorded as ledger legs, valued as UNPRICED unless they are LP positions handled in §6.9).
- No COIN-M futures, options, P2P merchant activity, Launchpool/Megadrop, or sub-accounts **unless** the user confirms they were used (§10). Each added product is a scoped extension with its own source-matrix row.

---

## 2. Assumptions Challenged

| # | Assumption | Why it is probably wrong | Design consequence |
|---|---|---|---|
| A1 | "The Binance API can give me 5 years of everything." | Several endpoint families are believed to have short retention (futures trades possibly ~6 months, some transfer/earn/convert histories months not years; **UNVERIFIED**). Retired products (old Savings, BUSD conversions, delisted pairs) may have no API path at all. | Gap report is a first-class output. Manual app exports are a planned source, not an afterthought. Some gaps will be permanent and are reported as such. |
| A2 | "Summing the ledger will reproduce balances." | Rebasing tokens (aTokens, stETH) grow without transfer events; dust conversions, airdrops, auto-subscriptions, forced conversions, fee discounts, rounding and products with no history endpoint all break the sum. | Reconciliation by **checkpoints** (snapshot at t0 + ledger flows = snapshot at t1), not only origin-to-now. Breaks are surfaced in a breaks table; corrections are explicit, evidenced `adjustment` events. |
| A3 | "Advertised APY equals realized yield." | APR tiers and caps, rates changing daily, bonus APR paid in another token whose price decays, lockups, and gas all separate advertised from realized. | Realized yield computed from actual reward legs valued at receipt **and** at realization; advertised rate stored only as a comparison series. |
| A4 | "USD return is the right measure." | For someone who would otherwise hold BTC or ETH, USD return conflates market beta with decisions. The user's spending currency may also not be USD. | Every metric is computed in four numeraires (USD, BTC, ETH, stablecoin). Home currency is an open question (§10). |
| A5 | "Token prices at event time are always available." | Long-tail, delisted, newly launched, LP and receipt tokens and Uniswap v3 positions often have no reliable historical price. | Price source hierarchy with recorded provenance; anything not priced is `UNPRICED` and its share of NAV-at-risk is reported; no interpolation from unrelated assets. |
| A6 | "On-chain transactions can be decoded automatically." | Generic decoders cover major protocols; aggregator routes, proxies, bridges and new contracts often are not decoded. Address-poisoning spam inflates token lists. | Unknown semantics are `UNDECODED` legs (raw token movements still recorded, so balances still reconcile). Spam is `SPAM` and excluded from NAV. |
| A7 | "Internal transfers are obvious." | Whether a movement is a flow or an internal transfer depends on the **perimeter**: Binance→Web3 is external for the Binance perimeter but internal for the combined portfolio. | Perimeters are explicit (account, venue, portfolio). Flow classification is derived per perimeter, never stored as a single truth. |
| A8 | "TWR tells me how I did." | TWR removes the effect of the user's own timing of deposits; the user's actual wealth outcome is closer to XIRR. A big deposit before a crash makes TWR look better than the lived outcome. | Report both; report their difference as "timing effect". |
| A9 | "Hindsight opportunity cost is fair." | Choosing the benchmark after seeing results is benchmark shopping (analogous to un-logged trials, RESEARCH_GOVERNANCE §4.1). "Hold BTC" is not comparable risk for a stablecoin lending position. | Benchmark map fixed ex-ante per position class, versioned, every change logged. Risk metrics shown beside opportunity cost; no "risk-adjusted" claim without the risk numbers. |
| A10 | "Binance Web3 Wallet is a standard EOA on every chain." | It may be MPC-based (keyless) and multi-chain with different address formats (EVM vs Solana etc.); in-app swaps may route through aggregator/bridge contracts with embedded fees (**verify**). | Addresses and chains are user-declared config; embedded fees are estimated (flag `ESTIMATED`) by comparing input vs output value. |

---

## 3. Architecture

### 3.1 Data flow

```
 SOURCES                                 RAW STORE (L0, append-only)
 ┌───────────────────────────┐           ┌───────────────────────────────────┐
 │ Binance REST (read-only)  │──fetch──▶ │ raw/<source>/<endpoint>/<scope>/  │
 │ Binance manual exports    │──import─▶ │   <window>__<fetched_at>.json.gz  │
 │ Etherscan V2 / RPC / etc. │──fetch──▶ │   + .meta.json (params, status,   │
 │ Price & rate sources      │──fetch──▶ │     headers, sha256, client ver)  │
 └───────────────────────────┘           └───────────────────────────────────┘
          ▲  task planner + state (SQLite)              │ normalize (pure, versioned)
          │  cursors, windows, retries                  ▼
                                          ┌───────────────────────────────────┐
                                          │ LEDGER (L1, Parquet)              │
                                          │ one row per leg; provenance cols  │
                                          │ + coverage table (what was asked, │
                                          │   what was answered)              │
                                          └───────────────────────────────────┘
                                                        │ classify (perimeter, internal match,
                                                        │ decode, spam), reconcile
                                                        ▼
                                          ┌───────────────────────────────────┐
                                          │ DAILY POSITIONS (L2)              │
                                          │ date, account, asset, qty_eod     │
                                          └───────────────────────────────────┘
                                                        │ join prices (UTC close)
                                                        ▼
                                          ┌───────────────────────────────────┐
                                          │ VALUATION (L2)                    │
                                          │ value in USD, BTC, ETH, stable    │
                                          └───────────────────────────────────┘
                                                        │ flows per perimeter
                                                        ▼
                                          ┌───────────────────────────────────┐
                                          │ RETURNS: NAV, TWR, XIRR, drag     │
                                          └───────────────────────────────────┘
                                                        │ benchmark map (ex-ante)
                                                        ▼
                                          ┌───────────────────────────────────┐
                                          │ OPPORTUNITY COST, idle cost, IL   │
                                          └───────────────────────────────────┘
                                                        ▼
                                          ┌───────────────────────────────────┐
                                          │ REPORTS: gap, reconciliation,     │
                                          │ returns, OC, risk, run manifest   │
                                          └───────────────────────────────────┘
```

### 3.2 Directory layout (decision)

**Decision:** code (later) lives in this repo in an isolated directory; **all data, config with addresses, and secrets live outside the repo** under a data root set by environment variable.

```
/root/crypto-quant-platform/                 (repo: code + docs only)
  architecture/specs/SPEC-001-...md          (this file)
  tracks/personal-portfolio/                 (future code; no platform imports)
    pyproject.toml
    src/portfolio_history/
      sources/binance/  sources/evm/  sources/manual/  sources/prices/
      raw_store/  planner/  normalize/  classify/  positions/
      valuation/  returns/  benchmarks/  quality/  reports/
    tests/fixtures/                           (synthetic, hand-made only; never real data)
    config.example.toml                       (placeholders only)

$PORTFOLIO_DATA_ROOT  (default ~/portfolio-data, on the user's machine)
  config/portfolio.toml                       (addresses, chains, perimeters, benchmark map)
  .env                                        (BINANCE_API_KEY, BINANCE_API_SECRET, explorer keys)
  state/ingest.sqlite                         (task/cursor state)
  raw/  manual_imports/  ledger/  positions/  valuation/  prices/  reports/  runs/
```

Justification:

- Primary control is **location** (data never inside the working tree), not `.gitignore`. A forgotten ignore rule cannot leak a file that is not in the repo.
- Verified: the repo currently has **no `.gitignore`** (checked 2026-12-03). Phase 0 adds one anyway as defense in depth (`.env`, `*.parquet`, `*.json.gz`, `portfolio-data/`, `*.sqlite`) plus a pre-commit secret scanner (e.g. gitleaks). Changing repo files is an implementation task, not part of this spec.
- Public addresses are not secret but they are **private**: they link the user's identity to their wealth. They stay in the data root, never in the repo or in chat.
- Keeping code in this repo keeps the learning loop close to the platform docs. The alternative (separate repo) is cleaner isolation; acceptable if the user prefers. Isolation is enforced either way by an import-linter rule in Phase 0.
- Runs on the user's own machine only. The cloud sandbox is ephemeral and must never hold keys or real data.

### 3.3 Module boundaries

| Module | Input | Output | Must not |
|---|---|---|---|
| `planner` | config, coverage table | list of fetch tasks (endpoint, canonical params, window) | call the network |
| `sources/*` | task | raw bytes + meta to `raw_store` | parse semantics; log or store secrets/signatures |
| `raw_store` | bytes + meta | immutable files, content hash | overwrite or delete |
| `normalize` | raw files | ledger legs + coverage rows | call the network; read wall clock (determinism) |
| `classify` | ledger | perimeter flow class, internal-transfer matches, decode labels, spam flags | change quantities |
| `positions` | ledger | daily quantities per account/asset | price anything |
| `prices` | asset list, dates | price table with source + method | fill gaps by interpolation across >1 day without a flag |
| `valuation` | positions, prices | values in 4 numeraires, `UNPRICED` flags | drop unpriced rows |
| `returns` | valuation, flows | NAV series, TWR, XIRR, drag | treat internal transfers as flows |
| `benchmarks` | prices, rate series, benchmark map | counterfactual NAV paths | choose benchmarks dynamically |
| `quality` | all layers | gap report, reconciliation breaks, check results | auto-correct |
| `reports` | all outputs | markdown + Parquet reports, run manifest | compute new numbers |

### 3.4 Idempotent, resumable ingestion

1. **Task identity.** `task_id = sha256(source, endpoint, canonical_params_without_auth, window_start, window_end)`. Signature, `timestamp`, `recvWindow` and API key are stripped from stored params.
2. **State.** SQLite table `tasks(task_id, status ∈ {pending, done, done_empty, error, beyond_retention, unsupported}, attempts, last_error, raw_ref, response_sha256, fetched_at)`. A run processes `pending` and retryable `error` tasks only; killing the process at any point loses at most one in-flight request.
3. **Closed vs open windows.** A window whose end is older than a safety lag (48 h; on-chain: older than finality depth) is *closed*: fetched once, re-fetched only on explicit request. Open windows are re-fetched every run; each fetch is a new raw file (append-only) and normalization deduplicates by natural key.
4. **Windowing.** Window size per endpoint from the source matrix (§5). If a page returns exactly the page limit, the window is **bisected** until each sub-window is under the limit, or paginated by `fromId` where the endpoint supports it. Same for explorers (block-range bisection under the per-query cap).
5. **Empty is not missing.** A successful empty response is `done_empty` and counts as coverage. Errors, retention refusals and skipped windows are gaps (§7.3).
6. **Rate limits.** Client-side token bucket per endpoint family sized below documented limits; read usage headers (Binance `X-MBX-USED-WEIGHT-*`, **verify names**); on HTTP 429 honour `Retry-After` and back off exponentially with jitter; on HTTP 418 (IP ban, **verify**) stop the whole run and report. On timestamp errors (Binance code -1021, **verify**) resync with server time. 5xx: retry with backoff, max N attempts, then `error`.
7. **Deterministic normalization.** Normalizer is a pure function of raw files + normalizer version. Outputs are sorted by a stable key; `ledger_id` is a hash of natural keys, not a row counter. Determinism is tested by content hash of sorted rows (not file bytes, because Parquet writers embed metadata).
8. **Run manifest.** Every run writes `runs/<run_id>.json`: code commit, normalizer version, config hash (addresses redacted to hashes), set-hash of raw files used, price snapshot hash, output content hashes, counts of breaks/gaps/unpriced/undecoded.

---

## 4. Ledger Schema

### 4.1 Design choice: one row per leg

Each economic event produces one or more **legs**, each a signed quantity of one asset in one account. Legs of one event share `event_group_id`. Fees are their own legs (`leg_role = fee`), not a column on the trade row. Reason: per-asset balances are then a plain sum of `quantity`, and fees cannot be double-counted or forgotten. The agreed "fee" field is satisfied by fee legs; a convenience view `ledger_events_wide` pivots fee onto the parent event for reading.

### 4.2 Fields

| Field | Type | Notes |
|---|---|---|
| `ledger_id` | string | sha256 of (source, natural key, leg index). Stable across re-runs. |
| `event_group_id` | string | Groups legs of one economic event (trade, transfer pair, LP add). |
| `ts_event` | timestamp[ms, UTC] | Time asserted by source (Binance ms; chain block timestamp). |
| `ts_source_field` | string | Which source field gave `ts_event` (e.g. `time`, `insertTime`, `blockTimestamp`). ADR-002 §2.3 principle: know which time you have. |
| `block_number` | int64, nullable | On-chain only. |
| `ts_ingested` | timestamp[ms, UTC] | From raw meta `fetched_at`; not used for ordering. |
| `venue` | enum | `binance`, `web3`. |
| `chain` | string, nullable | `ethereum`, `bsc`, `arbitrum`, `base`, `solana`, … ; null for Binance internal. |
| `account` | string | Location: `binance:spot`, `binance:funding`, `binance:usdm`, `binance:margin_cross`, `binance:margin_iso:<SYMBOL>`, `binance:earn_flex`, `binance:earn_locked`, `web3:<chain>:<addr_hash>`, `external` (counterparty outside every perimeter). |
| `asset_id` | string | Canonical id, e.g. `BTC`, `USDT`, `evm:56:0x…` for tokens without a canonical symbol mapping; perp contracts `binance:usdm:BTCUSDT-PERP`. |
| `asset_raw` | string | Symbol/contract as the source gave it. |
| `asset_kind` | enum | `token`, `fiat`, `perp_contract`, `receipt_token`, `lp_token`, `nft_position`, `debt`. Drives valuation rule. |
| `quantity` | decimal(38,18) | Signed (+ in, − out). Parsed from source strings; never via float. |
| `quantity_raw` | string, nullable | On-chain integer amount as string + `decimals` int; preserves exactness. |
| `event_type` | enum | Agreed core: `trade`, `transfer`, `fee`, `reward`, `swap`, `deposit`, `withdrawal`, `interest`, `funding`. Extensions required for correctness: `position_change` (subscribe/redeem/stake/LP/supply, i.e. asset changes location or form), `borrow`, `repay`, `realized_pnl`, `liquidation`, `adjustment` (manual, evidenced), `unknown`. |
| `event_subtype` | string | e.g. `spot`, `convert`, `dust`, `pay_sent`, `earn_subscribe`, `lp_add`, `aave_supply`, `gas`, `airdrop`, `rebase_inferred`. |
| `leg_role` | enum | `principal`, `counter`, `fee`, `reward`, `funding`, `pnl`, `receipt`. |
| `order_id` / `trade_id` / `tx_hash` | string, nullable | Natural keys. `tx_hash` also on Binance deposits/withdrawals (`txId`) for cross-venue matching. |
| `counterparty` | string, nullable | Protocol/contract label or `binance` / `unknown`. |
| `price_hint` | decimal, nullable | Execution price if the source gave one (trades, convert). Valuation uses the price table; hint is for slippage and checks. |
| `source` | string | `binance_api`, `binance_export`, `etherscan_v2`, `rpc`, `moralis`, … |
| `source_endpoint` | string | e.g. `GET /api/v3/myTrades`. |
| `raw_ref` | string | Raw file path relative to data root + record pointer (JSON pointer or row index). |
| `raw_sha256` | string | Hash of the raw file. |
| `normalizer_version` | string | Semver of normalizer. |
| `flags` | list<string> | `UNPRICED` (set at valuation), `UNDECODED`, `INFERRED`, `ESTIMATED`, `MANUAL_IMPORT`, `SPAM`, `PARTIAL_HISTORY`, `UNMATCHED_INTERNAL`, `TZ_ASSUMED`. |
| `note` | string, nullable | Human note, mandatory for `adjustment`. |

Derived (not stored in ledger, computed per perimeter in `classify`): `flow_class ∈ {external_in, external_out, internal, performance}`, `internal_match_id`.

### 4.3 Event modeling examples

Legend: `account: ±qty asset (role)`.

| Event | Legs | Notes |
|---|---|---|
| Spot trade: buy 0.01 BTC for 600 USDT, fee 0.0005 BNB | spot: +0.01 BTC (principal); spot: −600 USDT (counter); spot: −0.0005 BNB (fee) | One `trade` group. Fee asset as reported. |
| USDⓈ-M futures trade: open long 0.1 BTCUSDT | usdm: +0.1 BTCUSDT-PERP (principal); usdm: −commission USDT (fee) | Contract quantity, not BTC. No USDT moves on open. Valued via mark-to-market (§6.1). |
| Futures close with realized PnL | usdm: −0.1 BTCUSDT-PERP; usdm: +/−PnL USDT (`realized_pnl`, pnl); usdm: −commission (fee) | Realized PnL from income endpoint is the authority for wallet balance. |
| Funding payment | usdm: ±x USDT (`funding`, funding) | Single leg; it is performance, not a flow. |
| Transfer spot → USDⓈ-M | spot: −100 USDT; usdm: +100 USDT (`transfer`) | Sums to zero per asset. `internal` in every perimeter containing both accounts. Never a return. |
| Binance deposit (from outside) | external: −x; spot: +x (`deposit`) | `tx_hash` from `txId`. If `tx_hash` matches a Web3 outgoing tx → `internal` at portfolio perimeter. |
| Binance withdrawal with fee | spot: −x (principal); spot: −f (fee); external or web3:…: +x | Withdrawal fee is a fee leg, so fee drag includes it. |
| Earn flexible subscribe / redeem | spot: −x USDT; earn_flex: +x USDT (`position_change`, earn_subscribe) and reverse | Same asset, different location. Not a flow, not a return. |
| Earn interest | earn_flex (or spot, per source): +i USDT (`interest`, reward) | Bonus tokens: separate `reward` leg in that token. |
| Convert | spot: +a X; spot: −b Y (`trade`, convert) | No explicit fee; implicit spread estimated vs market mid → separate analytics field flagged `ESTIMATED`, not a ledger leg. |
| Dust to BNB | spot: −dust each asset; spot: +BNB; spot: −BNB fee | One group per conversion batch. |
| Binance Pay sent / received | spot or funding: −x; external: +x (`withdrawal`, pay_sent) and reverse | External unless the counterparty is declared as own. |
| On-chain swap (DEX/aggregator) | web3:…: −a X; +b Y (`swap`); −gas native (`fee`, gas) | If router unknown but token deltas clear: `swap` + `UNDECODED` subtype. |
| LP add (v2-style) | web3: −A; −B; +LP token (`position_change`, lp_add, receipt); −gas | LP token `asset_kind = lp_token`. |
| LP add (v3-style) | web3: −A; −B; +1 NFT position id (`nft_position`); −gas | Value requires position math (§6.9) or is `UNPRICED`. |
| LP remove + fee collect | web3: −LP; +A; +B (lp_remove); +fees A/B (`reward`, lp_fee); −gas | Fees separated from principal when the protocol event allows; otherwise `ESTIMATED`. |
| Lending supply (Aave) | web3: −USDC; +aUSDC (`position_change`, aave_supply, receipt); −gas | aUSDC rebases: growth appears with no event → daily `interest` legs `INFERRED` from balance snapshots (archive RPC). |
| Lending withdraw | web3: −aUSDC; +USDC; −gas | Difference over supply = accrued interest already inferred. |
| Borrow / repay | web3: +X (`borrow`); debt account: −X (`debt`) and reverse | Debt is a negative-value position in NAV. |
| Staking (LST, e.g. ETH→stETH/WBETH) | −ETH; +LST (`position_change`, stake, receipt); −gas | Rebasing LST → inferred `reward`; value-accruing LST → no extra legs, price captures yield. |
| Native staking reward claim | +reward token (`reward`, claim); −gas | Reward valued at receipt (§6.10). |
| Gas on failed tx | web3: −gas native (`fee`, gas) only | Real cost; must appear. |
| Spam / poisoning token received | +x SPAM (`unknown`) flags `SPAM` | Recorded for balance reconciliation, excluded from NAV. |
| Manual correction | ±x (`adjustment`) with `note`, evidence path | Only author: Data Steward. Counted in reports as "unexplained residual". |

---

## 5. Source Matrix

Legend: Depth/limits **U** = UNVERIFIED (from memory), **V** = verified against docs (none yet; Phase 0 converts U→V or corrects). All Binance endpoints: HMAC-signed, read-only key, IP-restricted.

### 5.1 Binance

| Endpoint family (believed path) | Gives | Window / pagination (U) | Retention / depth (U) | Main failure modes |
|---|---|---|---|---|
| Spot trades `GET /api/v3/myTrades`, orders `GET /api/v3/allOrders` | Fills with price, qty, commission, commissionAsset | Per **symbol**; start/end window ≤ 24 h; `fromId` paging; limit 1000 | Believed long (years) but **verify** | Must enumerate symbols; delisted symbols absent from `exchangeInfo`; very high request count for 5y × N symbols (use `fromId` from 0 per symbol instead of time windows) |
| Exchange info `GET /api/v3/exchangeInfo` | Current symbols | n/a | Current only | Delisted pairs missing → candidate symbols must also be derived from assets ever seen (deposits, balances, dust, exports) × common quotes |
| Deposits `GET /sapi/v1/capital/deposit/hisrec` | Deposits incl. `txId`, network | Window ≤ 90 days | Unknown floor; **verify** | Internal (Binance-to-Binance) transfers may lack `txId` |
| Withdrawals `GET /sapi/v1/capital/withdraw/history` | Withdrawals incl. fee, `txId` | Window ≤ 90 days | **verify** | Fee field semantics per network |
| Universal transfer `GET /sapi/v1/asset/transfer` | Wallet-to-wallet moves, per `type` (e.g. MAIN_UMFUTURE, MAIN_FUNDING) | Per type; time window and paging | Possibly ~6 months **verify** | Many `type` values to enumerate; older transfers may be invisible → reconstruct from futures `TRANSFER` income and checkpoints |
| Funding wallet `POST /sapi/v1/asset/get-funding-asset`, all wallets `GET /sapi/v1/asset/wallet/balance` | Current balances | n/a | Current | Reconciliation endpoint only |
| Spot balances `GET /api/v3/account` | Current spot balances incl. locked | n/a | Current | — |
| Daily account snapshot `GET /sapi/v1/accountSnapshot` | Daily balances SPOT/MARGIN/FUTURES | 7–30 days per call | Last ~30 days only **verify** | Key checkpoint for slice-1 reconciliation (§9); may be deprecated **verify** |
| Dust log `GET /sapi/v1/asset/dribblet` | Dust→BNB conversions | Limited records **verify** | Possibly cut-off date **verify** | Older dust missing → checkpoint break |
| Asset dividend `GET /sapi/v1/asset/assetDividend` | Airdrops, distributions, some earn payouts | Window and limit **verify** | **verify** | Mixed semantics; subtype from `enInfo` text (fragile) |
| Convert `GET /sapi/v1/convert/tradeFlow` | Convert trades | Window ≤ 30 days **verify** | **verify** | Implicit spread only |
| Pay `GET /sapi/v1/pay/transactions` | Pay sent/received | **verify** | Possibly recent only **verify** | Counterparty identity |
| Fiat `GET /sapi/v1/fiat/orders`, `/fiat/payments` | Card/bank buys and fiat deposits | **verify** | **verify** | Fiat currency valuation |
| Simple Earn flexible/locked history (`/sapi/v1/simple-earn/{flexible,locked}/history/{subscriptionRecord,redemptionRecord,rewardsRecord}`) | Subscriptions, redemptions, rewards | Window ≤ ~3 months **verify** | Possibly months, not years **verify** | Pre-2023 "Savings"/lending products had different, possibly retired endpoints → manual export |
| Flexible rate history `/sapi/v1/simple-earn/flexible/history/rateHistory` | Daily APR per product | **verify** | **verify** | Needed for idle-cost benchmark; if short, fall back to T-bill with flag |
| ETH staking / WBETH history `/sapi/v1/eth-staking/...` | Stake, redeem, rewards, WBETH rate | **verify** | **verify** | Only if used |
| USDⓈ-M trades `GET /fapi/v1/userTrades` | Futures fills, commission, realizedPnl | Per symbol; window ≤ 7 days | Possibly last ~6 months only **verify** | Older trades absent → use async export below |
| USDⓈ-M income `GET /fapi/v1/income` | REALIZED_PNL, FUNDING_FEE, COMMISSION, TRANSFER, INSURANCE_CLEAR, … | Window ≤ 7 days **verify**; limit 1000 | Possibly ~3 months via this path **verify** | Primary source for futures wallet balance; gaps break futures reconciliation |
| USDⓈ-M async downloads (`/fapi/v1/income/asyn`, `/fapi/v1/trade/asyn`, `/fapi/v1/order/asyn`) | Bulk history files via download id | ≤ 1 year per request **verify** | Possibly longer than sync endpoints **verify** | Async polling; links expire; file format differs from sync endpoint |
| USDⓈ-M account/positions `GET /fapi/v2/account`, `/fapi/v2/positionRisk` (v3 may exist) | Current wallet balance, positions | n/a | Current | Reconciliation |
| Mark price klines `GET /fapi/v1/markPriceKlines` | Daily mark price | Public | Long | Needed for perp mark-to-market |
| Margin trades `GET /sapi/v1/margin/myTrades` | Margin fills (cross / isolated) | Per symbol; window **verify** | Possibly ~6 months **verify** | Only if used |
| Margin borrow/repay `GET /sapi/v1/margin/borrow-repay`, interest `GET /sapi/v1/margin/interestHistory` | Loans, repayments, interest | **verify** | Possibly ~6 months **verify** | Debt positions |
| Spot klines `GET /api/v3/klines` (public) | Daily OHLC for listed pairs | limit 1000/call | Years | Primary price source for CEX-listed assets |
| **Manual exports** (website: Transaction History / statements; Order/Trade history exports) | CSV/XLSX of all wallet movements | Per export period cap **verify** (believed ≤ 1 year per request) | Account lifetime **verify** | Timezone chosen at export time (must record; `TZ_ASSUMED` otherwise); no stable IDs → fuzzy dedup with API rows; column changes |

Rate limits (U): spot IP weight budget per minute (e.g. 6000/min **verify**), `sapi` endpoints may have per-UID limits; futures separate budget. Planner must size requests from the verified numbers.

### 5.2 Web3 and reference data

| Source | Gives | Limits (U) | Auth / cost (U) | Tradeoffs / failure modes |
|---|---|---|---|---|
| Etherscan V2 multichain API (`chainid` param) | Normal txs, internal txs, ERC-20/721/1155 transfers, receipts, logs per address | Result cap per query (≈10k) → block-range bisection; ~5 req/s free **verify** | One key for many EVM chains; some chains possibly moved to paid tiers in 2025 (e.g. BSC/Base) **verify** | Best default for EVM raw history; no semantic decoding; no historical balances on free tier **verify** |
| Archive RPC (Alchemy/QuickNode/Infura/public) | `eth_getBalance` / `balanceOf` at historical block; receipts; logs | Provider quotas | Free tiers often include archive **verify** | Ground truth for checkpoints and rebasing tokens; not a history index |
| Solana RPC / Helius / Solscan API | Signatures by address, parsed txs | Paging by signature | Free tiers **verify** | Different model (token accounts, ATAs); separate normalizer; only if user uses Solana |
| Moralis (Wallet API) | Decoded wallet history, DeFi positions, prices | Compute-unit quota | Free tier limited **verify** | Faster decoding; vendor black box; must still keep raw responses; good cross-check |
| Covalent / GoldRush | Multichain txs, historical balances, decoded logs | Credits | Paid beyond trial **verify** | Historical balances useful for checkpoints; vendor dependency |
| DeFiLlama prices (`coins.llama.fi`) | Historical token prices by chain:contract | Batch requests | Free **verify** | Coverage good for majors, weak for long tail; record `confidence` field if provided |
| DeFiLlama yields (`yields.llama.fi`) | Pool APY/TVL history (Aave, LPs) | — | Free (some endpoints Pro) **verify** | Advertised APY history for comparison, not realized yield |
| Dune | SQL over decoded on-chain tables | Credits for API execution | Free tier limited **verify** | Excellent for decoding specific protocols; queries must be saved as versioned SQL; results stored raw like any other source |
| CoinGecko | Historical prices incl. delisted coins | Free tier may limit history depth (≈1 year) **verify** | Free / paid | Fallback for CEX-delisted assets |
| FRED `DTB3` (3-month T-bill) | Daily T-bill rate | — | Free (CSV or keyed API) | Risk-free reference; not accessible to every user; labeled as reference only |
| Aave rates (subgraph or DeFiLlama) | Historical supply APY per chain/asset | — | Free **verify** | On-chain stablecoin benchmark |

Default EVM stack (recommendation): Etherscan V2 for raw history + archive RPC for checkpoints + DeFiLlama for prices/yields; Moralis or Dune only for protocols the user actually used and only after raw-history reconciliation passes.

---

## 6. Methodology

### 6.1 Conventions

- **Day:** UTC calendar day `D` = [D 00:00:00.000, D+1 00:00:00.000).
- **Positions:** end of day `D` = sum of all legs with `ts_event < D+1 00:00 UTC`.
- **Prices:** UTC close of `D` (Binance 1d kline close; DeFiLlama price at D+1 00:00 with nearest-sample tolerance ≤ 1 h, else flagged). Source priority: Binance spot vs USDT (converted to USD via USDT/USD) > CoinGecko > DeFiLlama by contract > DEX-derived (flag `ESTIMATED`). Stablecoins are **priced at market**, never assumed 1.0.
- **Perp contracts:** value = `q × (mark_close − avg_entry)` (unrealized PnL); collateral is valued separately as tokens in `binance:usdm`. Cross-check: futures wallet balance + unrealized PnL vs reported margin balance.
- **Debt:** negative value.
- **External flows at start of day** (available to earn that day's return). Sensitivity: also compute with end-of-day flows; report the TWR difference. If it exceeds 0.5 pp over any year, report both prominently.
- **Internal transfers** (within the perimeter) are neither flows nor returns; unmatched candidates are `UNMATCHED_INTERNAL` and block the day's return from being marked clean.
- **Perimeters:** `account`, `venue` (Binance; Web3), `portfolio` (both). Flows are computed per perimeter.
- **Stablecoin numeraire:** USDT (Binance-centric), with USDC as sensitivity. Depeg flag when `|P − 1| > 0.5%` on a day's close; depeg days listed in risk report. NAV in stablecoin numeraire = NAV_USD / P_USDT.
- **Annualization:** 365 days (crypto trades every day).

### 6.2 Daily NAV

```
NAV_D (USD) = Σ_{account, asset} q_{a,D} × P_{a,D}           over priced rows
NAV_D (k)   = NAV_D (USD) / P_{k,D}       for k ∈ {BTC, ETH, USDT}
Unpriced share: U_D = count and last-known value of UNPRICED positions (reported, not added)
```

### 6.3 External flows

```
F_D = Σ flows with flow_class ∈ {external_in (+), external_out (−)} on day D, valued at P_{·,D}
```
Fees, gas, funding, interest, rewards, PnL are **not** flows: they change NAV and are performance.

### 6.4 Time-weighted return (TWR)

Daily return (flows at start of day):
```
r_D = (NAV_D − NAV_{D−1} − F_D) / (NAV_{D−1} + F_D)
```
If the denominator is below a floor (default 25 USD equivalent) the day is excluded from chain-linking and flagged `LOW_BASE`.

Chain-linked over period [S, E]:
```
TWR = Π_{D=S..E} (1 + r_D) − 1
TWR_annualized = (1 + TWR)^(365 / days) − 1      (only reported if days ≥ 365)
```
Computed per numeraire by using `NAV(k)` and `F(k)` (flows converted at their day's price).

### 6.5 Money-weighted return (XIRR)

Cash flows from the investor's perspective: deposits negative, withdrawals positive, plus terminal value `+NAV_E` (and initial `−NAV_S` if the period does not start at inception).
```
Σ_i CF_i / (1 + x)^((t_i − t_0) / 365) = 0      solve for x
```
Solver: bracketed root finding (Brent) over [−0.99, 10]. If no sign change or multiple roots: report `XIRR_UNDEFINED`, do not report a number.
Timing effect = XIRR − TWR_annualized (same period, same numeraire).

### 6.6 Benchmarks (counterfactual portfolios)

Each benchmark `B` receives **the same external flows on the same days** and holds `B` (or accrues `B`'s yield):
```
NAV^B_D = (NAV^B_{D−1} + F_D) × (1 + r^B_D)
r^B_D   = P_{B,D}/P_{B,D−1} − 1          (hold BTC / hold ETH)
r^B_D   = (1 + y_D)^(1/365) − 1          (yield benchmarks; y_D = annual rate on D)
```
Yield benchmarks: Binance Simple Earn flexible rate (same asset), Aave v3 supply rate (same chain, same asset), 3-month T-bill (reference only).

**Benchmark map (ex-ante, versioned in config):**

| Position class | Primary benchmark | Secondary |
|---|---|---|
| Whole portfolio | Hold BTC | Hold ETH, 50/50 BTC/ETH, stablecoin yield |
| Stablecoins idle / in Earn / lending / stable-stable LP | Binance flexible rate (CEX) or Aave supply (on-chain) for same coin | T-bill |
| ETH staking / LSTs | Hold ETH | — |
| Volatile LP | HODL of the deposited tokens (IL benchmark) | Hold ETH |
| Altcoin spot positions | Hold BTC | — (risk not comparable: report vol ratio) |
| Futures margin capital | Stablecoin yield on margin | Directional exposure reported separately |

Changing the map creates a new map version; reports show which version they used.

### 6.7 Opportunity cost

Portfolio, per period, in percent and in money:
```
OC_% = TWR^B − TWR                  (decision quality, flow-neutral)
OC_$ = NAV^B_E − NAV_E              (wealth difference, same flows)
```
Per position `p` with capital path `K_{p,D}` (value deployed at end of D−1) and realized+unrealized PnL `PnL_p` net of fees, gas and rewards:
```
BenchPnL_p = Σ_{D∈life(p)} K_{p,D−1} × r^{B(p)}_D
OC_p       = BenchPnL_p − PnL_p
capital_days_p = Σ_D K_{p,D−1}
```
Positive OC = the benchmark would have earned more. Always shown with actual and benchmark volatility and max drawdown over the same days. Optional risk-scaled benchmark: `r^B_scaled = r_f + (σ_p / σ_B)(r^B − r_f)`, labeled as a model, not a fact.

### 6.8 Idle-capital cost

```
IdleCost = Σ_D Σ_{a ∈ stable/fiat} idle_{a,D} × P_{a,D} × y_{a,D} / 365
```
- `idle` = stablecoin/fiat balances in non-yielding locations (`binance:spot`, `binance:funding`, plain on-chain wallet balances). Futures wallet balance is excluded in the first version (margin requirement unknown), flagged.
- `y` = Binance flexible rate for the same coin (CEX idle) or Aave supply rate on the same chain (on-chain idle): same venue / same type of counterparty risk, so the comparison is near comparable risk. Fallback T-bill, flagged `BENCHMARK_FALLBACK`.
- Volatile assets sitting unused carry no idle cost relative to holding them (they *are* the hold); they are covered by §6.7.

### 6.9 Impermanent loss and LP decomposition

Theoretical, 50/50 constant-product pool, price ratio change `k = (P_A/P_B)_exit / (P_A/P_B)_entry`:
```
IL(k) = 2·√k / (1 + k) − 1        (≤ 0)
```
Empirical (used for reporting; works for any pool type incl. concentrated liquidity):
```
V_HODL = value at exit prices of the tokens originally deposited
V_LP   = value at exit prices of the tokens withdrawn (principal only)
IL_emp = V_LP − V_HODL
LP_net_vs_HODL = IL_emp + fees_collected + rewards (valued at receipt) − gas − reward_decay
```
Open v3 positions: requires position math from pool state at the valuation block; until implemented the position is `UNPRICED`.

### 6.10 Realized vs unrealized (analytics basis, not tax)

Average cost per (perimeter, asset) in each numeraire:
```
on acquisition:  cost += qty × P_D ;  units += qty
on disposal:     realized = qty × (P_D − cost/units) ;  cost −= qty × cost/units ;  units −= qty
unrealized_D = units × (P_D − cost/units)
```
Internal transfers move units and cost without realizing. Rewards enter at receipt value (that value is the reward income).

**Reward-token decay:** `decay = Σ rewards × (P_receipt − P_realization)`, where realization is sale/swap date or period end. Reported per reward token. Realized yield = `(reward value at realization) / capital_days × 365`.

### 6.11 Fee, gas and slippage drag

```
FeeDrag_period = Σ (fee legs + gas legs) valued at event-day price
FeeDrag_%      = FeeDrag / average NAV over period
Gross TWR      = TWR recomputed with fee and gas legs added back to NAV
Drag_TWR       = Gross TWR − Net TWR
Slippage (trades with price_hint) = Σ qty × (price_hint − P_ref) × side, P_ref = 1m kline mid if available else daily close (flag ESTIMATED)
Convert implicit spread = same formula vs market at convert time (ESTIMATED)
```

### 6.12 Risk metrics (reported separately, never netted into return)

Daily-return volatility (annualized `σ√365`), max drawdown of TWR index, max drawdown in each numeraire, stablecoin depeg exposure (value held on depeg days), concentration by counterparty (`binance`, each protocol contract), lockup exposure (value in locked products / unbonding), smart-contract exposure (value per protocol). These are descriptive tags, not scores.

---

## 7. Data Quality and Reconciliation

### 7.1 Checks

| # | Check | Layer | Tolerance / rule | On failure |
|---|---|---|---|---|
| Q1 | Raw meta complete (params, status, sha256, fetched_at); no auth material in meta | raw | exact | Run fails |
| Q2 | Every planned task has terminal status | planner | 100% | Gap rows emitted |
| Q3 | Schema conformance of each raw record | normalize | exact | Record quarantined; counted; never dropped silently |
| Q4 | Decimal parse exactness (string → decimal round-trip) | normalize | exact | Row flagged, run fails in strict mode |
| Q5 | Duplicate natural keys across sources (API vs export) | normalize | 0 unexplained | Keep API row, link export row as duplicate; fuzzy matches flagged |
| Q6 | Transfer groups net to zero per asset | classify | exact (± fee legs explicitly roled) | `UNMATCHED_INTERNAL` |
| Q7 | Cross-venue match: Binance deposit/withdrawal `txId` ↔ on-chain tx | classify | amount within network fee | Flag, list in report |
| Q8 | Ledger vs balance checkpoint (§7.2) | quality | see §7.2 | Break row |
| Q9 | Price coverage | valuation | report `UNPRICED` value share; target < 1% of NAV on 95% of days | Days marked `INCOMPLETE` |
| Q10 | Price sanity: day-over-day move > 50% for top-50 assets, or source disagreement > 2% | prices | — | Flag; second source required |
| Q11 | Stablecoin depeg | prices | `|P−1| > 0.5%` | Flag day |
| Q12 | Determinism: normalize twice → identical sorted-row content hash | all | exact | Run fails |
| Q13 | Futures: Σ income legs vs reported wallet balance | quality | as §7.2 | Break row |
| Q14 | Timezone of manual exports declared | import | must be declared | Rows `TZ_ASSUMED`, excluded from clean status |

### 7.2 Reconciliation

Checkpoint equation for each (account, asset):
```
balance(t1) − balance(t0) = Σ legs with t0 ≤ ts_event < t1
```
Checkpoints: current balances (all accounts), Binance daily snapshots (if available, last ~30 days), manual statements with balances, on-chain `balanceOf`/`eth_getBalance` at chosen historical blocks (monthly ends) via archive RPC.

Tolerance per (account, asset):
- `PASS` if `|diff| ≤ max(1e-8, 10 × asset smallest unit)`.
- `WARN_DUST` if value of `|diff|` ≤ 1 USD.
- `FAIL` otherwise.

Breaks are written to `reconciliation_breaks` (account, asset, t0, t1, expected, actual, diff, diff_usd, suspected cause, status ∈ {open, explained, adjusted}). Never auto-plugged. An `adjustment` event may be added only by the Data Steward with note and evidence; reports show "unexplained residual" = Σ adjustments + open breaks, in USD, per period.

### 7.3 Gap report format

One row per gap, Parquet + rendered markdown:

| source | endpoint | scope_key | horizon_start | horizon_end | gap_start | gap_end | reason | last_attempt | remediation |
|---|---|---|---|---|---|---|---|---|---|
| binance_api | GET /fapi/v1/userTrades | BTCUSDT | 2021-12-01 | 2026-12-03 | 2021-12-01 | 2026-06-01 | BEYOND_RETENTION | 2026-12-04T10:00Z | async export or manual export |

`reason ∈ {NOT_FETCHED, ERROR, BEYOND_RETENTION, UNSUPPORTED, MANUAL_PENDING, PRODUCT_UNKNOWN}`. Horizon = [account/address first activity or user-declared start, run time]. Covered = union of `done` and `done_empty` windows. Every (source, endpoint, scope_key) in the plan appears in the report, even with zero gaps (row with `gap_start = null`), so absence of a row is itself an error.

### 7.4 Unknowns are labeled, not guessed

| Label | Meaning | Effect |
|---|---|---|
| `UNPRICED` | No acceptable price for that asset/day | Excluded from NAV; listed with quantity; NAV day `INCOMPLETE` if share material |
| `UNDECODED` | Token movements known, semantics unknown | Balances still correct; event-type metrics (yield, IL) exclude it |
| `INFERRED` | Leg derived from balance deltas (rebases) | Included; shown separately |
| `ESTIMATED` | Value from a model (implicit spread, DEX-derived price) | Included with flag; sensitivity reported |
| `PARTIAL_HISTORY` | Source known to be truncated for this scope | Downstream metrics for the period labeled partial |
| `SPAM` | Unsolicited/poisoning token | Excluded from NAV |

---

## 8. Failure Modes, Monitoring, Acceptance

### 8.1 Failure modes

| # | Failure mode | Detection | Mitigation |
|---|---|---|---|
| F1 | API key leaked (repo, chat, logs) | Pre-commit secret scan; grep of raw meta and logs for key prefix in tests | Keys only from env/.env in data root; meta strips auth; read-only + IP restriction limits damage; rotate on suspicion |
| F2 | Retention shorter than assumed → silent history truncation | Gap report `BEYOND_RETENTION`; first-activity date earlier than earliest record | Async exports, manual exports; mark `PARTIAL_HISTORY` |
| F3 | Missed symbols (delisted pairs) → missing trades | Spot reconciliation break on an asset; asset seen in deposits/dust but no trades | Candidate symbol derivation; manual trade-history export |
| F4 | Window/page truncation (exactly `limit` rows returned) | Planner check `rows == limit` | Bisection; test with synthetic fixture |
| F5 | Rate-limit ban (418) | HTTP status; weight headers | Token bucket under verified limits; stop-the-run on 418 |
| F6 | Double counting from API + export overlap | Q5 duplicate check; reconciliation shows excess | Natural-key dedup, fuzzy match flagged for review |
| F7 | Timezone error in manual exports | Q14; systematic 1-day offset in cross-check vs API rows | Mandatory declared TZ per import; overlap test against API window |
| F8 | Internal transfer counted as flow or return | Q6, Q7; TWR spike on transfer days | Perimeter-based classification; unmatched blocks clean status |
| F9 | Rebasing tokens make on-chain ledger not sum to balances | Q8 on aTokens/stETH | `INFERRED` interest legs from archive balances |
| F10 | Wrong or missing historical prices distort NAV/TWR | Q9, Q10, source disagreement | Price hierarchy, `UNPRICED` instead of guess, second source for big moves |
| F11 | Stablecoin treated as 1.0 hides depeg loss | Q11 | Market pricing always |
| F12 | Benchmark shopping / hindsight bias | Benchmark map version change log | Ex-ante map; reviewer sign-off on changes |
| F13 | Spam/poisoning tokens inflate NAV | Unknown token with no liquidity, unsolicited | `SPAM` flag, excluded; never interact with them |
| F14 | Non-deterministic outputs (float, unordered joins, wall clock) | Q12 | Decimals in ledger, stable sorts, no wall clock in normalize |
| F15 | Vendor API changes/deprecations (Binance endpoint versions, Etherscan tiers) | Schema quarantine counts rise; HTTP 4xx on known endpoints | Raw-first allows re-normalization; source matrix re-verified per phase |
| F16 | Running in the ephemeral cloud sandbox with real keys | Startup check: required data root exists on local disk and is not inside repo | Refuse to run otherwise |
| F17 | XIRR multiple/no roots reported as a number | Solver diagnostics | `XIRR_UNDEFINED` |
| F18 | Near-zero NAV days produce absurd daily returns | `LOW_BASE` flag | Exclude from chain-linking, report count |

### 8.2 Monitoring (batch, personal)

Every run prints and writes a run summary: tasks by status, new raw files, rate-limit events, quarantined records, gaps (count and total days per endpoint), reconciliation PASS/WARN/FAIL counts and unexplained residual USD, UNPRICED share of NAV (max and median over days), UNDECODED and INFERRED leg counts, determinism check result. Exit code non-zero on any Run-fail condition. Deltas vs previous run are shown (e.g. "new gaps: 2").

### 8.3 Acceptance criteria (testable)

| # | Criterion |
|---|---|
| AC1 | A gap report row exists for every (source, endpoint, scope_key) in the plan, including zero-gap rows. |
| AC2 | For every (account, asset) with a checkpoint, reconciliation status is PASS or WARN_DUST, or a break row exists with status ≠ silently resolved. No balance is modified without an `adjustment` event. |
| AC3 | Re-running ingestion with no new data creates no new `done` tasks for closed windows and produces identical sorted-row content hashes for ledger, positions, valuation and returns. |
| AC4 | Re-running normalization from raw only (deleting L1/L2) reproduces identical content hashes. |
| AC5 | Synthetic fixtures: (a) a transfer pair contributes 0 to TWR; (b) a deposit-only day gives `r_D = 0` when prices are unchanged; (c) TWR of a constant-price portfolio with fees equals −fee/NAV; (d) known XIRR cases match a reference implementation to 1e-6; (e) IL(k=4) = −0.2. |
| AC6 | No key, secret, signature or real address appears in the repo, in raw meta, or in logs (automated scan passes). |
| AC7 | Every ledger row has non-null `source_endpoint`, `raw_ref`, `raw_sha256`, `normalizer_version`. |
| AC8 | Every NAV day reports its UNPRICED share; no `UNPRICED` asset contributes a value. |
| AC9 | Every report states numeraire, perimeter, flow convention, benchmark-map version and run id. |

---

## 9. Phased Plan

Each phase ends with evidence reviewed by the Reviewer role. Do not start the next phase with open FAIL breaks in the previous scope unless the Decider accepts them in writing (in the run notes).

| Phase | Scope | Exit criteria |
|---|---|---|
| **P0 Verify & set up** (no code beyond a signed "get balances" call) | Product inventory from the Binance app (which products ever used, account open date); verify every **U** row of §5 against current docs; create read-only, IP-restricted key; create data root; repo `.gitignore` + secret scan + import isolation rule; answer §10 | Source matrix rows marked V or corrected; product inventory recorded; one signed read call succeeds from user's machine; AC6 scan in place |
| **P1 Minimal slice** | Binance **spot + funding wallet + deposits/withdrawals + universal transfers + dust**, **last 30 days** only. Opening checkpoint = daily snapshot at day −30 (or manual statement); closing = current balances. Prices from spot klines. Outputs: ledger, positions, USD NAV, TWR, gap report, reconciliation | AC1–AC4, AC6, AC7 pass on this scope; reconciliation PASS/WARN for ≥ 95% of (account, asset) pairs, remaining breaks explained; user can trace one trade from report back to raw file |
| **P2 Binance depth (spot side)** | Extend to full horizon (up to 5y): spot trades all candidate symbols, Convert, Pay, fiat, Earn, staking; manual-export importer for gaps; all four numeraires; XIRR | Gap report over full horizon; manual exports cover or explicitly mark every API gap; AC5 fixtures pass; unexplained residual per year reported |
| **P3 Analytics v1** | Benchmarks (hold BTC/ETH, flexible rate, T-bill), opportunity cost (portfolio + per position class), idle cost, fee drag, risk metrics, realized/unrealized | Benchmark map v1 signed off; reports carry AC9 metadata; OC numbers reproduce from manifest |
| **P4 Futures & margin** (only if used) | USDⓈ-M trades/income/async exports, funding, realized PnL, mark-to-market; margin loans/interest | Futures wallet reconciliation (Q13) PASS/explained; funding total matches income history |
| **P5 Web3, one chain, one address** | Chain with most activity; Etherscan V2 raw history; gas; token transfers; archive checkpoints at month ends; spam; Binance↔Web3 matching; portfolio perimeter | Month-end on-chain checkpoints PASS or explained; every Binance deposit/withdrawal with a matching address is matched; UNDECODED share reported |
| **P6 Web3 multi-chain + DeFi semantics** | Other chains; decoders for protocols actually used (lending, LP, staking); INFERRED rebases; IL decomposition; Aave benchmark | Per-protocol positions reconcile; LP decomposition sums to LP vs HODL; INFERRED legs reconcile with archive balances |

### 9.1 DeFi learning track

Order is chosen so each step adds one new mechanism on top of the previous ledger capability. The track observes the user's own past (or deliberately tiny new) positions; it does not recommend positions.

| Step | Concept | Ledger event types exercised | Metrics exercised | Questions to answer from own data |
|---|---|---|---|---|
| L1 | Stablecoin lending (Binance Simple Earn flexible, then Aave supply) | `position_change` (earn_subscribe, aave_supply), `interest`, `INFERRED` rebase legs, `fee` (gas) | Realized vs advertised APY, idle-capital cost, depeg exposure, counterparty vs smart-contract risk tags | Did on-chain yield beat Binance flexible after gas? How much did idle USDT cost me? |
| L2 | Staking and LSTs (WBETH, stETH, native staking) | `position_change` (stake/unstake), `reward`, receipt tokens (rebasing vs value-accruing) | Return in ETH numeraire vs hold ETH, LST discount/depeg, lockup/unbonding cost | Is staking yield visible in ETH terms? What did the unbonding wait cost? |
| L3 | AMM LP and impermanent loss | `position_change` (lp_add/lp_remove), `reward` (lp_fee, incentives), `swap`, `fee` (gas) | IL theoretical vs empirical, LP vs HODL decomposition, reward-token decay, gas drag | Did fees + rewards cover IL? How much of the reward value decayed? |
| L4 | Perp funding (Binance USDⓈ-M first, then a perp DEX if used) | `trade` on `perp_contract`, `funding`, `realized_pnl`, `fee` | Funding carry, mark-to-market NAV, futures margin opportunity cost | What did funding contribute vs price PnL? (Links conceptually to platform funding-arb research, read-only.) |
| L5 | Fixed yield (e.g. principal tokens) | `swap`/`position_change` into PT, `position_change` at maturity, `fee` | Implied fixed APY at entry vs realized, vs T-bill and flexible rate, lockup opportunity cost | Was locking a fixed rate better than staying flexible over the same days? |

---

## 10. Open Questions for the User

1. Which chains and how many Web3 Wallet addresses? (EVM only, or also Solana/others?)
2. Any Binance sub-accounts, and which products were ever used (futures, margin, COIN-M, locked Earn, staking, Launchpool, P2P, card, Pay)?
3. Approximate account open date and first Web3 Wallet activity date?
4. Home/spending currency (affects whether a fifth numeraire, e.g. EUR, is needed)?
5. Tax needs: none, or "keep the door open" for a later tax-basis extension (affects whether to preserve lot-level data now)?
6. Where it runs: OS, and is the home IP static (Binance IP restriction needs a stable IP, or a fixed egress)?
7. Budget for paid data APIs: zero, or small monthly amount (determines Etherscan tier / Moralis / Covalent use)?

---

## 11. Tradeoffs and Alternatives Considered

| Decision | Alternatives | Tradeoff / why |
|---|---|---|
| Build own pipeline | **Adopt a tracker**: Rotki (open-source, local-first, supports Binance and EVM DeFi decoding **verify**), Koinly/CoinTracking (tax-focused SaaS), DeBank/Zerion (current positions, thin history) | A tracker would deliver maybe most of the ledger quickly, but: SaaS trackers require uploading keys/addresses to a third party; tax-focused tools optimize cost basis, not TWR/XIRR/opportunity cost with custom benchmarks; their gap and reconciliation logic is opaque; and the learning objective is served by building. **Recommendation:** use Rotki locally as an independent **cross-check oracle** in P2/P5 (compare per-asset balances and event counts), not as the system. Revisit build-vs-adopt if P1 exceeds its effort budget. |
| Parquet + Polars as store/compute | DuckDB; QuestDB; Iceberg; SQLite for everything | Personal data volume is small (likely < a few million legs). Parquet+Polars is the stated preference and enough. DuckDB is allowed as an **optional read-only SQL lens** over the same Parquet (no data in DuckDB files). QuestDB adds a server for no benefit here (deferred as agreed). Iceberg's snapshotting is replaced by content hashes + run manifests. SQLite only for ingestion task state (transactional updates suit it; Parquet does not). |
| Leg-based ledger | One row per event with fee columns | Legs make balances a pure sum and transfers provably net to zero; cost is more rows and a pivot view for human reading. |
| Raw-first, append-only | Store only normalized | Agreed; normalizer bugs and API changes are certain over 5 years of history; raw enables re-normalization (ADR-002 principle). Cost: disk (small). |
| Etherscan V2 + archive RPC | Multichain indexer (Covalent, Moralis); Dune; own archive node | Etherscan: raw, cheap, broad EVM coverage, no decoding. Indexers: decoding and historical balances, but vendor black box and credit costs. Dune: excellent for protocol-specific decoding, query-credit cost, results less "raw". Own archive node: full control, large disk and ops burden, unjustified for one user. Chosen: Etherscan raw + RPC checkpoints; add an indexer only for decoding gaps that block metrics. |
| Daily granularity, UTC close | Hourly or event-time valuation | Daily is enough for TWR/XIRR/OC on a personal portfolio; intraday only affects slippage analysis, handled separately. Cost: intra-day liquidations or flash moves are invisible in NAV (they still appear in the ledger). |
| Flows at start of day | End of day; Modified Dietz with intraday weights | Start-of-day is simple and conservative; sensitivity check exposes cases where the convention matters. Intraday weighting adds precision that daily prices cannot support. |
| Average-cost analytics basis | FIFO/specific-ID | Non-tax insight only; jurisdiction-specific methods belong to a later extension. |
| Ex-ante benchmark map | Pick best-fitting benchmark per report | Prevents hindsight bias at the price of sometimes imperfect comparability, which is made visible via risk metrics. |
| Code in this repo, data outside | Separate repo; everything in repo with `.gitignore` | Location-based protection is stronger than ignore rules; same-repo keeps learning context. Separate repo is acceptable and stricter. |

---

## 12. Glossary

| Term | Meaning |
|---|---|
| **Archive node / archive RPC** | Blockchain node that can answer "what was this balance at block N" for any past block. |
| **Benchmark / counterfactual** | What the same money, deposited on the same days, would be worth if it had followed a simple alternative (e.g. hold BTC). |
| **Checkpoint** | A trusted balance at a point in time used to verify the ledger between two points. |
| **Event group / leg** | One economic event (a trade) split into its per-asset movements (BTC in, USDT out, BNB fee out). |
| **External flow** | Money entering or leaving the chosen perimeter (deposit from a bank, withdrawal to someone else). Not performance. |
| **Funding payment** | Periodic payment between long and short holders of a perpetual future that keeps its price near spot. |
| **Gap** | A time range for which a source could have data but we do not have it. Different from "no activity". |
| **Idle-capital cost** | Yield forgone on stablecoins/fiat that were sitting unused. |
| **Impermanent loss (IL)** | Value shortfall of an AMM liquidity position versus simply holding the deposited tokens, caused by price divergence. |
| **LST** | Liquid staking token, e.g. stETH, WBETH: tradable claim on staked ETH. Either rebasing (balance grows) or value-accruing (price vs ETH grows). |
| **Mark price** | Exchange's fair price for a perp, used for unrealized PnL and liquidations. |
| **NAV** | Net asset value: sum of all positions × prices, minus debt. |
| **Numeraire** | The unit you measure in (USD, BTC, ETH, USDT). |
| **Opportunity cost** | Benchmark result minus actual result over the same capital and days. |
| **Perimeter** | The boundary that defines what is "inside" the portfolio (one account, Binance, or Binance + Web3). |
| **Raw store** | Unmodified copies of every API/explorer response, kept forever for re-processing. |
| **Rebasing token** | Token whose balance changes automatically (interest) without transfer events, e.g. Aave aTokens, stETH. |
| **Reconciliation break** | A checkpoint where ledger-derived balance does not match the real balance beyond tolerance. |
| **TWR** | Time-weighted return: chain-linked daily returns that remove the effect of deposit/withdrawal timing; measures decisions. |
| **XIRR** | Money-weighted return: the annual rate that makes the actual dated cash flows and final value consistent; measures the lived outcome. |
