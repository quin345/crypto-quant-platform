# H-2026-021 — Delta-hedged concentrated LP on major/stable V3 pools

| Field | Value |
|---|---|
| ID | H-2026-021 |
| Family | Hedged AMM liquidity provision (MM sub-family; funding-arb rules apply to perp leg) — ADR-005 |
| Owner | Portfolio Owner |
| Author | Systems Architect (draft for owner) |
| Date | 2026-12-06 |
| Status | **Hypothesis** (registered draft). Pre-registration (§7, §8) must be committed to git before any pool data is examined |
| Trial log | 0 trials |
| Related | ADR-005, ADR-003 §2.2/§2.6, RESEARCH_GOVERNANCE §3/§4, H-2026-001, H-2026-002, H-2026-005, SPEC-001, SPEC-002 |

> Fees, gas, funding intervals, perp availability and pool facts are from memory and marked **VERIFY**. Shortlist criteria are a screening method, not investment recommendations.

---

## 1. Record (TOP_20 template)

- **Claim:** For at least one pool in the ADR-005 eligible universe, a concentrated-liquidity position hedged with a Binance USDⓈ-M perp short earns swap fees exceeding LVR, and the hedged position's net return on total capital (LP + perp margin + gas float), after ×1.5 costs, exceeds the stablecoin risk-free yield, with the LP component (fees − LVR − gas − re-centering) positive on its own, positive in ≥ 75% of calendar months of development data.
- **Edge source:** Risk premium (selling short-dated volatility / inventory risk to the pool) + market segmentation (on-chain swappers who do not or cannot trade on CEXs).
- **Who pays:** **Uninformed swap flow** — retail wallet and aggregator users paying the pool fee for on-chain convenience, custody and composability; they are price-insensitive at the fee level. **Arbitrageurs / informed flow** are the counterparty we pay: they trade the pool back to CEX price and capture LVR. The edge exists only where uninformed fee revenue > LVR + costs. Perp leg: leveraged longs pay funding to our short when funding is positive (H-2026-001 mechanism). Why it may persist: segmentation; LPs are capital-constrained per pool. Why others may have removed it: LP competition (professional LPs, JIT) pushes the marginal LP to fees ≈ LVR + costs; this is the main reason for the low prior.
- **Data:** §3.
- **First test:** §4 (F0, no capital).
- **Kill criteria:** §7 (pre-registered).
- **Key risks:** §9.
- **Fidelity:** F0 for first test and exploration; **F1-LP** (proposed ADR-003 §2.6 row) for experiment of record. MM-family default F3 is not required: AMM fills are deterministic given the historical swap sequence and our pro-rata liquidity share; F3 queue modelling has no analogue. The F1-LP validity condition is our share < 1% of in-range liquidity.

## 2. Registry fields (ADR-003 §2.2)

| Field | Value |
|---|---|
| Economic rationale | §1 "Who pays". Hedged LP P&L = fees − LVR − costs ± funding ± hedging error (Milionis et al. 2022) |
| Success criteria | All kill criteria not triggered **and** RESEARCH_GOVERNANCE §3.1 defaults met **and** hedged Sharpe ≥ cash-and-carry (long spot, short perp) on the same underlying over the same period |
| Cost model | §6 |
| Owner | Portfolio Owner |
| Reviewer | Independent agent review against GOVERNANCE §5 red flags (solo-owner mitigation, ADR-005 §5) |

## 3. Required Data (exact)

| Dataset | Fields | Source (VERIFY) | Notes |
|---|---|---|---|
| Pool events | `Swap` (amount0, amount1, sqrtPriceX96, liquidity, tick; PancakeSwap V3 adds protocol-fee fields — VERIFY), `Mint`, `Burn`, `Collect`, `Initialize` (+ `Flash` if present) | Archive RPC `eth_getLogs`; subgraphs only as cross-check | Ordered by (block, tx index, log index); block timestamp; finality depth per chain |
| Pool state checkpoints | `slot0` (sqrtPriceX96, tick), `liquidity`, `feeGrowthGlobal0X128/1X128`, `ticks(lower/upper).feeGrowthOutside*` for simulated ranges | Archive RPC `eth_call` at block | Exact fee accounting; reconciles event replay |
| Pool reference | token addresses, decimals, fee tier, tickSpacing, factory | Contract reads | Bitemporal reference (ADR-002) |
| Gas | per-tx gasUsed, effectiveGasPrice; gas units per action type (mint, burn, collect, swap, approve) | Receipts; own Pilot txs later | Native token priced via Binance |
| CEX reference price | Binance spot and perp 1m klines; aggTrades or bookTicker for markout window where available | Binance public data | "True price" for LVR markouts |
| Perp funding | Realized funding rate per settlement, funding interval and cap per symbol (1h/4h/8h — VERIFY), predicted funding/premium index | `/fapi/v1/fundingRate`, `fundingInfo`, premium index klines — VERIFY | Exact settlement times (GOVERNANCE §3.4) |
| Perp mark / index | Mark and index price klines | Binance public — VERIFY | Margin and liquidation simulation |
| Perp instrument rules | Lot size, min notional, max leverage brackets, maintenance margin | `exchangeInfo`, leverage brackets — VERIFY | Hedge granularity at small size |
| Fees | Our actual Binance fee tier; pool fee tier | Account (read-only key, SPEC-002) | Red flag 4 |
| Stable peg | Stable vs USD reference (non-USDT market) | Binance / second source | Depeg stress |

