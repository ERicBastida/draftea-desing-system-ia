# Implementation Plan: Wallet and Bet Settlement Core

**Branch**: `001-wallet-bet-settlement` | **Date**: 2026-12-17 | **Spec**: [spec.md](./spec.md)

**Input**: Feature specification from `specs/001-wallet-bet-settlement/spec.md`. Every design
decision is recorded with its rationale in [`specs/design-log.md`](../design-log.md) (D-01..D-43).
That log is the source of truth: when this plan and the log disagree, the log wins and the plan is
fixed.

## Summary

A Go modular monolith (hexagonal inside each module) that owns bettors' money: deposits,
withdrawals, one-step synchronous bet placement (one ACID transaction decides and reserves, D-40), and
set-based settlement with versioned results and compensating corrections. Money lives in an
immutable double-entry ledger on Aurora PostgreSQL. It is split by `user_id` into 1,024 buckets
over 2 shards, so every money movement is one local ACID transaction. Global data (markets,
results, settlement runs, the bucket map, leases) lives in a small unsharded coordination store.
Events leave through a transactional outbox to SNS/SQS, behind a publisher port so that Kafka can
replace them later. Tamper evidence comes from a WORM copy (S3 Object Lock) and a daily NOM-151
seal. Region: AWS Mexico (Central).

## Technical Context

**Language/Version**: Go (latest stable release at project start; ≥ 1.24). D-34

**Primary Dependencies**:
- HTTP: Go `net/http` with its standard router.
- PostgreSQL: `pgx` v5, plus `sqlc` for typed queries and `goose` for migrations.
- Redis: `go-redis` v9. AWS: `aws-sdk-go-v2` for SNS, SQS and S3.
- Observability: OpenTelemetry (traces and metrics).
- Concurrency: `errgroup` with `SetLimit` for bounded worker pools.
- See [research.md](./research.md).

**Storage**:
- Aurora PostgreSQL I/O-Optimized:
  - 2 user shards (r8g.8xlarge writer + same-size standby each), 1,024 buckets by `user_id`. D-39
  - 1 coordination store (r8g.large pair). D-31
- Redis: versioned balances, market state. D-06
- S3 Object Lock (compliance mode, 5 years): WORM ledger copy and digests. D-29

**Testing**:
- Unit: `go test`, pure domain, no I/O.
- Integration: `testcontainers-go` (PostgreSQL ×3, Redis, LocalStack).
- Contract: JSON Schema checks for events, with a backward-compatibility check in CI.
- End-to-end: one per user story.
- Load: k6 against dev/staging.
- Concurrency/fault: race detector, plus fault-injection tests (kill a worker mid-chunk, duplicate
  and reorder inputs).

**Target Platform**: Linux containers on ECS (EC2 Graviton capacity providers), AWS `mx-central-1`. D-30, D-42

**Project Type**: Backend web service (modular monolith, several process types from one codebase).

**Performance Goals** (D-26, brief):
- Placement decision p99 < 400 ms, burst included (one synchronous step, D-40).
- 4k bets/s sustained, 12k/s for 60 s.
- 500k-bet market: 95% settled in 60 s, 100% in 5 min.
- Balance reads p99 < 100 ms at 240k reads/s.
- 99.95% availability.

**Constraints**:
- Lean write path: 8 rows per bet placed (one transaction, D-40), 7.8 per bet settled. D-37
- Write capacity assumption T1: 85k rows/s per shard writer.
- Alarm levels: WARN 60%, SPLIT 75%, SHED 90%.
- Money is `int64` minor units (no floats).
- The spendable balance never drops below 0.
- All infrastructure stays in Mexico.

**Scale/Scope**:
- 3M bettors, 400k concurrent.
- ~2.4B events per month.
- 5-year retention.
- 10x reached by moving buckets to new shards, with no redesign (`specs/capacity/ten_x.py`).

## Team and module ownership (constitution v1.1.0)

| Engineers | Module(s) | Owns (user stories / requirements) |
|---|---|---|
| Wallet ×3 (W1, W2, W3) | `ledger`, `wallet`, event schemas/backfill, audit archive | W1 ledger core, reversals, invariants, audit (US8). W2 deposits (US2), debt (US4), withdrawals (US6). W3 stake split, reads (US5), bonus, event schemas + backfill (US7), WORM + NOM-151 digest (FR-039) |
| Bet ×1 | `betting`, `markets` | Synchronous placement, odds tolerance, limits, past-post voids, catalog, suspensions, kill switch (US1, US9 market side) |
| Settlement ×1 | `settlement` | Results inbox, runs, barrier, set-based chunks, corrections (US3, US4 settlement side) |
| Platform/Infra ×1 | `platform`, outbox/relay, infra | Shard router, durable tasks, idempotency, admission control and load shedding, outbox and relay, consumer queues, reconciler framework, CI, IaC, observability (FR-038) |

Cross-module work is split into a **contract task**, owned by the module that provides the port,
and implementation tasks in each consuming module. No engineer takes tasks outside their module.
The bus factor of 1 for Bet and Settlement is mitigated by code review pairing: Wallet reviews
Settlement and Platform reviews Bet. Review is not ownership.

## Delivery conventions applied

- One task = one PR, about 15 files or fewer, delivered as GitHub stacked PR chains per module.
  Each PR builds and passes tests on its own.
- Every task states acceptance criteria. Every PR passes its local tests (unit + integration on
  local PostgreSQL) and is checked in dev before merge.
