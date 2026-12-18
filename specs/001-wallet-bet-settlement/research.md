# Research: Wallet and Bet Settlement Core

Phase 0 output. The architectural decisions themselves are in `specs/design-log.md` (D-xx). This
file resolves the implementation-level choices the plan needs. No `NEEDS CLARIFICATION` remains.
Items marked **[verify]** are assumptions to confirm in the first sprint.

## R-01 Language and runtime
- **Decision**: Go, latest stable at project start (≥ 1.24). D-34
- **Rationale**:
  - The owner's experience.
  - Goroutines and bounded pools (`errgroup.SetLimit`) fit settlement chunks, relays and per-request work.
  - Single static binaries are simple to run on ECS.
- **Alternatives**: Kotlin/JVM (mature ecosystem, heavier runtime, team ramp-up), Rust (safety,
  slower delivery for 6 people).

## R-02 PostgreSQL access
- **Decision**: `pgx` v5 (native protocol, batch and `COPY` support for set-based settlement),
  `sqlc` for typed queries from SQL, `goose` for versioned migrations applied per shard and to the
  coordination store.
- **Rationale**: Settlement and acceptance are set-based SQL. An ORM would hide the conditional
  `UPDATE` that is our money guarantee.
- **Alternatives**: GORM (hides SQL, weak at set-based ops), raw `database/sql` (no batch/pipeline
  support), Atlas (good declarative diffs; goose is simpler to review in small PRs).

## R-03 Connection pooling
- **Decision**: RDS Proxy in front of each shard writer and the coordination store, plus a
  bounded `pgxpool` per process.
- **Rationale**: Connection fan-in is break #3 at 10x (ten_x.py). The proxy also shortens the
  failover reconnect time. **[verify]** that RDS Proxy is available in mx-central-1; otherwise use
  PgBouncer as a sidecar.
- **Alternatives**: PgBouncer self-run (one more thing to operate), no pooler (fails early).

## R-04 Shard routing
- **Decision**: `bucket = hash(user_id) mod 1024`. The bucket → shard map lives in the coordination
  store and is cached in-process with a version (refreshed on change, re-checked on a
  `bucket_moved` error). D-18, D-39
- **Rationale**: Moving a bucket is a durable task: freeze the bucket, copy it, flip the map,
  unfreeze. The code is the same at 2 shards and at 11.
- **Alternatives**: consistent hashing (harder to reason about moves), Citus/Limitless (rejected
  in O-17).

## R-05 Durable tasks
- **Decision**: Own `platform/durabletask` with a lease row (coordination store), a heartbeat,
  a fencing token checked inside each shard's transaction (`settlement_fence`/`task_fence` rows),
  idempotent steps and a done marker. D-32
- **Alternatives**: Temporal / Step Functions (rejected: operational cost, lock-in), SQS
  visibility timeout (no fencing).

## R-06 HTTP and push
- **Decision**: `net/http` with the standard router for the API. A WebSocket gateway fed by an
  internal SQS queue (bet decisions, balance changes). SSE as a fallback.
- **Rationale**: Push replaces polling, which is the largest risk to the decision latency (O-01).
- **Alternatives**: gRPC to clients (no browser support), polling (adds up to 1 s).

## R-07 Messaging
- **Decision**: SNS standard topics plus one SQS queue per consumer team, behind
  `events.Publisher`. PublishBatch of 10. **[verify]** the SNS quota in mx-central-1; request an
  increase before launch (the 30k msg/s default is exceeded at a 1x burst).
- **Alternatives**: Kafka/MSK (O-25, open ADR: cheaper at 10x, needs skills), Kinesis.

## R-08 Event schemas
- **Decision**: JSON Schema (draft 2020-12) per event type and version, a CloudEvents 1.0
  envelope, schemas in `src/schemas/events`, and a CI compatibility check (BACKWARD) with a JSON
  Schema diff tool. D-33
- **Alternatives**: Avro/Protobuf with a registry (better for Kafka; migrate if O-25 chooses Kafka).

## R-09 Cache
- **Decision**: Redis (ElastiCache), cache-aside with a monotonic balance version. Invalidate
  after commit (from the outbox relay), keep a TTL as a safety net, and only ever replace a cached
  value with a higher version. Market state and odds live in an in-process cache fed by ingestion.
  D-06, O-22
- **[verify]** ElastiCache availability and node types in mx-central-1.

## R-10 Tamper evidence pipeline
- **Decision**: Logical replication (CDC) of `journal_entries`/`postings` into Firehose and then S3
  Object Lock (compliance, 5 years). A daily job computes a per-shard digest (Merkle root over the
  day's entries) and compares it with the WORM copy. The digest is sealed through an accredited
  NOM-151 PSC API. D-29
- **[verify]** Firehose/DMS availability in mx-central-1 and PSC API pricing.

## R-11 Load shedding / admission control
- **Decision**: An adaptive concurrency limit per shard in the API, driven by writer commit
  latency, in-flight placement transactions and replica lag. Above 90% of shard capacity, new bets
  are refused with 429 + Retry-After. A priority order is fixed (D-38).
- **Alternatives**: static rate limit (does not react to real capacity), queue everything (breaks
  the decision SLO and memory).

## R-12 Testing strategy
- **Decision**:
  - Unit tests on pure domain packages.
  - Integration tests with `testcontainers-go`: 2 shards + coordination PostgreSQL, Redis,
    LocalStack.
  - Fault tests for crash mid-chunk, zombie worker, duplicate and reordered inputs.
  - One end-to-end suite per user story.
  - k6 load tests in dev/staging for SC-001..SC-004 and SC-008.
  - A write-capacity benchmark replaces assumption T1.
- **Local**: `docker compose` with the same topology. **Dev**: an ephemeral set of ECS services per PR stack.

## R-13 Infrastructure and CI
- **Decision**: Terraform for AWS, one ECS service module per process type (D-42). Images and config stay orchestrator-agnostic so a later move to EKS is mechanical.
- **CI** (GitHub Actions) runs, in order:
  1. lint (golangci-lint, depguard boundaries, a no-float-money rule)
  2. unit tests
  3. integration tests
  4. schema compatibility check
  5. a dev deploy for each PR in a stack
- **Rationale**: Stacked PRs need each PR to build and be testable on its own.