History: development period ≥ 18 months including at least one sharp drawdown regime (VERIFY that §8 dates contain one).

## 4. First Test (cheap, no capital, F0)

| Step | Method | Output |
|---|---|---|
| 1 | Build shortlist (§5) point-in-time as of development start | 4 dev pools + 2 holdout pools, written down before step 2 |
| 2 | Per pool, hourly: fee income per unit of in-range liquidity (from `feeGrowthGlobal` deltas, cross-checked with Swap events) | Fee rate series |
| 3 | LVR per unit liquidity: (a) **markout**: for each swap, value at Binance mid 60 s later vs execution price, summed (primary); (b) **formula** ℓ = (σ²/4)·L·√P with σ² from 1m Binance mid (diagnostic). Disagreement > 2× ⇒ investigate data before concluding | LVR series; fees/LVR per pool-month |
| 4 | For range widths {±5%, ±10%, ±20%} and full range: time in range, re-center count, fees, LVR, gas, re-center cost | LP component P&L |
| 5 | Hedge overlay: delta bands {5%, 10%, 20%} of LP value; perp taker fees, slippage, exact historical funding | Hedge cost, funding, hedging error variance |
| 6 | Decompose: LP component vs funding vs costs; compare with unhedged LP, cash-and-carry, stable yield | Decision against K1–K3, K7 |

Stop after step 3 if K1 triggers for all pools: no further infrastructure (PF5 F1-LP) is built.

## 5. Candidate-Pool Shortlist Method (criteria, not recommendations)

| Criterion | Rule (default; finalize before step 1) |
|---|---|
| Perp available | Volatile side has Binance USDⓈ-M perp on same underlying, ≥ 18 months listed, top-of-book spread ≤ 2 bp (VERIFY) |
| Stable side | USDT or USDC, native issuance preferred; no algorithmic stables |
| Chain | BNB Chain and one L2 (owner choice, ADR-005 Q2); median gas cost of a full re-center cycle (burn + collect + swap + mint) ≤ 0.1% of Pilot LP capital (VERIFY gas) |
| Protocol / fee tier | Uniswap V3 or PancakeSwap V3; include the **same pair in two fee tiers** where both are liquid (natural experiment on fee vs LVR) |
| Depth | Pool TVL and in-range liquidity large enough that Pilot share < 1% |
| Volume / TVL | 30d median daily volume/TVL, as of selection date; rank only, no minimum that peeks at outcomes |
| Volatility | 30d realized σ of pair; crude screen = fee APR / (σ²/8 × concentration) as a pre-ranking only |
| History | Pool live ≥ 18 months before holdout start; no migrations |
| Incentives | Exclude pools whose yield depends on token emissions |
| Selection | Point-in-time; include pools that later died (survivorship); 2 holdout pools chosen by lot from qualifying pools and not opened until Validation |

## 6. Cost Model (pre-registered; ×1.5 applied to all except realized funding, which is stressed separately)

| Cost | Assumption |
|---|---|
| Perp fees | Our actual tier; default VIP0 taker 0.05%, maker 0.02%, no BNB discount (VERIFY) |
| Perp slippage | Half-spread + 1 bp at Pilot size |
| Funding | Exact historical settlements and intervals per symbol |
| Gas | Historical gas price × measured gas units per action |
| Re-center swap | Pool fee tier + price impact from replayed liquidity + 10 bp MEV haircut |
| Capital | LP value + perp margin at ≤ 3x effective leverage + gas float; returns on total capital |
| Operator time | Reported (hours/month), not netted from P&L |

## 7. Kill Criteria (pre-registered)

