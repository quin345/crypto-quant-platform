# SPEC-003: Trades and Transactions Ledger and Dashboard (second build slice of SPEC-001)

| Field | Value |
|---|---|
| Status | Proposed (2026-12-14). Owner decisions in §1.4 are taken from the Portfolio Owner's answers of 2026-12-14. |
| Date | 2026-12-14 |
| Decider | Portfolio Owner (the user) |
| Parent | SPEC-001 (ledger schema §4, source matrix §5, security), SPEC-002 (raw layer, contract, dashboard model) |
| Supersedes | nothing; extends SPEC-002 §5 collectors, normalizers and dashboard |

> Every Binance path, parameter, window, limit and retention below that is not already verified in production is from memory and is marked **VERIFY**. The first live run converts each VERIFY to verified or to a corrected value, and that correction is written back into this file. The one endpoint verified against a real account is `GET /sapi/v1/dci/product/positions` (used by the Axioma admin app).

**How to read:** §1-4 are the design. §5 lists what each work package adds to the SPEC-002 contract. §6 is the dashboard. §7 is the test plan. §8 is what only the Owner can provide.

---

## 1. Objective, Owner, Scope

### 1.1 Objective

Give the Portfolio Owner one **complete, honest record of every trade and transaction** on the Binance account and on the web3 wallets, and a view of it inside the existing offline single-file dashboard: what happened, when, in which asset and quantity, at what price, with what fee, and whether the record is complete. Unknowns are labelled, never guessed (SPEC-002 principle).

### 1.2 Roles

| Role | Held by | Responsibility |
|---|---|---|
| Decider / Data Steward | User | Owns keys, addresses, config; runs it locally; answers §8 |
| Systems Architect | this spec | design and contract |
| Implementers | one per work package | code, fixtures, tests |

### 1.3 In scope

1. **Binance, all products the Owner uses:** spot trades; USD-M futures fills, funding and realised PnL; deposits, withdrawals, internal and universal transfers, converts, dust conversions, asset dividends; Simple Earn subscriptions, redemptions and rewards; Dual Investment positions and settlements; fiat orders. Margin and Pay are optional (WP-D, off by default).
2. **Web3:** Ethereum mainnet and other EVM chains through the Etherscan V2 multichain API; Solana through a Solana JSON-RPC provider.
3. **Normalisation** of all of the above into the existing `LedgerLeg` rows (one row per leg), with the event types and subtypes of SPEC-001 §4.
4. **Derived trade and transaction tables** (activity, fills, transfers, costs, realised result) and a **Trades and Transactions section** in the dashboard.
5. A **completeness report** per source: first and last event, windows covered, truncation, errors.

### 1.4 Decisions fixed by the Owner (2026-12-14)

| Question | Decision |
|---|---|
| Binance products | all: spot, USD-M futures, deposits/withdrawals/transfers, Earn and Dual Investment. "Collect all my transactions" |
| Wallet networks | Ethereum mainnet, other EVM chains (list to be named, §8), Solana |
| Wallet history source | Etherscan-family API for EVM |
| Dashboard | extend the existing offline single-file HTML |

### 1.5 Non-goals

- No trading, no order placement, no withdrawal, ever. Read-only keys only.
- No tax reporting. Realised results are an analytics basis (SPEC-001 §6.10).
- No DeFi position decoding beyond what SPEC-002 already does (LP positions) and plain transfers and swaps. Protocol-specific decoding (lending, staking receipts) is labelled `UNDECODED` and is a later slice.
- No cloud service. Data stays on the Owner's machine under the data root outside any git tree.
- No real-time streaming.

---

## 2. Assumptions Challenged

