# ADR-005: Strategy Focus — Delta-Hedged Concentrated Liquidity Provision

| Field | Value |
|---|---|
| Status | Proposed |
| Date | 2026-12-06 |
| Decider | Portfolio Owner |
| Consulted | Systems Architect (drafting, review) |
| Supersedes | — |
| Amends | ADR-001 §2.3 (strategy sequencing), ADR-001 §2.5 (non-goals) |
| Related | ADR-001, ADR-002, ADR-003, ADR-004, SPEC-001, SPEC-002, H-2026-021 |

> Venue mechanics, fee levels, gas costs, funding intervals and perp availability below are from memory unless cited. Every item marked **VERIFY** must be confirmed from official documentation and stored as reference data before any experiment of record (MARKET_STRUCTURE.md verification rule). Nothing here is personal financial advice.

---

## 1. Context

### 1.1 What hedged LP is

Provide **concentrated liquidity** in a V3-style AMM pool (Uniswap V3, PancakeSwap V3) between a volatile token and a stablecoin, inside a price range. Swappers pay a fee to the pool; in-range LPs earn it pro rata to their liquidity. The position holds a changing amount of the volatile token. **Short that amount with a Binance USDⓈ-M perpetual** so that P&L does not depend on the token's direction.

### 1.2 The economics (what actually drives P&L)

| Component | Sign | Plain meaning |
|---|---|---|
| Swap fees | + | Paid by every swapper while price is inside our range |
| **LVR (loss-versus-rebalancing)** | − | The AMM sells the volatile token *after* the price has moved on CEXs; arbitrageurs capture the difference. This is the true cost of being an LP |
| Hedge P&L (delta) | ≈ 0 | Cancels directional P&L of the LP inventory, up to hedging error |
| Hedging error (discrete rebalance) | ± (variance) | Between hedge adjustments the position is short gamma; error has ~zero mean but adds variance |
| Perp funding | ± | Short perp **receives** funding when funding is positive, pays when negative |
| Perp trading fees + slippage | − | On every hedge adjustment |
| Gas | − | Every mint / burn / collect / swap transaction |
| Range re-centering | − | Burn + collect + swap to rebalance inventory + mint: pool fee, price impact, MEV exposure, gas |
| Basis | ± | Pool token vs perp underlying; pool price vs perp mark |

**Key identity (Milionis, Moallemi, Roughgarden, Zhang 2022, "Automated Market Making and Loss-Versus-Rebalancing"):** with a continuous, costless delta hedge, hedged LP P&L = fees − LVR. A delta hedge removes direction; it **does not** remove the convexity loss. LP is structurally **short volatility (short gamma)**; fees are the premium for selling it.