| # | Criterion | Threshold |
|---|---|---|
| K1 | Fees vs LVR (markout, primary) | Median monthly fees/LVR < 1.2 at every tested width ⇒ pool rejected; all dev pools rejected ⇒ hypothesis rejected |
| K2 | LP component alone | Fees − LVR − gas − re-centering, after ×1.5 costs, annualized ≤ 0 ⇒ reject ("funding carry in disguise") |
| K3 | Net hedged return | After ×1.5 costs < stablecoin risk-free yield on same venues ⇒ reject |
| K4 | Sub-period stability | Positive in < 75% of calendar months ⇒ reject |
| K5 | Concentration | > 30% of P&L from one 30-day window ⇒ reject. Deviation recorded: with ≤ 4 dev pools the 25%-per-instrument rule is replaced by **each pool passing individually** (needs owner-as-RD approval before experiment) |
| K6 | Significance | Deflated Sharpe not significant at 95% given **total** logged trials (daily returns) ⇒ reject |
| K7 | Scale | Break-even capital C* = annual fixed costs (gas + min-size frictions) / net variable edge rate > owner's maximum Pilot capital ⇒ reject *for us*; record "edge exists, not at our scale" |
| K8 | Tail | Loss in any stress scenario > 6 months expected net P&L ⇒ reject configuration. Stresses: −30%/1h and +30%/1h with no on-chain action for 2 h; stable depeg 3% for 24 h; ADL of hedge at bottom of −30%; gas ×20 for 24 h; Binance deposits suspended 48 h (magnitudes VERIFY vs history) |
| K9 | Hedge effectiveness | Hedged daily P&L σ > 40% of unhedged LP daily P&L σ ⇒ reject configuration (basis / discrete-hedge error dominates) |

**Trial accounting:** first test ≤ 4 pools × 4 widths = 16 trials; experiment of record grid ≤ 4 pools × 3 widths × 3 delta bands × 2 re-center rules (on exit / after 24 h out) = 72. Every additional variant (pool, date range, parameter, cost assumption) is logged and enters K6.

## 8. Validation Plan

| Item | Plan (proposed; owner confirms before first test) |
|---|---|
| Development period | 2025-01-01 → 2026-05-31 (VERIFY pool history and regime coverage) |
| Holdout period | 2026-06-01 → 2026-11-30; **not ingested** until Validation is authorized (solo-enforceable custody) |
| Holdout pools | 2 pools drawn by lot from qualifying shortlist, untouched in development |
| Holdout rule | One evaluation; sign matches; Sharpe ≥ 50% of development (GOVERNANCE §3.2) |
| Robustness | Neighbouring widths/bands also positive; per-chain and per-fee-tier split; costs ×2 sensitivity; spot-margin hedge instead of perp as sensitivity |
| Paper | ≥ 4 weeks; tracker (SPEC-002) positions vs F1-LP simulated, divergence logged |
| Pilot | Manual (ADR-005 §2.5); realized fees, LVR markout and costs within ±25% of modeled over ≥ 3 months before any scale-up or automation |

## 9. Scoring and Tier

| Dim | Score | Justification |
|---|---|---|
| P | 2 | Published V3 studies indicate fees often fail to cover adverse selection in major pools; LP competition and JIT compress margin; edge plausible only in specific pools/fee tiers (VERIFY literature) |
| D | 3 | Uninformed on-chain flow and segmentation are structural; threatened by LVR-reducing designs (dynamic fees, V4 hooks, auction AMMs) and LP crowding |
| F | 3 | Public data, existing tracker decode; but new on-chain data model, reorg handling and simulator are pulled forward |
| C | 2 | Capacity bounded by pool fee volume and the < 1% share condition; not binding at owner's scale |
| **Score** | **36** | Score alone implies Tier C |
| **Tier** | **A (owner override, ADR-005)** | Override recorded. The low P is why the first test is designed to kill cheaply before infrastructure is built |

## 10. Dependencies

| Dependency | Needed for |
|---|---|
| ADR-005 PF1 on-chain ingestion, PF2 DEX event types (ADR-002 amendment) | First test |
| PF3 Binance funding/mark/index/klines for hedge symbols (shared with H-001/H-002) | First test |
| PF4 gas and cost reference | First test |
| PF5 F0 (first test); F1-LP + ADR-003 §2.6 amendment | Experiment of record |
| H-2026-001 (cash-and-carry benchmark), H-2026-005 (crowding overlay on hedge leg) | Benchmark, risk overlay |
| SPEC-002 tracker; proposed SPEC-003 alerts (PF6) | Paper, Pilot |

## 11. Key Risks (brief; detail in ADR-005 §1.3, §5.1)

Short gamma / LVR > fees; funding turns negative; perp liquidation while gains are on-chain; ADL in crashes; stable depeg (BNB Chain USDT shares Binance risk — VERIFY); out-of-range inventory; MEV on re-centers and JIT fee theft; smart-contract and approval risk; pool/CEX basis and chain halts; operator unavailability; simulator optimism; edge real but uneconomic at small capital.