| Assumption | Challenge | Consequence |
|---|---|---|
| "The API gives all my history" | Binance endpoints have windows (days) and retention limits that differ by endpoint (**VERIFY**); older history may only exist in website exports | Coverage rows state, per endpoint and window, what was fetched; a gap before the earliest event is a reported gap, not silence. Optional CSV import (WP-D, later) fills it, flagged `MANUAL_IMPORT` |
| "Spot trades are easy" | `myTrades` is per symbol; delisted symbols are absent from `exchangeInfo` | Symbol discovery from every asset ever seen (deposits, converts, dust, transfers, balances) x quote assets, plus exchangeInfo; a symbol with no trades costs requests, so the plan is budgeted and logged |
| "Etherscan covers all my EVM chains for free" | Free-tier chain coverage changed in 2025 for some chains (**VERIFY**); results are capped (about 10,000 rows per query) | A chain the key cannot read is `UNSUPPORTED` with a clear coverage row; the 10,000 cap is handled by block-range bisection; a fallback explorer or RPC is a config option, not a silent substitute |
| "A wallet swap is one event" | On chain a swap is several transfers in one transaction | Legs sharing a `tx_hash` with opposite signs in different assets form one event group, subtype `dex_swap`, flag `INFERRED` |
| "Gas is a fee" | It is paid in the chain's native token, only for transactions the wallet sent | One fee leg per sent transaction: gas used x effective gas price |
| "Solana is like EVM" | Balances live in token accounts, a transaction can move many tokens | Legs come from the wallet's pre/post balance differences per transaction, not from transfer logs |
| "A Binance withdrawal and a wallet deposit are two events" | They are one movement of the Owner's own money | Matched by `txId` = `tx_hash` (and by address, asset, amount, time window as a fallback, flagged `INFERRED`), classified `internal` |
| "The existing key is fine" | A key that can trade or withdraw is a risk for a local analytics tool | The tool refuses to run with a key that is not read-only (§3.2) |

---

## 3. Architecture

### 3.1 Data flow (additions in bold)

```
Binance signed GET (read-only key) ──► raw store ──► normalize/binance ─┐
  existing: balances, deposits, withdrawals, income, earn rewards, myTrades (limited)
  **new: full spot trades, futures userTrades, convert, dust, transfers, dividends,
         earn subscriptions/redemptions, Dual Investment, fiat orders, key check**

**Etherscan V2 (per chain)** ───► raw store ──► **normalize/evm** ─────────┤
**Solana JSON-RPC** ────────────► raw store ──► **normalize/solana** ──────┤
                                                                           ▼
                                  ledger (LedgerLeg, idempotent ids) ─► **activity / fills / transfers /
                                  costs / realised tables** ─► dashboard model ─► single-file HTML
```

Raw-first, idempotent and resumable, as in SPEC-002: every response is stored raw with a hash before it is normalised; `ledger_id` is a hash of (source, natural key, leg index), so a re-run changes nothing.

### 3.2 Security gates (normative)

1. **Read-only key gate.** Before any history call, the Binance collector calls `GET /sapi/v1/account/apiRestrictions` (**VERIFY**) and refuses to continue (exit code, no history calls) if withdrawals or any trading permission is enabled. The message names the setting, never a value.
2. **No private keys or seed phrases**, anywhere, ever. The wallet is configured by public address only. Any config key that looks like a private key or mnemonic aborts the run.
3. **Secrets** (Binance key and secret, Etherscan key, optional Solana provider key) live only in the environment or `$PORTFOLIO_DATA_ROOT/.env` (mode 600). They are redacted in logs, errors, raw files (request URLs store the key as `REDACTED`) and the dashboard. A test plants a canary secret and greps every output file.
4. **Addresses masked** in the dashboard by default (`mask_addresses`), full values only in the local data files.
5. IP-restrict the Binance key to the machine that runs the tool (Owner action, §8).

### 3.3 Pagination, windows and budget

- Each endpoint has a window size and a page size in the endpoint table. The planner emits (endpoint, scope, window) triples and one coverage row per triple: `OK`, `EMPTY`, `TRUNCATED` (page cap hit), `ERROR`, `UNSUPPORTED` or `SKIPPED`.
- A request budget per run (requests, IP weight) is configured; when it is exhausted the remaining triples are `SKIPPED` with a reason, and the run resumes from them next time (state in the raw store, no separate cursor file).
- HTTP 418 or 429 handling follows SPEC-002 (back-off, abort on ban, `SKIPPED` for the rest).
- History start: `history_start` (date) replaces the fixed 90-day lookback. Default: the date of the account's first known event, found by walking back window by window until `empty_windows_to_stop` consecutive empty windows (**VERIFY** endpoints that do not allow old windows).

---

## 4. Ledger Mapping

The ledger schema is SPEC-001 §4.2, unchanged. This slice adds `event_subtype` values and normalizer rules, and one additive `event_type` value, `swap` (listed as a core type in SPEC-001 §4.2), used for inferred wallet swaps.

