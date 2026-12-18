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
    subgraph App["Go modular monolith (one image, ECS on EC2)"]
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
| API | Placement decided in one transaction (odds tolerance ±5%, conditional hold), reads, deposits, withdrawals, rate limits (10 bets/s per user), load shedding | ECS tasks (stateless) |
| Settlement workers | Durable tasks per (run, shard), set-based chunks of 5k | ECS tasks, bounded by the writer |
| Ingestion | Markets, odds, suspensions, versioned results inbox, PSP webhooks | ECS tasks |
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

## What we chose not to build, and what we left unsolved (brief Q9)

Each row says what we chose instead, what that costs us, and what would make us revisit it. The
full Spanish working sheet, with the owner's reasoning, is `specs/o24-not-built.tsv`.

**Not built**

| Not built | Instead | What it costs us | Revisit when |
|---|---|---|---|
| Microservices; network calls between modules | Modular monolith; in-process calls through ports | No independent scaling, deploy or fault isolation per module | A module's scaling, availability or release needs cannot be met inside the monolith |
| Kafka / MSK | SNS + SQS standard, publisher behind a port | No long replay, log retention or stream processing | Long replay, consumers rebuilding from scratch, stream processing, or volume past the SNS quota (~10x) |
| Another cloud or multi-cloud | AWS, Mexico region | Lock-in to AWS services | Total cost, regulation or regional availability favor another platform |
| 8 shards from day one | 2 × r8g.8xlarge from day one, 1,024 buckets, routing ready to move buckets (D-39) | Less margin for unforeseen peaks; splits when capacity runs short | Sustained WARN (60%): start planning the split |
| One big vertical writer | 2 shards at the same price | Run 2 shards from day one | T068 shows one writer holds burst + settlement with margin |
| Infrastructure per special event | Same database; load shedding and priorities | A hot event can affect everything if the writer saturates | Sustained degradation that caching and admission control cannot fix |
| 2× capacity paid 24/7 | Load shedding on new bets; settlement keeps a reserved capacity floor | Some bettors get "high demand, retry" in extreme peaks; settlement may slow down (within 5 min) | Shedding fires often, SLOs are missed, or the business rejects refusing bets |
| Distributed SQL (Limitless, Cockroach, Spanner) | Provisioned Aurora PostgreSQL with our own sharding | We build and maintain routing, buckets, splits and cross-shard coordination | Running our own sharding costs more, or is more complex, than a managed distributed option |
| DynamoDB | PostgreSQL for everything | No managed horizontal scaling; partitioning and indexes are our job | Benchmarks show Postgres misses targets and a bounded pattern justifies a second store |
| Event sourcing | Immutable double-entry ledger | No generic rebuild of every aggregate's history | Audit or debugging needs history the ledger does not hold |
| Saga or orchestrator (Temporal, Step Functions) | Local ACID transactions + our durable tasks | We own leases, retries, heartbeats, fencing, recovery | Distributed workflows multiply, or our engine costs more than adopting one |
| Separate read database (full CQRS) | Projections + versioned cache | Complex reads still hit the main database; projections lag | Read volume or complexity affects the writer |
| Two-phase placement (202 PENDING + async acceptance) | One synchronous transaction (D-40) | No fast acknowledgement when the DB is slow; one commit per bet | T068 shows commit latency breaks the p99, or live markets need a bet delay |
| Authoritative balance or distributed locks in Redis | Conditional `UPDATE` in Postgres; Redis is a cache | Strongly consistent reads must hit the database | Authoritative reads saturate the database (optimize the query first) |
| SNS/SQS FIFO | Standard topics + per-stream sequences | Consumers handle duplicates and out-of-order events | A consumer needs strict order and independent FIFO groups can carry its volume |
| Exactly-once delivery | At-least-once, stable ids, idempotent consumers | Consumers keep processing state and tolerate duplicates | A business need that idempotency and reconciliation cannot meet |
| Total order of a market's events | Order per stream and per result version | A consumer needing a global order must coordinate itself | A consumer or regulator requires a total order with a defined scope |
| Managed schema registry | Schemas in Git, compatibility checked in CI | No catalog, discovery or runtime validation | More teams and producers, or runtime governance needed |
| Hash chain per entry / QLDB | WORM copy (S3 Object Lock) + daily NOM-151 seal | No cryptographic link between entries | Audit or regulation requires per-entry cryptographic proof |
| Outbox with a cursor + failures table | State per row (D-35) | More updates and storage per event; cleanup needed | Pending rows or scan cost become a measured bottleneck |
| API Gateway and WAF on all traffic | ALB + WAF on write and auth endpoints | No per-client quotas or central API policies | Many API consumers, per-client quotas or central auth |
| EKS (Kubernetes) / Lambda | ECS on EC2 Graviton (D-42); orchestrator-agnostic images and config | Less fine-grained scaling (Karpenter, KEDA), smaller ecosystem, more AWS lock-in | Portability, operators or fine scaling needed, or a team that can run Kubernetes on-call; the migration can be outsourced |
| Aurora Serverless v2 | Provisioned instances, sized by benchmark | Less elasticity; idle capacity off-peak | Load variability or idle cost justify serverless, or the SLOs are missed |
| JVM languages | Go | Fewer libraries in some integrations | A concrete ecosystem, hiring or productivity need |
| Reconciliation that moves money | The reconciler detects and alerts; corrections need approval | Slower resolution, human time | A bounded set of frequent, deterministic cases with authorization and audit controls |
| Automatic shard rebalancing | Split triggered by an operator, run as a durable task | Slower redistribution, operator work | Splits become frequent or imbalance affects capacity or SLOs |

**Left unsolved (accepted risks)**

| Risk | Current stance | Impact | Resolve |
|---|---|---|---|
| Regional DR (one AWS region in Mexico) | Multi-AZ + protected backups | A regional outage stops service until restored elsewhere; RTO/RPO not guaranteed | Before production, once residency rules are known |
| Real write capacity (no benchmark) | T1: 85k rows/s per 8xl, full write path | Under-sizing, missed p99, backlog in peaks | Before production and on any load or schema change (T068) |
| Settlement SLO when a result lands in a burst | Reserved settlement floor (5-min bound); new bets shed first under contention | Settlement or placement latency may degrade in extremes | When load tests or real metrics show missed targets |
| Cache hot key on a viral market at 10x | Local cache, TTL with jitter, singleflight, concurrency limits | Stampede, latency, unexpected load on Redis or Postgres | When per-key metrics show concentration that threatens SLOs |
| SNS publish quota (30k msg/s) already reached at 1x | Raise the quota before launch; the relay applies backpressure and keeps events | Event propagation lags if the quota is short | When projected or measured throughput nears the limit, or outbox age passes its threshold |
