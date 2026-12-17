<!-- HARD LIMIT: 6 pages. -->
# Architecture

One deployable Go codebase (a modular monolith, hexagonal inside each module) running as several
process types, on Aurora PostgreSQL in AWS Mexico (Central). Money lives in an immutable
double-entry ledger. Every user's money and bets live in one place (a bucket of a shard), so each
money movement is a single local ACID transaction. Decision records: `docs/decisions/`.

## Context

```mermaid
flowchart LR
    Bettor([Bettor app]) -- "place bet, read balance,<br/>deposit, withdraw" --> WS[Wallet & Bet Settlement<br/>this system]
    WS -- "push: settled / voided /<br/>balance" --> Bettor
    Odds[Odds & markets<br/>providers] -- "webhooks: markets, odds,<br/>suspensions" --> WS
    Results[Results providers] -- "webhooks: results<br/>(versioned)" --> WS
    WS -- "pull API: reconcile<br/>missed results" --> Results
    PSP[Payment provider] -- "deposit / withdrawal<br/>webhooks" --> WS
    WS -- "payout requests" --> PSP
    KYC[KYC system] -- "verification status" --> WS
    WS -- "events (at-least-once,<br/>versioned schemas)" --> Teams[[Notifications · Risk/Fraud ·<br/>Analytics · Regulatory · Loyalty]]
    WS -- "WORM copy + daily<br/>NOM-151 seal" --> Audit[(Audit archive)]
```

Out of scope (brief): KYC itself, the PSP integration internals, odds calculation, the frontend
and the consumers' internals. We define what consumers receive and what they can rely on.

## Containers

```mermaid
flowchart TB
    subgraph Edge
        ALB[ALB + WAF on write/auth endpoints]
        GW[WebSocket / SSE gateway]
    end
    subgraph App["Go modular monolith (one image, EKS)"]
        API[API process<br/>placement in one tx, balance reads, deposits, withdrawals<br/>admission control + load shedding]
        SET[Settlement workers<br/>set-based chunks, lease + fencing]
        ING[Ingestion<br/>odds, markets, results inbox, PSP webhooks]
        REL[Outbox relay<br/>one per shard, durable task]
        REC[Reconciler + daily digest<br/>alerts only when money moves]
    end
    subgraph Data
        PROXY[RDS Proxy / PgBouncer]
        SH[(Aurora PG user shards x2<br/>1,024 buckets by user_id → 2 shards today<br/>accounts, ledger, bets, outbox)]
        CO[(Aurora PG coordination store<br/>markets, results inbox, settlement runs,<br/>bucket map, task leases)]
        RC[(Redis<br/>versioned balances, market state)]
    end
    SNS[[SNS standard topics → SQS per consumer]]
    S3[(S3 Object Lock<br/>compliance mode, 5 years)]

    ALB --> API
    API --> PROXY --> SH
    API --> RC
    API --> CO
    SET --> PROXY
    SET --> CO
    ING --> CO
    REL --> SH
    REL --> SNS
    SH -- CDC --> S3
    REC --> SH
    REC --> S3
    SNS --> GW
```

| Container | Owns | Scales by |
|---|---|---|
| API | Placement decided in one transaction (odds tolerance ±5%, conditional hold), reads, deposits, withdrawals, rate limits (10 bets/s per user), load shedding | Pods (stateless) |
| Settlement workers | Durable tasks per (run, shard), set-based chunks of 5k | Pods, bounded by the writer |
| Ingestion | Markets, odds, suspensions, versioned results inbox, PSP webhooks | Pods |
| Outbox relay | Publishes outbox rows with per-row state, retries, parks poison events | One per shard |
| Reconciler | Pull-API recovery (injected as late webhooks), ledger-vs-WORM check, NOM-151 digest | Durable tasks |
| User shards (2, r8g.8xlarge) | All per-user data; the only place money moves | Move buckets to a new shard (trigger: 75%) |
| Coordination store | Global, unsharded data | Small; vertical |

**Boundaries.** A bet and its money hold are written in one transaction on the user's shard (this
is why we chose a monolith over microservices). Global data (markets, results, settlement runs) is
never joined with user data in one transaction: settlement reads the run from the coordination
store and writes per shard, protected by a fence row in that shard. Balance reads come from
Redis (versioned) and may be stale; money decisions use only the conditional `UPDATE` in the
writer, never the read model.

## Sequence: bet placement (one synchronous step, D-40)

```mermaid
sequenceDiagram
    autonumber
    actor B as Bettor
    participant API
    participant RC as Redis (market state, odds)
    participant DB as User shard (writer)
    participant REL as Outbox relay
    B->>API: POST /bets (idempotency key, market, odds_seen, stake)
    API->>API: admission control (shed with 429 + Retry-After if over capacity), rate limit
    API->>RC: market OPEN? current odds within ±5%?
    API->>DB: BEGIN (statement timeout 2 s)
    API->>DB: UPDATE balances SET available = available − stake WHERE available ≥ stake
    alt enough funds and market/odds OK
        API->>DB: INSERT bet ACCEPTED, journal entry + postings (AVAILABLE → HELD), outbox row
    else insufficient funds / odds moved / market closed
        API->>DB: INSERT bet REJECTED(reason), outbox row (no money moves)
    end
    API->>DB: COMMIT (unique idempotency key: a retry returns the original outcome)
    API-->>B: 201 ACCEPTED or 422 REJECTED (p99 < 400 ms)
    REL->>DB: read PENDING outbox rows, publish, mark PUBLISHED (batched)
```