| Source | event_type | event_subtype | Legs |
|---|---|---|---|
| Spot `myTrades` | trade | `spot` | principal (base, signed by side), counter (quote, opposite sign), fee (commission asset) |
| Futures `userTrades` | trade | `usdm_fill` | principal (contract quantity), pnl (realisedPnl), fee (commission) |
| Futures income | funding / realized_pnl / fee / transfer | `usdm_income:<type>` | one leg per row (existing) |
| Convert `tradeFlow` | trade | `convert` | principal out, counter in; implicit spread in `price_hint` |
| Dust `dribblet` | trade | `dust` | assets out, BNB in, fee leg |
| Universal transfer | transfer | `internal:<type>` | out of one account, in to another (two legs, same group) |
| Deposit / withdrawal | deposit / withdrawal | `onchain` / `fiat` | principal, fee leg for withdrawals; `tx_hash` = `txId` |
| Asset dividend | reward | `dividend` | reward leg |
| Earn subscribe / redeem | transfer | `earn_subscribe`, `earn_redeem` | spot/funding out, earn in (and reverse) |
| Earn rewards | reward | `earn_reward` | existing |
| Dual Investment | transfer / interest | `dci_subscribe`, `dci_settle`, `dci_interest` | principal legs and settlement legs; settlement asset is whatever the product pays (**VERIFY** field names against the Axioma payload) |
| Fiat orders | deposit / trade | `fiat_buy`, `fiat_deposit` | fiat leg, crypto leg, fee |
| EVM normal tx | transfer / fee | `native`, `gas` | native value legs; gas leg for sent transactions |
| EVM internal tx | transfer | `internal_call` | native value legs |
| ERC-20 / 721 / 1155 transfer | transfer | `token`, `nft` | one leg per transfer; spam tokens flagged `SPAM` |
| EVM multi-asset tx | swap | `dex_swap` | the legs of one `tx_hash` with opposite signs in different assets; flag `INFERRED` |
| Approvals, contract calls with no value | transfer | `approval`, `contract_call` | no principal leg; gas leg only; flag `UNDECODED` where the call is unknown |
| Solana tx | transfer / swap / fee | `sol`, `spl`, `dex_swap`, `fee` | from pre/post balance differences of the wallet's accounts |

Cross-venue matching (Binance withdrawal to wallet deposit, wallet to Binance deposit) runs after normalisation and sets `flow_class = internal` and an `internal_match_id` on both groups. Unmatched movements are flagged `UNMATCHED_INTERNAL` and listed.

---

## 5. Work Packages

Each work package owns its files, adds tests and fixtures, and changes no row type in SPEC-002 §5.1. Config additions go into `config.py` and `config.example.toml` (each package adds its own section; conflicts are resolved at integration).

### WP-D: Binance history completeness

Files: `binance/endpoints.py`, `binance/collector.py`, `binance/symbols.py` (new), `binance/restrictions.py` (new), `normalize/binance.py`.

New endpoints (all signed GET, **VERIFY** window and limits): `/sapi/v1/account/apiRestrictions`, `/api/v3/exchangeInfo` (public), `/fapi/v1/userTrades` (per symbol, 7-day windows), `/sapi/v1/convert/tradeFlow` (30-day windows), `/sapi/v1/asset/dribblet`, `/sapi/v1/asset/transfer` (per `type`), `/sapi/v1/asset/assetDividend`, `/sapi/v1/simple-earn/{flexible,locked}/history/{subscriptionRecord,redemptionRecord}`, `/sapi/v1/dci/product/positions` (reference implementation: Axioma `admin_app/dual_positions.py`), `/sapi/v1/fiat/orders` and `/sapi/v1/fiat/payments`. Optional, off by default: margin trades, borrow/repay, `/sapi/v1/pay/transactions`, `/sapi/v1/eth-staking/...`.

Also: spot symbol discovery (§2), `history_start`, a request budget, and replacement of the 3-page and 40-symbol limits of `spot_trades_*` by the budgeted plan.

### WP-E: EVM history through Etherscan V2

Files: `evm/etherscan.py` (new), `evm/collector.py` (new), `normalize/evm.py` (new).