- Each user story ends with an end-to-end integration test task.
- Sequencing: the Platform foundations (shard router, idempotency, outbox, durable tasks) and the
  Ledger core go first, because every flow depends on them. After that, the module chains run in
  parallel against the agreed ports.

## Constitution Check

*GATE: checked before Phase 0 and re-checked after Phase 1.*

| Principle / gate | How the plan complies | Status |
|---|---|---|
| I. Immutable ledger | Double-entry `journal_entries` + `postings`, append-only (no UPDATE/DELETE grants, a trigger rejects changes). `account_balances` is a projection rebuilt from postings, and a daily invariant job proves the match. WORM copy for 5 years | PASS |
| II. End-to-end idempotency | Store-enforced unique keys: client idempotency key, PSP confirmation id, (bet_id, result_version), results inbox (market, version), deterministic event ids | PASS |
| III. Compensation, never mutation | Corrections reverse vN postings and apply vN+1. The shortfall goes to USER_DEBT (D-21) | PASS |
| IV. Operable by six | Datastores: Aurora PG (user shards + coordination), Redis, S3. Messaging: SNS/SQS. Every extra component has an ADR (see Complexity Tracking). No self-operated Kafka | PASS (justified) |
| V. Numbers before claims | `specs/capacity/*.py`. SLOs mapped to metrics in `docs/operations.md`. 10x break order and alarm thresholds in `ten_x.py` | PASS |
| VI. Events as a contract | Transactional outbox, at-least-once, deterministic ids, per-stream sequences, JSON Schema + CloudEvents, BACKWARD compatibility check in CI ([contracts/events.md](./contracts/events.md)) | PASS |
| Delivery conventions (v1.1.0) | Module ownership, stacked ~15-file PRs, acceptance criteria, local + dev, an end-to-end test per story (enforced in tasks.md) | PASS |
| Deliverable constraints | English, page limits, `src/` = thinnest risky slice (balance concurrency + write-capacity benchmark) | PASS |

Post-design re-check (after Phase 1): unchanged, **PASS**.

## Project Structure

### Documentation (this feature)

```text
specs/001-wallet-bet-settlement/
├── spec.md
├── plan.md              # this file
├── research.md          # Phase 0: technology choices with alternatives
├── data-model.md        # Phase 1: stores, tables, constraints, state machines
├── quickstart.md        # Phase 1: local/dev validation scenarios per user story
├── contracts/
│   ├── http-api.md      # bettor, PSP, provider and operator endpoints
│   └── events.md        # envelope, streams, catalog, compatibility rules
├── checklists/requirements.md
└── tasks.md             # Phase 2 (/speckit-tasks)
```

### Source Code (repository root)

```text
src/
├── go.mod
├── cmd/
│   ├── api/            # placement, reads, deposits, withdrawals, operator endpoints
│   ├── settlement/     # settlement workers
│   ├── ingestion/      # odds, markets, results, PSP webhooks
│   ├── relay/          # outbox relay per shard
│   └── reconciler/     # reconciler, invariant checks, WORM/NOM-151 digest
├── internal/
│   ├── ledger/         # Wallet team
│   ├── wallet/         # Wallet team
│   ├── betting/        # Bet team
│   ├── markets/        # Bet team
│   ├── settlement/     # Settlement team
│   ├── events/         # Platform: outbox, envelope, schemas, publisher port + SNS adapter
│   └── platform/       # Platform: shardrouter, durabletask, idempotency, admission, observability
│       (each business module: domain/ · app/ · ports/ · adapters/)
├── migrations/
│   ├── shard/          # per-user schema, applied to every shard
│   └── coordination/   # global schema
├── schemas/events/     # JSON Schemas, versioned (compat check in CI)
└── test/
    ├── integration/    # per module, testcontainers
    ├── e2e/            # one suite per user story
    ├── fault/          # kill/duplicate/reorder scenarios
    └── load/           # k6 scripts
deploy/                 # IaC (Terraform), one ECS service module per process type
```

**Structure Decision**: a single Go module under `src/` (the brief's optional code folder). Module
boundaries are enforced with `internal/` packages plus a dependency linter in CI
(depguard/go-arch-lint): a business module may import `platform` and `events`, and other business
modules only through their `ports` package. The single allowed shared transaction is
`betting` ↔ `ledger`, through a `UnitOfWork` port.

## Complexity Tracking

| Addition | Why needed | Simpler alternative rejected because |
|---|---|---|
| Second database cluster (coordination store) | Global data (markets, results, runs, bucket map, leases) does not belong to any user shard | Putting it in shard 1 couples global availability to one user shard and breaks when buckets move |
| 2 shards from day 1 | 170k rows/s at the same price as 1 × 16xl (140k), and the split path is exercised early (D-39) | One cluster sits at 77% at a 1x burst, at the split trigger from day 1 |
| Redis | 240k balance reads/s at p99 < 100 ms. The writers must not serve reads | Read replicas alone: lag and connection fan-in at that QPS |
| S3 Object Lock + NOM-151 | Tamper evidence against DBAs (Q5), plus legal evidence in Mexico | DB audit logs only: they detect who, not what, and a DBA can alter them |
| Own durable-task module | Lease + heartbeat + fence for 6 recurring jobs (D-32) | Temporal/Step Functions: another platform to operate, and lock-in plus per-transition cost |