The bettor gets the decision in the response: there is no pending state. The market check reads
the cache, so a bet can be accepted just before a suspension reaches us. When the suspension
arrives, bets on that market accepted less than the in-flight window (~1 s) earlier are VOIDED as
past-post and their stake is released (conservative rule, D-40).

A retried request with the same idempotency key returns the original bet. Two concurrent bets
cannot both spend the same balance: the conditional `UPDATE` serializes them on the balance row
(row lock), and the loser is rejected. Bonus funds are spent after real funds, and settlement
splits winnings proportionally.

## Sequence: settlement

```mermaid
sequenceDiagram
    autonumber
    participant P as Results provider
    participant ING as Ingestion
    participant CO as Coordination store
    participant DB as User shard(s)
    participant W as Settlement worker
    P->>ING: result (market, result_id, version)
    ING->>CO: INSERT into results inbox (unique market+version) → 200
    ING->>CO: version newer? market RESOLVED(vN), fence older run, create run(vN)
    Note over CO: one active run per market (unique constraint)
    ING->>DB: market closed; void past-post bets (accepted < N ms before close)
    W->>DB: barrier: void sweep done and closed_at + 2 s elapsed (no placement tx in flight)
    W->>CO: create one task per shard; acquire lease (token t)
    W->>DB: bump settlement_fence(run) to t
    loop chunks of 5k bets, WHERE settled_version < vN
        W->>DB: BEGIN; check fence = t (row lock)
        W->>DB: set-based postings (HELD → HOUSE or → AVAILABLE), balances
        W->>DB: bets SETTLED(vN), outbox bet.settled (full state for vN)
        W->>DB: COMMIT (unique (bet_id, result_version) blocks double payment)
        W->>CO: heartbeat (renew lease)
    end
    W->>CO: mark shard done (idempotent); last shard → run COMPLETE → market.settled
```

A correction (version vN+1) creates a new run. It reverses the vN postings and applies vN+1 (a
compensation, never a mutation). A shortfall goes to the user's debt account. During a placement
burst, settlement only uses spare writer capacity.

## Sequence: failure case — settlement worker dies mid-run

```mermaid
sequenceDiagram
    autonumber
    participant W1 as Worker 1 (token 7)
    participant CO as Coordination store
    participant DB as User shard
    participant W2 as Worker 2
    W1->>DB: chunk 3 committed (fence = 7)
    W1--xCO: heartbeat stops (GC pause / network partition)
    Note over CO: lease expires
    W2->>CO: acquire lease → token 8
    W2->>DB: bump fence to 8
    W2->>DB: resume: WHERE settled_version < vN (progress is in the data, no cursor)
    W1->>DB: wakes up, tries to commit chunk 4
    DB-->>W1: fence = 8 ≠ 7 → ROLLBACK, worker stops
    W2->>DB: chunks 4..n committed
    W2->>CO: shard done
```

Covered by the same mechanism: a crash inside a chunk (rollback, nothing applied), a duplicate
result webhook (inbox unique key), a result arriving while an older version is still running
(the old run is fenced, and `settled_version < vN` prevents applying a stale version over a newer
one), and a lost result (the reconciler pulls it and injects it as a late webhook).

## Code organization

```
cmd/            api, settlement, ingestion, relay, reconciler               (one binary per process type)
internal/
  ledger/       accounts, journal entries, postings, balance projection, invariants
  wallet/       deposits, withdrawals, holds, debt, bonus split
  betting/      placement, odds tolerance, limits, past-post voids
  markets/      catalog, odds cache, suspensions, results inbox
  settlement/   runs, set-based chunks, corrections
  events/       outbox, envelope (CloudEvents), schemas, publisher port
  platform/     shard router (bucket map), durable tasks (lease, heartbeat, fence),
                idempotency keys, admission control, observability
  each module:  domain/ (pure rules) · app/ (use cases) · ports/ · adapters/ (postgres, redis, sns)
```

- **Modules by business context, hexagonal inside.** Every module has an owner and a boundary
  enforced in CI (Go `internal/` packages plus a dependency linter). The domain has no
  infrastructure imports, so money rules are unit-tested without a database.
- **One explicit coupling:** `betting` and `ledger` share a unit of work, so placement is one ACID
  transaction. This is the price of the monolith and the one thing an extraction would redesign.
- **Ports keep swaps local:** SNS → Kafka is a new publisher adapter. The envelope and partition
  keys are already transport-neutral.
- **Patterns used:** modular monolith, hexagonal, double-entry ledger, transactional outbox,
  idempotent consumer, idempotency keys, version guard, lease + fencing token (durable tasks),
  set-based batching, cache-aside with versioned balances, CQRS-lite, admission control.
- **Considered and left out:** microservices, event sourcing, sagas, a separate read database,
  Aurora Limitless, DynamoDB. The reasons are in `docs/decisions/`.