Endpoints (**VERIFY**): `https://api.etherscan.io/v2/api` with `chainid`, `module=account`, `action` in `txlist`, `txlistinternal`, `tokentx`, `tokennfttx`, `token1155tx`. Paging by block range with bisection when a response reaches the result cap; rate limit from config (free tier about 5 requests per second, **VERIFY**). A chain the key cannot read produces `UNSUPPORTED`. Output normalised per §4. Reuses the SPEC-002 token registry and spam labels.

### WP-F: Solana history

Files: `solana/rpc.py` (new), `solana/collector.py` (new), `normalize/solana.py` (new).

Method: `getSignaturesForAddress` (paging by `before`, up to 1000 per call), then `getTransaction` with `jsonParsed` encoding and `maxSupportedTransactionVersion: 0`, once per signature, stored raw. Legs from `preBalances`/`postBalances` and `preTokenBalances`/`postTokenBalances` for accounts owned by the wallet, fee leg from `meta.fee` for transactions the wallet signed. Provider URL from config (public RPC default; an authenticated provider is optional). Failed transactions are recorded with `status=failed` and only the fee leg.

### WP-G: Derived tables and dashboard

Files: `metrics/activity.py`, `metrics/fills.py`, `metrics/costs.py`, `metrics/realized.py`, `metrics/match.py` (new); `model.py` and `dashboard/render.py` (extended); `dashboard/sample.py` (sample data extended).

Derived tables from the ledger: `activity` (every event group, one line), `fills` (trades with price, quantity, quote value, fee, fee asset), `transfers` (deposits, withdrawals, on-chain in and out, internal matched), `costs` (trading fees, withdrawal fees, gas, by month, venue and asset), `realized` (futures realised PnL from income and fills; spot realised result by FIFO on the analytics basis, labelled `ANALYTICS_BASIS`).

---

## 6. Dashboard

A **Trades and Transactions** section in the existing single-file HTML. Plain HTML, inline CSS, inline vanilla JavaScript for filtering and paging; no network, no external script, no framework (offline requirement of SPEC-002).

| Panel | Content |
|---|---|
| Completeness | per source: first and last event, windows OK / empty / truncated / error / unsupported, gaps; `PARTIAL_HISTORY` banner when the earliest source window is missing |
| Activity | all event groups; filters: venue, network, type, subtype, asset, date range, text (tx hash, order id); sorted newest first; paged |
| Trades | fills: time, venue, symbol, side, quantity, price, value, fee and fee asset; totals by symbol |
| Transfers | deposits, withdrawals and on-chain in and out; internal matches shown as one line with both ends; `UNMATCHED_INTERNAL` list |
| Costs | fees and gas by month, venue and asset; share of traded value |
| Realised | futures realised PnL, funding, spot realised result (analytics basis); by asset and month |

Size rule: the document embeds all aggregates and at most `activity_embed_rows` (default 5,000) of the newest detail rows per table, and states how many older rows exist and where the full CSVs are (`$PORTFOLIO_DATA_ROOT/reports/`). The full tables are also written as Parquet and CSV.

---

## 7. Acceptance Criteria (testable offline, with fixtures)

| # | Criterion |
|---|---|
| A1 | Re-running normalisation on the same raw store produces identical `ledger_id` sets and no duplicates |
| A2 | With no Binance credentials, Binance sources are `SKIPPED` and the run completes; with no Etherscan key, EVM sources are `SKIPPED` |
| A3 | A fixture key response with withdrawals or trading enabled stops the run before any history call; read-only passes |
| A4 | A planted canary secret appears in no raw file, log, report or dashboard |
| A5 | Spot symbol discovery includes a delisted pair derived from an asset in the deposit history (fixture) |
| A6 | Every planned (endpoint, scope, window) has exactly one coverage row; a page-cap hit is `TRUNCATED` and appears in the dashboard Completeness panel |
| A7 | A trade fixture normalises to balanced legs (principal, counter, fee); a futures fill carries its realised PnL leg |
| A8 | A convert, a dust conversion, an internal transfer and an earn subscription fixture each normalise to the legs in §4 |
| A9 | A Dual Investment position fixture (from a captured, masked Axioma payload) normalises with subscription and settlement legs |
| A10 | The Etherscan fixture with a response at the result cap triggers range bisection and returns each transaction exactly once |
| A11 | An EVM transaction with two opposite-signed token legs becomes one `dex_swap` group flagged `INFERRED`; a sent transaction has one gas leg equal to gas used x effective gas price |
| A12 | A Solana fixture produces SOL and SPL legs from balance differences and a fee leg only for a signed, failed transaction |
| A13 | A Binance withdrawal and a wallet deposit with the same `txId` / `tx_hash` become one internal pair; a mismatch is `UNMATCHED_INTERNAL` |
| A14 | The FIFO realised result of a hand-computed fixture matches to 1e-9; unpriced assets are excluded and counted, not guessed |
| A15 | The dashboard renders from sample data and from a fixture ledger with 50,000 events in under 10 seconds and below 10 MB; filters work with JavaScript and the page is readable without it (tables present) |
| A16 | No network access in the test suite (`-m "not live"`); live tests are marked `live` |