- Instantaneous LVR rate while in range, volatile token priced at P (stable per token), liquidity L, variance rate σ²: **ℓ = (σ²/4)·L·√P**. Full-range: ℓ/V = σ²/8 per unit pool value. A concentrated range has the same ℓ on a smaller V, so LVR per dollar is amplified by the capital-efficiency factor. Out of range: ℓ = 0, fees = 0. (Derivation from the paper's ℓ = (σ²P²/2)|x′(P)|; **VERIFY** against the paper.)
- With pool fees and discrete blocks, arbitrage happens less often and realized LVR is below σ²/8 (follow-up work by the same authors on arbitrage with fees; **VERIFY** citation). Therefore measure LVR **empirically** (swap markouts against Binance mid) as well as by formula.
- **Naive impermanent loss (IL) is the wrong benchmark.** IL compares to holding and is path-independent between endpoints; it can read zero after a round trip in which arbitrageurs extracted large value. LVR is path-dependent and is exactly the cost a hedged LP bears.

### 1.3 Venue, custody and adversarial risks

| Risk | Why it matters here |
|---|---|
| Basis / hedgeability | WBNB vs BNBUSDT perp, WETH vs ETHUSDT perp: hedgeable (1:1 wrap). Long-tail tokens (e.g. ANTB, NVDAB, EVAA) generally have **no Binance perp** (**VERIFY** per token). Tokenized stocks (e.g. COIN on Robinhood Chain) trade 24/7 against an underlying with market hours and corporate actions; even if a related perp exists (**VERIFY**), gap and basis risk are large |
| Two custody domains | LP in self-custody on-chain; hedge margin custodial at Binance. Gains and losses land on **opposite** sides: a rally makes the LP mostly stable on-chain while the perp short loses margin at Binance |
| Liquidation while LP is stuck | The perp can be liquidated in minutes; moving collateral needs burn + transfer + deposit confirmations (**VERIFY** BNB Chain/L2 deposit times; deposits can be suspended) |
| ADL | A profitable short can be auto-deleveraged in a crash, leaving the LP (now 100% volatile, below range) unhedged at the worst moment |
| Stable-side correlation | On BNB Chain, "USDT" is a Binance-issued peg token (**VERIFY**): stable side and hedge venue share Binance counterparty risk |
| Smart contract | Pool, position manager, router, token contracts; approvals left open |
| Pool / oracle manipulation | Thin pools can be pushed; we do not use oracles, but out-of-range triggers and re-centers read pool price |
| MEV | Re-centering swaps can be sandwiched; **JIT liquidity** takes fees from large swaps; LP adverse selection by arbitrageurs is the LVR itself |
| Operational | Manual rebalancing at night/weekends; hot keys if automated; two UIs; human error on size/sign |

### 1.4 Illustration from the owner's tracker (2026-12-06, not a portfolio to manage)

~$386 priced on-chain; two PancakeSwap V3 positions (ANTB/WBNB, NVDAB/WBNB) and a Uniswap V3 USDT/EVAA position **out of range**; a USDG/COIN position on Robinhood Chain in range; several UNPRICED tokens; **nothing hedged**. Each risk is visible: unhedgeable long-tail and tokenized-stock sides, out-of-range inventory earning nothing, no perp for the pair, and pricing gaps. The eligible universe in §2 excludes all of these pool types.

### 1.5 Assumptions challenged

| # | Assumption | Why it is probably wrong | Consequence |
|---|---|---|---|
| A1 | "Fees > IL means profit." | IL is the wrong cost. The relevant test is fees > LVR + hedge costs + gas + re-centering. Published analyses of major V3 pools found many where LP fees did not cover adverse selection (**VERIFY** sources) | Kill criterion K1 uses fees/LVR, not fees/IL |
| A2 | "Delta-neutral means riskless." | Remaining: short gamma, hedging error, funding sign, basis, ADL, liquidation, depeg, contract and venue risk | Stress scenarios and margin-distance limits are mandatory |
| A3 | "High advertised APR pools are best." | High APR usually = high volatility (high LVR), thin TVL, token incentives paid in decaying tokens, or wash volume. APR shows fees, never LVR | Shortlist ranks by fees/LVR, excludes incentive-only yield |
| A4 | "Hedging at every tick is optimal." | Hedging changes the **variance**, not the expected value of LVR. Each adjustment costs perp fees. Optimal frequency trades tracking variance vs cost and depends on gamma (range width) | Hedge rule (band on delta drift) is a pre-registered parameter grid |
| A5 | "Small capital can run this profitably." | Gas, minimum perp order size and especially **operator time** are fixed costs. At a few hundred to low thousands of dollars, even a positive edge is likely a few dollars per month; Pilot value is measurement, not income | Break-even capital is computed explicitly (H-2026-021 K7) |
| A6 | "Any token pair can be hedged." | Requires a liquid perp on the same underlying with tolerable basis | Universe restricted to pools whose volatile side has a liquid USDⓈ-M perp |
| A7 | "If the hedged result is positive, the LP is the edge." | Short perps often **receive** funding; a positive result can be pure funding carry (H-2026-001) with extra LP risk on top | Decompose P&L; the LP component (fees − LVR − gas − re-centering) must be positive on its own (K2) |
| A8 | "Narrow ranges earn more." | Narrower range = more fees per dollar **and** proportionally more LVR, more out-of-range time, more re-centers and hedge trades | Range width is a pre-registered parameter, not a belief |
| A9 | "Our liquidity does not change anything." | True only while our liquidity is a small share of active liquidity; otherwise flow and JIT respond | Simulator validity limited to share < 1% of in-range liquidity |

---

## 2. Decision

### 2.1 Strategy focus

The platform's primary strategy focus becomes **delta-hedged concentrated LP** (family: *Hedged AMM liquidity provision*; treated as a sub-family of market making for governance, with funding-arb rules applied to the perp leg).

**Eligible universe (all must hold):**

| Criterion | Rule |
|---|---|
| Volatile side | Has a liquid Binance USDⓈ-M perp on the same underlying (wrapped 1:1 allowed: WBNB→BNBUSDT, WETH→ETHUSDT) |
| Stable side | Major USD stablecoin priced on Binance; native (not bridged) issuance preferred |
| Chain | Low gas: BNB Chain and one Ethereum L2 (e.g. Arbitrum or Base; **VERIFY** pool depth). Ethereum mainnet excluded at our size |
| Protocol | Uniswap V3 or PancakeSwap V3 (already decoded by SPEC-002). V4 and hook pools excluded |
| Excluded | Long-tail tokens, tokenized stocks, rebasing tokens, token-incentive-dependent pools, pools without verifiable history |

### 2.2 Measurement first

No new capital is deployed for this strategy until H-2026-021 passes its first test (F0) and Experiment gate on recorded historical on-chain and Binance public data. Existing positions are outside this decision.

### 2.3 Amendment of ADR-001 §2.5 non-goals

| Item | Before | After |
|---|---|---|
| On-chain LP strategies (passive concentrated liquidity, hedged) | Non-goal | **In scope** |
| MEV extraction, AMM arbitrage, JIT liquidity, sandwiching | Non-goal | Non-goal (unchanged) |
| Uniswap V4 hooks, custom AMMs | (not mentioned) | Non-goal |
| Options | Non-goal | Non-goal (unchanged; option hedging rejected §3) |

### 2.4 Pulled forward and deprioritized (ADR-001 §2.3 override rule)

**Prerequisites pulled forward:**

| # | Prerequisite | Scope (minimum) | Fidelity / owner |
|---|---|---|---|
| PF1 | On-chain pool data ingestion | Swap, Mint, Burn, Collect, Initialize events; `slot0`, `liquidity`, `feeGrowthGlobal*` at block checkpoints; block timestamps; ≤ 6 pools on 2 chains; finality depth and reorg handling; raw-first with provenance (ADR-002 principles) | Data Engineering |
| PF2 | Canonical event types for DEX | `dex_swap`, `dex_liquidity`, `pool_state`; ordering by (chain, block, tx index, log index); `ts_exchange` = block time | ADR-002 amendment (follow-up) |
| PF3 | Binance USDⓈ-M public data for hedge symbols only | Funding history and interval/cap metadata, mark and index klines, 1m klines, exchangeInfo (lot size, min notional), fee schedule | Already Phase 2a; narrowed to BNBUSDT, ETHUSDT |
| PF4 | Gas and cost reference data | Historical gas price per block; gas units per action type; pool fee tiers; Binance fee tier we actually hold | Research |
| PF5 | LP + hedge simulator | F0 (hourly, formula LVR + markouts) for first test; **F1-LP** (event replay of historical swaps with our liquidity pro rata, F1 taker model for perp, exact funding settlement, historical gas) for experiment of record | Backtesting; ADR-003 §2.6 amendment |
| PF6 | Cross-venue risk monitoring | Combined delta, range status, margin ratio / liquidation distance, funding, cost tally, alerts | Needed before Pilot only; see §2.5 |

**Deprioritized:**

| Item | New position |
|---|---|
| H-2026-003, H-2026-010 (funding) | Deferred to after H-021 Experiment gate |
| H-2026-001, H-2026-002 | Retained as **benchmark and cost input**, not as the main program (same data as PF3) |
| Phase 2b stat arb (H-004, H-006 … H-009, H-012) | Deferred until after H-021 Pilot decision |
| Phase 3 microstructure, latency-tier decision | Deferred; CEX self-capture narrowed to hedge symbols |
| Phase 4 MM | Unchanged (conditional) |

### 2.5 Execution model for Pilot

| Element | Decision |
|---|---|
| Mode | Manual or semi-automated. Strategy logic may compute target hedge and alerts; a human places LP transactions. Perp-side automation limited to exchange-native orders (e.g. reduce-only stop orders at range bounds; **VERIFY** order types) |
| Monitoring base | SPEC-001/002 tracker as the **read-only position and valuation view** (V3 position decode, in/out-of-range, Binance USDⓈ-M positions and income). The tracker has no alerts and is batch by design (SPEC-001 §1.5); PF6 alerts need a scoped spec (proposed SPEC-003) that preserves SPEC-001 §1.3 isolation. AC9 LP math vectors are reused as **test data** for PF5, not as imported code |
| Capital | Small, owner-set, and fully loss-tolerable; computed against total capital (LP + perp margin + gas float) |
| Hard limits (defaults, owner to confirm) | Eligible universe only; isolated margin per hedge; effective leverage on hedge ≤ 3x; liquidation distance ≥ 2× the largest 24h move in the dev sample; net delta ≤ 20% of LP value; max time out of range before decision 24h; daily loss stop; no unhedged position held over a weekend |
| Keys | Separate Binance key with trade permission, **no withdrawal**, IP-restricted, never given to the tracker (tracker key stays read-only). LP wallet on hardware signer. Automation of on-chain actions (hot key) requires the secrets/key-custody ADR named in ADR-001 §5 |
| Automation | Only after Pilot evidence that (a) the edge is realized within ±25% of modeled costs and (b) manual operation is the binding constraint |

---

## 3. Alternatives Considered

| Alternative | Gain | Cost / why not chosen as focus |
|---|---|---|
| Unhedged LP (current state) | Simple; no Binance leg | Directional and short-gamma at once; P&L dominated by token price; cannot isolate an edge. Kept as a benchmark |
| Funding carry first (ADR-001 order) | Cheapest infrastructure, highest prior (H-001 score 240) | Owner's decision differs. Partly retained: the hedge leg *is* a funding position, so H-001/H-002 data and results are reused |
| CEX market making | Same "provide liquidity" economics, one venue | Needs F3, L2/L3 capture, fee tiers we do not have (ADR-001 §1); lower prior for a newcomer |
| Hedge with options (short gamma offset) | Hedges convexity, not just delta | Options are an ADR-001 non-goal; option premium ≈ the LVR we try to earn; illiquid for alt underlyings; complexity |
| Hedge with spot margin borrow instead of perp | No funding exposure; spot index exact | Borrow rates and borrow availability vary, recall risk, often costlier than funding; margin liquidation risk remains. Kept as a sensitivity in the cost model |
| Uniswap V4 hooks (dynamic fees, LVR-capturing designs) | Pools designed to reduce LVR | Out of scope: new contract risk, enumeration not supported by tracker (SPEC-002), immature |
| Hedge on a DEX perp | Single custody domain on-chain | Liquidity, oracle and contract risk; not a stated preference; revisit later |

### Tradeoffs

| We gain | We pay |
|---|---|
| A focus the owner is motivated to learn and already has tooling for | Departs from the lowest-cost sequencing; new data model (on-chain) before the CEX core is built |
| An edge source (uninformed DEX flow) distinct from funding | Low prior; literature suggests fees often fail to cover LVR on major pools |
| Reuse of tracker decode and Binance data | Two custody domains; cross-venue liquidation risk |
| Measurement-first, cheap kill | The likely answer may be "not at our scale" |

---

## 4. Proposed Roadmap Amendment (for a follow-up edit; RESEARCH_ROADMAP.md is NOT edited here)

| Roadmap location | Old | New |
|---|---|---|
| Header `Related` | ADR-001 §2.3 … | Add ADR-005, H-2026-021 |
| §2 Guiding bet 1 | Risk premia before speed. Funding/carry first | Hedged LP first (ADR-005); funding carry as benchmark and hedge-cost input |
| §2 Guiding bet 2 | Mid-liquidity before majors | For LP: **majors only** (perp liquidity, manipulation resistance); mid-liquidity bet applies to CEX hypotheses |
| §3 Phase 1 rows | Venue selection; cost model per CEX venue; data and F0/F1 specs | Add: chain/pool selection method (H-021 shortlist); LP cost model (gas, pool fee tier, re-centering, perp fees, funding); DEX coverage spec (PF1, PF2); F0 and F1-LP simulator requirement spec (PF5) |
| §3 Phase 1 exit gate | Venues selected; Tier A registered | Add: H-021 pre-registration committed; ADR-002/ADR-003 amendments drafted |
| §3 Phase 2a | Funding Carry: H-001, H-002, H-005, H-003, H-010 | **Hedged LP Measurement**: H-021 first test → exploration → experiment of record; H-001/H-002 as benchmark; H-005 as risk overlay on hedge leg; H-003, H-010 deferred |
| §3 Phase 2a exit gate | Go/pivot/stop on carry | Go: H-021 passes Validation → Paper. Pivot: LP component negative but funding positive → revert to H-001 program. Stop: fees/LVR < threshold in all pools → record rejection, return to ADR-001 sequencing |
| §3 Phase 2b | Stat arb + Pilot of 2a winner | H-021 Paper (≥ 4 weeks) → Pilot (manual, §2.5); stat arb hypotheses deferred |
| §3 Phase 3 | Microstructure measurement | Deferred; self-capture limited to BNBUSDT/ETHUSDT top-of-book for hedge-cost calibration |
| §5 Dependencies table | CEX-only rows | Add rows PF1, PF2, PF4, PF5, PF6 with ADR references and "needed by" |
| §6 Risks | Carry competed, venue failure … | Add: cross-venue liquidation; contract/MEV risk; "edge exists but not at our scale"; solo-operator review weakness |
| §7 Success metrics | ≥ 8 hypotheses tested | Add: H-021 first test recorded (pass/kill) within Phase 2a; Pilot realized vs modeled LVR and costs within ±25% |

Other follow-up edits required: ADR-002 (DEX event types, block-time model, reorg policy, §2.9 coverage row); ADR-003 §2.6 (F1-LP tier row; family "Hedged AMM LP" minimum fidelity); RESEARCH_GOVERNANCE §2 (owner for the family) and §3.4 (family-specific rules); TOP_20 summary table (add H-021 row); proposed SPEC-003 (Pilot monitoring/alerts).

---

## 5. Development Rule Compliance

| Rule | Answer |
|---|---|
| Objective | Determine, cheaply and on recorded data, whether delta-hedged concentrated LP on eligible pools earns fees above LVR and all costs at the owner's scale, and only then run a bounded manual Pilot |
| Owner | Portfolio Owner (decider, strategy owner, Pilot operator). Systems Architect role: review. Because the owner is solo, RESEARCH_GOVERNANCE §4.4 separation is weak; mitigation: pre-registration committed to git before any data is examined, and an independent agent review against §5 red flags |
| Acceptance criteria | (1) Owner answers §6 Q1–Q4. (2) H-2026-021 registered with pre-registered criteria committed before the first test. (3) ADR-002/ADR-003 amendments and roadmap edits (§4) drafted. (4) First test completed with a recorded pass/kill. (5) No Pilot capital before Experiment and Validation gates pass and limits in §2.5 are agreed. (6) Pilot monitoring (PF6) operational and tested on a dry run before Pilot |

### 5.1 Failure modes

| # | Failure mode | Detection | Mitigation |
|---|---|---|---|
| FM1 | Fees systematically below LVR (edge absent) | First test fees/LVR per pool-month | Pre-registered kill K1; stop before building PF5 F1-LP |
| FM2 | Result is funding carry in disguise | P&L decomposition | K2: LP component must be positive alone |
| FM3 | Perp liquidated in a rally while gains sit on-chain | Margin ratio, liquidation distance alerts | Low leverage, isolated margin, buffer sized to stress move, pre-funded margin |
| FM4 | ADL removes hedge in a crash | Binance ADL indicator / position change | Monitor ADL queue; re-hedge procedure; size limits |
| FM5 | Hedge drift (sign or size error, stale target) | Net delta vs LP volatile amount | Band limits; reconciliation of target vs actual each check; two-step manual confirmation |
| FM6 | Prolonged out-of-range (no fees, full inventory on one side) | Range status, time out of range | 24h decision rule; one-sided re-entry ranges; re-center cost budget |
| FM7 | Stable side depegs | Stable vs USD reference (non-USDT market) | Native stables only; depeg alert 0.5%; exit plan |
| FM8 | Pool TVL/volume collapse or migration | 7d volume/TVL vs baseline | Review at −50%; universe re-screen monthly |
| FM9 | Re-centering swap sandwiched / high slippage | Realized vs quoted price | Slippage limits, private RPC where available (**VERIFY**), one-sided re-entry without swaps |
| FM10 | Smart-contract exploit or malicious approval | Protocol incident feeds; approval audit | Only V3 core contracts; revoke unused approvals; capital cap |
| FM11 | Basis between pool price and perp mark (manipulation, chain halt) | Pool vs Binance price deviation | Alert > 1%; pause re-centers during deviation |
| FM12 | Gas spike makes rebalancing uneconomic | Gas price vs budget | Gas budget per week; skip non-urgent actions |
| FM13 | Simulator too optimistic (share of liquidity, JIT, fee capture) | Pilot realized fees vs simulated | Share < 1% cap; Pilot ±25% gate; JIT share measured in data |
| FM14 | Deposit/withdrawal suspension on the bridge chain | Binance network status | Margin pre-funded; never rely on transfer during stress |
| FM15 | Operator unavailable (sleep, travel) | Last-check timestamp | Exchange-native stop orders; wider ranges; no positions during absence |
| FM16 | Trial count inflation / overfitting range parameters | Trial log vs grid | Pre-registered grid; DSR with trial accounting; holdout pools |

### 5.2 Monitoring requirements (Pilot; Paper uses same metrics on simulated fills)

| Metric | Source | Alert (default) | Frequency |
|---|---|---|---|
| Net delta = LP volatile amount − perp short, % of LP value | Tracker LP decode + Binance positions | > 10% warn, > 20% act | Each check; ≥ 4×/day manual |
| Range status, distance to bounds in σ, time out of range | Tracker `in_range`, ticks | Out of range; < 0.5σ(24h) to bound | Each check |
| Perp margin ratio, liquidation price distance | Binance USDⓈ-M | Distance < limit (§2.5) | Each check; exchange-side alert |
| Funding paid/received, cumulative and predicted | Binance income + premium index | Predicted funding negative > N intervals | Per funding interval |
| Running tally: fees, LVR estimate, hedge P&L, perp fees, gas, re-center cost, funding | PF5 + tracker | Weekly LP component < 0; realized vs modeled outside ±25% | Daily; weekly review |
| Pool TVL, volume, volume/TVL, fee APR | PF1 | −50% vs 30d baseline | Daily |
| Stable-side peg | Non-USDT reference market | > 0.5% deviation | Hourly |
| Pool price vs Binance mark | PF1 + PF3 | > 1% for > 5 min | Continuous when automated |
| Gas price vs budget | Chain RPC | Over weekly budget | Daily |
| Venue/network status (deposits, withdrawals, maintenance) | Binance announcements | Any suspension on used chain | Daily |

---

## 6. Open Questions for the Portfolio Owner

1. Capital range you would consider for a Pilot, and the maximum loss you accept on it.
2. Chains: BNB Chain plus which L2 (Arbitrum or Base)? Any chain you will not use?
3. Manual effort you can sustain: checks per day, and availability at night/weekends.
4. Jurisdiction: are Binance USDⓈ-M perps legally available to you? (Owner's responsibility; not advice.)
5. Gas and fee budget per month you consider acceptable.
6. Is learning/measurement an acceptable Pilot outcome even if net P&L is near zero?
7. Tax treatment of frequent LP and perp events in your jurisdiction (may affect net economics; not designed here).
