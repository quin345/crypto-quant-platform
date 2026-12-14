# Conceptual data model

What the portfolio system knows about, in business terms: no keys, no types, no storage. [LOGICAL.md](LOGICAL.md) gives each entity
its identifier and attributes; [PHYSICAL.md](PHYSICAL.md) maps them to files. Items added by SPEC-003 are marked **(SPEC-003)**.

## Subject areas

1. **Holdings:** where the owner's assets are and what they are worth.
2. **Trades and transactions:** every economic event that changed a holding, with its legs.
3. **Positions:** liquidity positions and perpetual futures positions.
4. **Market data:** prices and rates used to value things.
5. **Collection and quality:** what was fetched, when, from where, and what is missing.

## Entities

| Entity | Meaning |
| --- | --- |
| Venue | Binance, or a blockchain network (Ethereum and other EVM chains, Solana **(SPEC-003)**) |
| Account | A place that holds assets: a Binance wallet (spot, funding, USD-M futures, earn, Dual Investment) or a wallet address on a network |
| Asset | A coin, token, native gas token, fiat currency, perpetual contract, or NFT |
| Economic event | One thing that happened: a trade, a transfer, a deposit, a withdrawal, a swap, a reward, a funding payment, a fee |
| Leg | One signed movement of one asset in one account that is part of an economic event |
| Order | An instruction to trade on the exchange, with its fills |
| Fill | One execution of an order |
| Position | A holding that is more than a balance: a liquidity position or a perpetual futures position |
| Balance | The quantity of an asset in an account at a time |
| Holdings snapshot | The valued set of all balances at the time of a run |
| Price | The price of an asset at a time, from a named source |
| Rate | The advertised yield of an earn product at a time |
| Counterparty | The other side of a movement: a protocol, a contract, an exchange, an address |
| Matched movement | Two events that are one movement of the owner's own money, such as a Binance withdrawal and a wallet deposit **(SPEC-003)** |
| Cost | A fee: trading fee, withdrawal fee, or gas |
| Realised result | Profit or loss from closing a trade or position, on an analytics basis (not tax) **(SPEC-003)** |
| Collection run | One execution of the collectors |
| Raw record | One stored response from a source in a run |
| Coverage record | A statement about a planned fetch window: fetched, empty, truncated, failed, unsupported, skipped |
| Data issue | Something the normalizer could not interpret |

## Relationships

- A Venue has many Accounts. An Account holds many Assets through Balances.
- An Economic event has one or more Legs. Each Leg is in one Account and moves one Asset. Each Leg has a role: principal, counter, fee, reward, funding, or profit and loss.
- A trade Economic event is made of the Legs of one or more Fills. An Order has many Fills.
- A Collection run produces many Raw records. Each Raw record gives rise to zero or more Legs, Balances, Positions, Prices, Rates, Coverage records and Data issues, and every one of them points back to its Raw record.
- A Collection run produces one Holdings snapshot, which values Balances using Prices.
- A Matched movement joins the Legs of two Economic events on different Venues.
- Costs and Realised results are derived from Legs.

## Entity-relationship diagram

```mermaid
erDiagram
    VENUE ||--o{ ACCOUNT : has
    ACCOUNT ||--o{ BALANCE : holds
    ASSET ||--o{ BALANCE : "is held as"
    ACCOUNT ||--o{ LEG : "moves in"
    ASSET ||--o{ LEG : "is moved by"
    ECONOMIC_EVENT ||--|{ LEG : "is made of"
    ORDER ||--o{ FILL : "is executed by"
    FILL }o--|| ECONOMIC_EVENT : "forms"
    COUNTERPARTY ||--o{ LEG : "is other side of"
    MATCHED_MOVEMENT ||--|{ ECONOMIC_EVENT : joins
    ECONOMIC_EVENT ||--o{ COST : incurs
    ECONOMIC_EVENT }o--o| REALISED_RESULT : "closes into"
    COLLECTION_RUN ||--o{ RAW_RECORD : produces
    RAW_RECORD ||--o{ LEG : "yields"
    RAW_RECORD ||--o{ BALANCE : "yields"
    RAW_RECORD ||--o{ POSITION : "yields"
    RAW_RECORD ||--o{ PRICE : "yields"
    RAW_RECORD ||--o{ RATE : "yields"
    RAW_RECORD ||--o{ DATA_ISSUE : "raises"
    COLLECTION_RUN ||--o{ COVERAGE_RECORD : reports
    COLLECTION_RUN ||--|| HOLDINGS_SNAPSHOT : produces
    HOLDINGS_SNAPSHOT }o--o{ BALANCE : values
    PRICE }o--o{ HOLDINGS_SNAPSHOT : "values with"
    ACCOUNT ||--o{ POSITION : holds
```

## Not in the model

Tax lots, tax reporting, orders that were never filled, market-wide data, and any other person's data.