---

## 8. Failure Modes

| Failure | Detection | Handling |
|---|---|---|
| Key has withdraw or trade permission | restrictions gate | refuse to run |
| IP not whitelisted, wrong key | HTTP 401/403 or error code | `ERROR` coverage rows, run summary says so |
| Rate limit or ban | 429, 418 | back off; on 418 abort and `SKIPPED` the rest |
| Endpoint retired or changed | HTTP 404 or shape mismatch | `UNSUPPORTED` coverage row; normalizer issue; run continues |
| Window or retention limit | empty or truncated windows | coverage row; earliest-event gap in the Completeness panel |
| Etherscan chain not on free tier | API error message | `UNSUPPORTED` with the chain named |
| Result cap hit | row count = cap | bisect the block range; if a single block still hits the cap, `TRUNCATED` |
| Spam airdrops | token registry and heuristics | `SPAM` flag, excluded from totals, listed separately |
| Unknown contract call | no decoder | `UNDECODED`, gas leg only |
| Price missing for valuation | price table | `UNPRICED`, never guessed |
| Clock skew on signed calls | server time offset | existing `recvWindow` handling |
| Dashboard too large | row count | embed limit, CSV for the rest |

## 9. Monitoring (personal batch)

- The run summary (existing) gains per-source counts: records fetched, events normalised, legs, issues, coverage by status.
- The Completeness panel is the monitor: stale or errored sources show a warning in the dashboard header.
- A reconciliation check per source family: Binance deposits and withdrawals total against the wallet-side matches; wallet native balance change against the sum of its native legs (within a tolerance, flagged otherwise). Differences are reported, not hidden.

## 10. What only the Owner can provide

1. A **read-only, IP-restricted Binance API key** for this tool, in `$PORTFOLIO_DATA_ROOT/.env`. (The Axioma key is not reused unless the Owner says so and its permissions are confirmed read-only.)
2. An **Etherscan API key** (free tier is enough to start).
3. **Wallet addresses**: EVM and Solana public addresses, and the **list of EVM chains** to read.
4. A **Solana RPC** choice (public default, or a provider key).
5. The **approximate date** the Binance account and the wallets became active (starting point for history).
6. Whether **margin, Pay and ETH staking** were used (optional endpoints).
7. Confirmation to run the first live collection and review the VERIFY corrections.

---

## 11. Live verification log

Corrections found by running the collectors against the Owner's account. Each entry turns a VERIFY into a verified fact or a corrected value.

### 2026-12-14, first live Binance run (read-only key, spot and wallet products)

| Item | Result |
|---|---|
| `GET /sapi/v1/account/apiRestrictions` as the key gate | Verified: returns 200 and the run proceeded only with a read-only key |
| Spot `myTrades` with symbol discovery | Verified: 28 symbols planned from 12 assets, 28 probed, 10 requests used |
| `GET /sapi/v1/asset/transfer`, empty window | Corrected: the body is `{"total": 0}` with no `rows` key. Treated as an empty page |
| `GET /sapi/v1/fiat/payments`, empty window | Corrected: the body has `code`, `message`, `success` and `total: 0` with no `data` key. Treated as an empty page |
| Rule for both | A dict body without the rows key and with `total` equal to 0 is empty; without the key and with another total it stays an error |
| Simple Earn `subscriptionRecord` and `redemptionRecord`, flexible and locked | Corrected: a 90-day window is refused with code -6021 "Query time range too large". Window set to 30 days, as for `rewardsRecord` |
| USD-M futures endpoints | A key without the Futures permission is refused with code -2015 on the futures host. Enabling it also allows futures trading, which the key gate forbids. Open decision for the Owner |
| Authorisation failures | Corrected: a refusal on the futures host blocks only futures calls; a refusal on the spot host blocks all signed calls |
| Dual Investment, convert, dividends, internal transfers, earn flows, deposits, fiat orders and payments | Collected and normalised without errors |
| Failed fiat payments | Produce no ledger leg (information note, by design) |

### 2026-12-14, Portfolio Margin account (found while looking for a futures trade)

| Item | Result |
|---|---|
| Account type | Portfolio Margin: `GET /sapi/v1/asset/wallet/balance` lists "Cross Margin (PM)", "USDⓈ-M Futures (PM)", "COIN-M Futures (PM)" |
| Classic futures host (`fapi`) | Refuses the account with -2015 even though futures are active; no "Enable Futures" permission exists on the key |
| Portfolio Margin host (`papi.binance.com`) | Verified: `GET /papi/v1/um/userTrades` returns the user's futures fills with a key that has only Enable Reading |
| Endpoints now used when `portfolio_margin = true` | `/papi/v1/um/positionRisk`, `/papi/v1/um/income`, `/papi/v1/um/userTrades`; rows parse with the existing futures normalizers. `/papi/v1/um/account` has another shape and is not collected |
| Safety gate | Unchanged: no futures-trading exception is needed |
| Listed contract types | `OPENAIUSDT` is a `TRADIFI_PERPETUAL` (Pre-IPO) in `GET /fapi/v1/exchangeInfo`, not a spot or margin pair |
| Snapshot completeness | In Portfolio Margin mode the futures requirement is the `papi` positionRisk row |

### 2026-12-14, first live wallet run (EVM through Etherscan V2, Solana through the public RPC)

| Item | Result |
|---|---|
| Etherscan key on the free plan | Verified per chain: Ethereum, Arbitrum and Polygon work; BNB Chain, Base and Optimism are refused ("Free API access is not supported for this chain"). Recorded as `UNSUPPORTED` rows, not as errors |
| Solana `getTransaction` | Corrected: the wallet had a version-1 transaction; the node refused it with -32015 until `maxSupportedTransactionVersion` was 1. The setting is a maximum, so legacy and v0 still work. The constant is now 1 |
| Result | 52 wallet legs (46 Solana, 6 Ethereum): swaps inferred, network fees, SOL and SPL transfers, native and internal-call transfers; Arbitrum history empty; BNB Chain history unavailable on the free plan |

### 2026-12-14, BNB Chain history by manual import (free alternative to a paid explorer plan)

| Item | Result |
|---|---|
| Keyless sources for BNB Chain | None complete: the old BscScan API redirects to Etherscan; Blockscout has no public BNB host; public RPC nodes refuse log queries without a token contract, cap a request at 50,000 blocks (about 6 hours at 0.45 s per block) and need a personal token for old blocks |
| Chosen path | The owner exports the BscScan "Transactions" CSV (free account) into `<data root>/imports/`; `python -m portfolio import` parses it into one raw record (`csv_import`, file name and sha256 kept), `build` normalises it |
| Cross-check | The file had 74 sent transactions, equal to the address's on-chain nonce (74) |
| Legs | BNB transfers (`native`), gas (`gas`), approvals and contract calls (labelled `PARTIAL_HISTORY`, since token and internal transfers are other exports), reverted transactions (gas only, status failed). All labelled `MANUAL_IMPORT` |
| Run handling | An import is attached to the newest existing run, so it never becomes the "latest run" that snapshots are built from |
| Not covered yet | The Internal Txns and BEP-20 Token Txns exports (other headers); they are refused with a clear message until imported by a later change |
| Display | BscScan prints tiny amounts compactly (`0.0₃1` = 0.0001); parsed exactly |

## Addendum (2026-12-17): Dual Investment positions

The positions page of the Axioma admin app moved here, so personal holdings have one home.

| Item | Detail |
| --- | --- |
| Table | `normalized/dci_positions.parquet`: every position read in a run, whatever its status |
| Dashboard | "Dual Investment" in Trades and transactions: totals per invest coin, then a table with filters for status, type, coins and exercised |
| Export | `reports/trades_dual_investment.csv` and `.parquet` |
| Changed from the old page | Totals are per invest coin. The old page added amounts in different coins and labelled the sum USDT |
| After upgrading | Run `python -m portfolio build` once: the table is rebuilt from the raw responses already stored |
