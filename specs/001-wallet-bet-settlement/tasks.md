---
description: "Task list for the Wallet and Bet Settlement Core, by user story and by module chain"
---

# Tasks: Wallet and Bet Settlement Core

**Input**: `specs/001-wallet-bet-settlement/` (plan.md, spec.md, research.md, data-model.md,
contracts/, quickstart.md). The decisions behind each task are in `specs/design-log.md`.

**Tests**: requested (constitution v1.1.0). Every task ships its own unit/integration tests, and
every user story closes with an end-to-end task.

## Conventions (constitution v1.1.0, Engineering Delivery Conventions)

- **Format**: `- [ ] T### [P?] [US?] (OWNER · chain/NN) description with path`, then `AC:` lines.
- **Owner = module chain.** An engineer only takes tasks from their own chain:

  | Chain | Engineer | Modules | Scope |
  |---|---|---|---|
  | `plt` | Platform/Infra | platform, events (outbox/relay), deploy | Router, durable tasks, outbox/relay, consumer queues, shedding, reconciler framework, CI/IaC, load tests |
  | `w1` | Wallet 1 | ledger | Ledger core, postings, reversals, invariants, audit |
  | `w2` | Wallet 2 | wallet (money in/out) | Deposits, withdrawals, KYC gate, debt, correction window |
  | `w3` | Wallet 3 | wallet (balances, bonus), events (schemas, backfill), audit archive | Stake split, read model, cache, push, bonus, event schemas, backfill, WORM pipeline, NOM-151 digest (Platform reviews the IaC parts) |
  | `bet` | Bet | betting, markets | Catalog, odds, synchronous placement, limits, past-post voids, suspension, barrier |
  | `set` | Settlement | settlement | Results inbox, runs, chunks, throttle, corrections |

- **One task = one PR**, touching about 15 files or fewer (generated code, lock files and fixtures
  excluded). Tasks in a chain are stacked: `chain/NN` is based on `chain/NN-1` (GitHub stacked
  PRs). Each PR builds and passes CI on its own.
- **Definition of Done (every task)**:
  1. Its AC are met by automated tests.
  2. `make test it` passes locally.
  3. It is deployed to its dev environment and the related `make e2e` subset passes there.
  4. It is reviewed by the review pair (plan.md).
- **Cross-module work**: the providing module first ships a *contract* task (port interface +
  in-memory fake). Consumers code against the fake until the adapter lands.
- `[P]` = can run in parallel with the other `[P]` tasks of the same phase (different chain, no
  unmet dependency).

---

## Phase 1: Setup (shared infrastructure)

**Purpose**: a repository and environments where every chain can open stacked PRs from day 1.

- [ ] T001 (PLT · plt/01) Create the Go module and skeleton per plan.md in `src/go.mod`, `src/cmd/{api,settlement,ingestion,relay,reconciler}/main.go`, `src/internal/*/doc.go`, `Makefile`
  - AC: `make build` produces 6 binaries. `go vet ./...` is clean. Each binary starts and exposes `/healthz`.
- [ ] T002 (PLT · plt/02) Local topology in `deploy/local/docker-compose.yml`: 2 PostgreSQL shards, coordination PostgreSQL, Redis, LocalStack (SNS/SQS/S3), fake PSP and fake provider
  - AC: `make up` is healthy in under 2 min. `make down` leaves no state behind.
- [ ] T003 (PLT · plt/03) CI in `.github/workflows/ci.yml` and `src/.golangci.yml`: lint, depguard module boundaries, a forbidden-`float` rule for money types, unit and integration jobs
  - AC: a PR that imports `internal/betting/domain` from `internal/settlement` fails CI. A `float64` money field fails lint. The pipeline runs in under 10 min.
- [ ] T004 (PLT · plt/04) Dev environment in `deploy/terraform/dev/` and `deploy/terraform/modules/ecs-service/`: Aurora (2 small shards + coordination) in mx-central-1, ElastiCache, SNS/SQS, S3 bucket with Object Lock, one ECS service module per process (orchestrator-agnostic: env config, health checks, SIGTERM), ephemeral services per PR
  - AC: opening a PR deploys its services and runs a smoke test. Closing the PR destroys it. The Object Lock bucket rejects a delete from an admin role.

---

## Phase 2: Foundational (blocking prerequisites)

**⚠️ No user-story task starts before its dependencies here are merged.**

- [ ] T005 (PLT · plt/05) Migrations framework (goose) applied to every shard and the coordination store in `src/internal/platform/db/` and `src/migrations/{shard,coordination}/0001_init.sql`
  - AC: `make migrate` applies identically to both shards. A re-run is a no-op. A failed migration stops before reaching the second shard.
- [ ] T006 (PLT · plt/06) Shard router in `src/internal/platform/shardrouter/`: `bucket = hash(user_id) mod 1024`, a cached map with version (data-model.md `bucket_map.bucket`, `bucket_map.shard_id`, `bucket_map.state`, `bucket_map.version`), one pool per shard through RDS Proxy (research R-03/R-04)
  - AC: a user always resolves to the same shard. A FROZEN bucket returns a retryable error. A map version bump refreshes the cache within 1 s.
- [ ] T007 (PLT · plt/07) Unit of work in `src/internal/platform/uow/`: one transaction on a user's shard, shared by every module port called within it
  - AC: an error in any participant rolls back all writes. A test proves that betting and ledger writes commit together or not at all.
- [ ] T008 (PLT · plt/08) Idempotency middleware and store in `src/internal/platform/idempotency/`, per contracts/http-api.md
  - AC: a replay returns a byte-identical response. The same key with a different payload returns 422. Concurrent replays create one record.
- [ ] T009 (PLT · plt/09) Observability in `src/internal/platform/observability/`: OTel traces, RED metrics per endpoint, writer rows/s and commit latency per shard (inputs to the alarms in `ten_x.py`)
  - AC: the dev dashboard shows rows/s per shard and the p99 per endpoint. Traces link API → shard transaction → relay.
- [ ] T010 (PLT · plt/10) Durable tasks in `src/internal/platform/durabletask/` (data-model.md `durable_tasks.lease_until`, `durable_tasks.token`, `task_fence.token`): lease, heartbeat, fence bump in the target shard, idempotent steps, done marker
  - AC:
    - When the lease expires, a second worker takes over with token + 1.
    - A commit carrying the old token is rejected in the shard.
    - A fault test (pause worker 1, resume after takeover) shows no double step.
- [ ] T011 (PLT · plt/11) Outbox writer in `src/internal/events/outbox/` (data-model.md `outbox.event_id`, `outbox.sequence`, `outbox.status`, `stream_sequences.last_sequence`): CloudEvents envelope, deterministic uuidv5 ids, gapless per-stream sequence inside the unit of work
  - AC: a rolled-back transaction leaves no outbox row. 50 concurrent transactions on one stream produce sequences 1..50 with no gaps. The same business fact yields the same id.
- [ ] T012 (PLT · plt/12) Publisher port + SNS adapter + relay in `src/internal/events/relay/` and `src/cmd/relay/`: one relay per shard as a durable task, PublishBatch of 10, batched status updates, poison event → FAILED after N attempts plus an alert (D-35)
  - AC: killing the relay mid-batch loses no event (at-least-once). A poison event is parked and later events still flow. The UPDATE count per batch is 1.
- [ ] T013 (PLT · plt/13) Schema registry folder and CI compatibility check in `src/schemas/events/` and `.github/workflows/schemas.yml`
  - AC: removing or retyping a field fails CI. Adding an optional field passes.
- [ ] T014 [P] (W1 · w1/01) Ledger schema in `src/migrations/shard/0002_ledger.sql` (data-model.md `accounts.kind`, `accounts.currency`, `journal_entries.idempotency_key`, `journal_entries.reverses_entry_id`, `postings.amount`, `account_balances.balance`, `account_balances.version`): append-only trigger, revoked UPDATE/DELETE, deferred balanced-entry check, `CHECK balance >= 0`
  - AC: UPDATE/DELETE on `journal_entries` or `postings` raises and is logged. An unbalanced entry fails at commit. A negative USER_AVAILABLE is impossible.
- [ ] T015 [P] (W1 · w1/02) Ledger domain in `src/internal/ledger/domain/`: Money (int64 + currency), Entry, Posting, the balanced rule, one documented rounding rule (round down to the minor unit, remainder to HOUSE)
  - AC: property tests show every entry sums to 0 per currency. Mixing currencies is a compile-time or validation error. The rounding examples are documented in tests.
- [ ] T016 (W1 · w1/03) **Contract**: `ledger.Poster` port in `src/internal/ledger/ports/` (Hold, Release, Credit, Debit, Reverse, all idempotent by key) plus an in-memory fake
  - AC: the port is approved by the bet, set, w2 and w3 owners (PR review). The fake passes the same contract test suite as the real adapter.
- [ ] T017 (W1 · w1/04) Postgres adapter for `ledger.Poster` in `src/internal/ledger/adapters/postgres/`: conditional `UPDATE ... WHERE balance >= stake` plus entry and postings within the unit of work
  - AC: a race test with 100 concurrent 70-holds on a 100 balance has exactly 1 success. The contract suite passes. A replayed key creates no second entry.
- [ ] T018 [P] (BET · bet/01) **Contract** + schema: markets in `src/migrations/coordination/0002_markets.sql` (data-model.md `markets.status`, `markets.visible_from`, `markets.visible_to`, `markets.max_stake`, `markets.kill_switch`, `markets.odds_updated_at`) and the `markets.State` port in `src/internal/markets/ports/`
  - AC: only the transitions SCHEDULED→OPEN→SUSPENDED⇄OPEN→CLOSED→RESOLVED are allowed. A market outside its visibility window reads as not visible.

**Checkpoint**: Router, unit of work, outbox, durable tasks and ledger are merged. All chains can
now work in parallel.

---

## Phase 3: User Story 1 — Place a bet with an instant answer and guaranteed funds (P1) 🎯 MVP

**Goal**: decision in the response, p99 < 400 ms, no double spend (one synchronous step, D-40).
**Independent test**: quickstart `e2e/us1_placement`.

- [ ] T019 [P] [US1] (BET · bet/02) Odds and market ingestion in `src/internal/markets/app/ingest.go`, `src/internal/markets/adapters/http/provider.go` and `src/cmd/ingestion/`, with an in-process price view per instance
  - AC: an odds webhook is visible to intake within 50 ms locally. A duplicate `(market_id, odds_version)` is ignored. An older version never overwrites a newer one.
- [ ] T020 [US1] (BET · bet/03) Bets schema and state machines in `src/migrations/shard/0003_bets.sql` and `src/internal/betting/domain/` (data-model.md `bets.idempotency_key`, `bets.placement_status`, `bets.reject_reason`, `bets.received_at`, `bets.stake_real`, `bets.stake_bonus`, `bets.odds_seen`, `bets.odds_accepted`, `bets.settlement_status`)
  - AC: a bet is inserted already ACCEPTED or REJECTED (no PENDING). OPEN → VOIDED(past_post) is legal, other illegal transitions fail unit tests. `received_at` comes from the DB clock. A duplicate idempotency key cannot insert twice.
- [ ] T021 [US1] (BET · bet/04) `POST /v1/bets` front checks in `src/internal/betting/app/precheck.go` and `src/internal/betting/adapters/http/`: request validation, per-bettor limit of 10/s, max stake per market (FR-035), market state and odds tolerance ±5% from the cache, all before any DB write
  - AC: the 11th bet within 1 s returns `429 rate_limited`. A stake above `max_stake` returns `422`. A suspended market returns `409 market_closed`. Odds moved 6% → `422 odds_changed`. None of these touch the shard.
- [ ] T022 [P] [US1] (W3 · w3/01) Stake split, real first then bonus (FR-032), in `src/internal/wallet/domain/split.go`, exposed through a `wallet.Funds` port (**contract**) with a fake
  - AC: available 30 + bonus 50, stake 60 → real 30 + bonus 30. The split is recorded and returned to the caller.
- [ ] T023 [US1] (BET · bet/05) Placement transaction in `src/internal/betting/app/place.go` (D-40): one unit of work on the user's shard with a 2 s statement timeout:
  - Behavior:
    - `wallet.Funds` + `ledger.Poster.Hold` (conditional `UPDATE … WHERE available >= stake`)
    - INSERT the bet ACCEPTED, or REJECTED(insufficient_funds) with no money moved
    - `bet.accepted` / `bet.rejected` outbox row in the same transaction
    - response `201 ACCEPTED` / `422 REJECTED`; a retry with the same key returns the stored outcome
  - AC:
    - two concurrent 70-stakes on 100 → one ACCEPTED, one REJECTED(insufficient_funds), available 30
    - a retry with the same key returns the same `bet_id` and outcome, and no second hold exists
    - decision p99 < 400 ms at 1k/s locally
- [ ] T024 [US1] (BET · bet/06) Past-post voids (D-40, D-22) in `src/internal/betting/app/past_post.go`: on `market.suspended`, a durable task per shard voids bets ACCEPTED less than N ms before `suspended_at`, releases the full stake (HELD → AVAILABLE, real and bonus) and emits `bet.voided`
  - AC: a bet accepted 300 ms before the suspension (N = 1 s) ends VOIDED with its stake released. A bet accepted 2 s before stands. Running the task twice voids nothing twice.
- [ ] T025 [P] [US1] (PLT · plt/14) Admission control and load shedding (FR-038, D-38) in `src/internal/platform/admission/`: adaptive limit per shard from commit latency, in-flight placement transactions and replica lag. Priority order: reads stale → new bets 429 `high_demand` + `Retry-After` → withdrawals queued. Deposits and accepted work are never shed.
  - AC: with synthetic latency injected, new bets get 429 while deposits still succeed. A placement already inside its transaction is never aborted by shedding. Shedding stops once the signals recover.
- [ ] T026 [US1] (BET · bet/07) **E2E** `src/test/e2e/us1_placement/`: all 6 acceptance scenarios of US1, plus shedding under synthetic overload
  - AC: green locally and in dev. Run under `-race`.

**Checkpoint**: MVP. Bets can be placed with guaranteed funds.

---

## Phase 4: User Story 2 — Deposits credited exactly once (P1)

**Independent test**: `e2e/us2_deposits`.

- [ ] T027 [P] [US2] (W2 · w2/01) Deposits schema and PSP webhook, persisted before processing, in `src/migrations/shard/0004_deposits.sql` and `src/internal/wallet/adapters/http/psp_deposits.go` (data-model.md `deposits.psp_confirmation_id`, `deposits.status`)
  - AC: 3 concurrent copies of one confirmation → 1 row and three `200`s. Unknown bettor or currency mismatch → rejected and alerted, no money moves.
- [ ] T028 [US2] (W2 · w2/02) Deposit crediting in `src/internal/wallet/app/deposit.go` through `ledger.Poster` (PSP_CLEARING → USER_AVAILABLE), debt settled first (FR-021), `deposit.credited` event
  - AC: debt 70 + deposit 200 → debt 0, available 130, one event. A replay is a no-op.
- [ ] T029 [US2] (W2 · w2/03) Deposit reconciliation as a durable task in `src/internal/wallet/app/reconcile_deposits.go`: pull the PSP and inject into the same path
  - AC: a confirmation only visible through the pull is credited exactly once. It runs safely alongside the webhook.
- [ ] T030 [US2] (W2 · w2/04) **E2E** `src/test/e2e/us2_deposits/`
  - AC: US2 scenarios 1–3 pass locally and in dev.

---

## Phase 5: User Story 3 — A resolved market is settled fast and exactly once (P1)

**Independent test**: `e2e/us3_settlement`, `fault/settlement_zombie`, `load/settle_500k.js`.

- [ ] T031 [P] [US3] (SET · set/01) Results inbox and webhook in `src/migrations/coordination/0003_results.sql` and `src/internal/settlement/adapters/http/results.go` (data-model.md `results_inbox.market_id`, `results_inbox.result_version`, `markets.current_result_version`)
  - AC: a duplicate version → `200` and no-op. An older version → ignored. A newer version → market RESOLVED(vN).
- [ ] T032 [US3] (SET · set/02) Settlement runs in `src/internal/settlement/app/runs.go` (data-model.md `settlement_runs.status`): one active run per market, a newer version fences the older run
  - AC: concurrent v2 and v3 arrivals leave exactly one active run (v3). The v2 run ends FENCED.
- [ ] T033 [P] [US3] (BET · bet/08) **Contract** + implementation of `betting.Barrier` in `src/internal/betting/ports/barrier.go` and `src/internal/betting/adapters/postgres/barrier.go`: ready when the past-post void task (T024) finished on every shard and `closed_at + 2 s` (max placement transaction) has elapsed
  - AC: returns ready only after both conditions hold on all shards. Bets arriving after the close are refused.
- [ ] T034 [P] [US3] (W1 · w1/05) Set-based settlement postings in `src/internal/ledger/ports/settle.go` and `src/internal/ledger/adapters/postgres/settle.go`: batch win/loss/void for up to 5k bets per transaction, unique `(bet_id, result_version)`
  - AC: one transaction per chunk. A replayed chunk creates no entry. Void returns the stake to its real/bonus sources.
- [ ] T035 [US3] (SET · set/03) Chunk executor in `src/internal/settlement/app/chunks.go` and `src/cmd/settlement/`: one durable task per (run, shard), fence check before commit, `WHERE settled_version < vN`, chunks of 5k (data-model.md `bets.settled_version`, `bets.settlement_status`, `settlement_fence.token`)
  - AC: killing a worker after chunk 3 → the rest is settled once. A revived zombie's commit is rejected by the fence. A v2 zombie never overwrites v3.
- [ ] T036 [US3] (SET · set/04) Settlement capacity floor and throttle in `src/internal/settlement/app/throttle.go`, reading the admission signals of T025 (D-43)
  - AC: settlement never drops below its floor (~13k rows/s, all 500k bets in 5 min), even during a burst. Above the floor it slows when placement is above 56% of writer capacity and returns to full speed within 10 s after the burst. At the SHED level, new bets are refused before the floor is touched.
- [ ] T037 [US3] (SET · set/05) Run completion in `src/internal/settlement/app/complete.go`: an idempotent "shard done" marker, run COMPLETE, `market.settled` + `bet.settled` events with the full state for vN
  - AC: a duplicate "shard done" is harmless. The run completes exactly once. Every settled bet has one event per version.
- [ ] T038 [US3] (SET · set/06) **E2E** `src/test/e2e/us3_settlement/`, `src/test/fault/settlement_zombie/` and `src/test/load/settle_500k.js`
  - AC: US3 scenarios 1–6 pass locally and in dev. In staging, a 500k market reaches 95% in 60 s and 100% in 5 min.

---

## Phase 6: User Story 4 — Corrections after payout without rewriting history (P2)

**Independent test**: `e2e/us4_corrections`.

- [ ] T039 [P] [US4] (W1 · w1/06) `Reverse` in `src/internal/ledger/app/reverse.go`: offsetting entries that reference the original, proportional real/bonus split, bonus shortfall forfeited (FR-033)
  - AC: the original and the reversal are both visible and linked. A replay is a no-op. A bonus shortfall never becomes debt.
- [ ] T040 [P] [US4] (W2 · w2/05) Debt and restriction in `src/internal/wallet/app/debt.go` (data-model.md `accounts.kind` USER_DEBT): the shortfall goes to debt, the bettor is restricted, `debt.created`/`debt.settled` events
  - AC: 30 available + 100 reversed → 30 taken, 70 debt, available 0. Betting and withdrawing return `403 restricted_debt`.
- [ ] T041 [US4] (W2 · w2/06) Correction window in `src/internal/wallet/app/withdrawable.go`: winnings are not withdrawable for 1 h, configurable (FR-014)
  - AC: winnings settled 10 min ago are excluded from `withdrawable`. Other funds stay withdrawable.
- [ ] T042 [US4] (SET · set/07) Correction runs in `src/internal/settlement/app/correction.go`: reverse vN, apply vN+1, RESETTLED, `bet.resettled` event
  - AC: WON→LOST and LOST→WON give the expected balances. A re-delivered vN+1 is a no-op.
- [ ] T043 [US4] (SET · set/08) **E2E** `src/test/e2e/us4_corrections/`
  - AC: US4 scenarios 1–3 pass locally and in dev, including a bonus-funded stake.

---

## Phase 7: User Story 5 — Read my balance constantly (P2)

**Independent test**: `e2e/us5_reads`, `load/reads.js`.

- [ ] T044 [P] [US5] (W3 · w3/02) Redis read model in `src/internal/wallet/adapters/redis/balance.go` (data-model.md `account_balances.version`): only a higher version can replace a cached value
  - AC: out-of-order cache writes never lower the version. A Redis outage falls back to a replica read.
- [ ] T045 [US5] (W3 · w3/03) `GET /v1/balance` in `src/internal/wallet/adapters/http/balance.go`: cache-aside, invalidation after commit (relay hook), TTL as a safety net
  - AC: p99 < 100 ms in a local load test. A changed balance is visible within 1 s.
- [ ] T046 [US5] (W3 · w3/04) Push to the bettor over the WebSocket in `src/internal/wallet/app/push.go` (FR-011): `balance.changed` plus `bet.voided`, `bet.settled` and `bet.resettled` for that bettor's bets
  - AC: the balance versions a client receives only increase. A settled or voided bet reaches the connected bettor within 5 s of the commit. A reconnecting client gets the missed bet changes via `GET /v1/bets?since=`.
- [ ] T047 [US5] (W3 · w3/05) **E2E** `src/test/e2e/us5_reads/` and `src/test/load/reads.js`
  - AC: US5 scenarios 1–2 pass locally and in dev. In staging, 240k reads/s at p99 < 100 ms.

---

## Phase 8: User Story 6 — Withdraw funds (P2)

**Independent test**: `e2e/us6_withdrawals`.

- [ ] T048 [P] [US6] (W2 · w2/07) Withdrawals schema and `POST /v1/withdrawals` in `src/migrations/shard/0005_withdrawals.sql` and `src/internal/wallet/app/withdraw.go` (data-model.md `withdrawals.idempotency_key`, `withdrawals.status`): KYC gate (FR-036), funds moved to USER_PENDING_WITHDRAWAL
  - AC: KYC not approved → `403`, balance unchanged. A same-key repeat → one withdrawal. The amount is unspendable immediately.
- [ ] T049 [US6] (W2 · w2/08) PSP payout and webhook in `src/internal/wallet/app/payout.go`: COMPLETED settles the withdrawal, FAILED returns the funds
  - AC: on a FAILED webhook, 80 returns to available. Duplicate webhooks are no-ops.
- [ ] T050 [US6] (W2 · w2/09) Reconciliation of lost withdrawal confirmations in `src/internal/wallet/app/reconcile_withdrawals.go`
  - AC: a withdrawal left in progress stays unspendable until the pull confirms it, then completes or returns.
- [ ] T051 [US6] (W2 · w2/10) **E2E** `src/test/e2e/us6_withdrawals/`
  - AC: US6 scenarios 1–4 pass locally and in dev.

---

## Phase 9: User Story 7 — Downstream teams receive reliable events (P2)

**Independent test**: `e2e/us7_events`.

- [ ] T052 [P] [US7] (W3 · w3/08) JSON Schemas v1 for every event in contracts/events.md, in `src/schemas/events/`, plus a test helper that validates producer payloads
  - AC: every producer test validates its payload against the schema. CI fails on a mismatch.
- [ ] T053 [US7] (PLT · plt/15) Consumer queues in `deploy/terraform/events/`: one SQS queue + DLQ per team, subscriptions mapped to streams (filter policies expressible as Kafka topics)
  - AC: each team's queue receives only its subscribed types. DLQ alarms fire in dev.
- [ ] T054 [US7] (W3 · w3/09) Backfill as a durable task plus `POST /v1/ops/backfill` (FR-037) in `src/internal/events/backfill/`
  - AC: a backfill over a range reproduces the same event ids and payloads. It can resume after a crash.
- [ ] T055 [US7] (W3 · w3/10) **E2E** `src/test/e2e/us7_events/`
  - AC: US7 scenarios 1–4 pass locally and in dev (rollback → no event, same id twice, per-stream order, optional field tolerated).

---

## Phase 10: User Story 8 — Explain any balance to a regulator, and prove it (P3)

**Independent test**: `e2e/us8_audit`.

- [ ] T056 [P] [US8] (W1 · w1/07) Invariant checker as a durable task in `src/internal/ledger/app/invariants.go` (FR-028, invariants 1–4 in data-model.md)
  - AC: an injected mismatch raises an alert within 5 min. A full daily run shows 100% of accounts matching.
- [ ] T057 [US8] (W1 · w1/08) `GET /v1/ops/audit/{user_id}?at=` in `src/internal/ledger/adapters/http/audit.go`: ordered movements with cause and external reference, and the balance recomputed at time T
  - AC: the answer arrives in under 1 min for a 5-year history (SC-007). The recomputed balance equals the stored one.
- [ ] T058 [P] [US8] (W3 · w3/11) WORM pipeline in `deploy/terraform/worm/` and `src/cmd/reconciler/cdc/`: logical replication → Firehose → S3 Object Lock, compliance mode, 5 years (FR-039)
  - AC: every committed entry appears in S3 within 5 min. Delete and overwrite are refused even for an admin role.
- [ ] T059 [US8] (W3 · w3/12) Daily digest, comparison and NOM-151 seal in `src/internal/platform/digest/`, behind a PSC port with a fake adapter in dev
  - AC: tampering with a row in dev produces a mismatch alert. The digest receipt is stored in WORM.
- [ ] T060 [US8] (W1 · w1/09) **E2E** `src/test/e2e/us8_audit/`
  - AC: US8 scenarios 1–3 pass locally and in dev.

---

## Phase 11: User Story 9 — Operators can suspend a market and stuck items are recovered safely (P3)

**Independent test**: `e2e/us9_ops`.

- [ ] T061 [P] [US9] (BET · bet/09) Stale-feed auto-suspension and the kill switch in `src/internal/markets/app/staleness.go` and `src/internal/markets/adapters/http/ops.go` (FR-030)
  - AC: no odds for longer than the threshold → SUSPENDED, `market.suspended` event, new bets refused, past-post task (T024) triggered. Operator reopen works.
- [ ] T062 [P] [US9] (PLT · plt/16) Reconciler framework in `src/cmd/reconciler/` and `src/internal/platform/reconcile/`: rules are registered per module. Automatic action only when no money moves, otherwise an alert with a runbook link (D-23)
  - AC: a rule tagged `moves_money` can only alert. Every alert carries its runbook URL.
- [ ] T063 [US9] (BET · bet/10) Rule: a suspended market whose past-post void task did not complete is re-enqueued into the normal void path (T024), in `src/internal/betting/app/reconcile_past_post.go`
  - AC: killing the void task midway → the reconciler re-runs it, and every in-window bet ends VOIDED exactly once. Any other mismatch raises an alert and moves no money.
- [ ] T064 [P] [US9] (SET · set/09) Rules: a missing result is pulled from the provider and injected into the inbox as `source=RECONCILER`; an unsettled ACCEPTED bet on a RESOLVED market only alerts. In `src/internal/settlement/app/reconcile_results.go`
  - AC: the recovered result settles through the normal path. An unsettled bet raises an alert and moves no money.
- [ ] T065 [US9] (BET · bet/11) **E2E** `src/test/e2e/us9_ops/`
  - AC: US9 scenarios 1–4 pass locally and in dev.

---

## Phase 12: Bonus operations (FR-031..FR-034, cross-story)

- [ ] T066 (W3 · w3/06) Bonus accounts and `POST /v1/bonus/{grants,conversions,expirations}` in `src/internal/wallet/app/bonus.go` (data-model.md `accounts.kind` USER_BONUS, USER_BONUS_HELD): idempotent by the bonus operation id
  - AC: a replayed grant has no effect. An expiry only affects the unreserved bonus. A conversion moves bonus → real once.
- [ ] T067 (W3 · w3/07) **E2E** `src/test/e2e/bonus/`: stake split, a bonus-funded win, void and reversal
  - AC: the proportional returns match FR-033 locally and in dev.

---

## Phase 13: Polish and cross-cutting

- [ ] T068 (PLT · plt/17) Write-capacity benchmark in `src/test/load/writer_bench/`: the lean write path on r8g.8xlarge, which replaces assumption T1 (docs/assumptions.md)
  - AC: a report of sustained rows/s per writer at p99 commit latency < 20 ms. `ten_x.py` is updated with the measured value.
- [ ] T069 (PLT · plt/18) Bucket move (split path) as a durable task in `src/internal/platform/shardrouter/move.go` (data-model.md `bucket_map.state`)
  - AC: moving a bucket under load loses no money and duplicates nothing (invariants green). The frozen window for the bucket stays under 2 s.
- [ ] T070 (PLT · plt/19) Alarms and runbooks in `deploy/terraform/alarms/` and `docs/runbooks/`: WARN 60%, SPLIT 75%, SHED 90% per shard, burn rates for placement latency (SC-001) and placement availability (SC-003), settlement SLO burn, past-post void rate above 0.1% (SC-002), outbox age, DLQ depth, SNS throttling, invariant breach
  - AC: each alarm fires in dev through a synthetic trigger and links its runbook.
- [ ] T071 (PLT · plt/20) Full staging load test in `src/test/load/burst_settle.js`: 12k bets/s for 60 s while a 500k market settles
  - AC: SC-001..SC-004 measured and reported. Shedding only activates above 90%.
- [ ] T072 (PLT · plt/21) Launch readiness: SNS quota increase in mx-central-1, RDS Proxy/ElastiCache availability confirmed, the PSC contract for NOM-151
  - AC: each item is confirmed in writing and linked from `docs/operations.md`.

---

## Dependencies and execution order

- **Phase 1 → Phase 2**: `plt/01..13`, `w1/01..04` and `bet/01` block every story.
- **US1** needs T016/T017 (ledger), T011/T012 (outbox) and T018 (markets).
- **US2** needs T017. **US3** needs T010, T017 and T023 (ACCEPTED bets with holds). **US4** needs US3.
  **US5** needs T017. **US6** needs T017 and T041. **US7** needs T012 and the producers of the
  other stories. **US8** needs T014. **US9** needs T018 and T031.
- **Chains (stacked PR order)**:
  - plt: 01→21
  - w1: 01→09
  - w2: 01→10
  - w3: 01→12
  - bet: 01→11
  - set: 01→09

  A story's E2E task is the last PR of the chain that owns the story.

```text
Phase1(plt) ─► Phase2 ─┬─► US1 (bet,w3,plt) ─► MVP
                       ├─► US2 (w2)
                       ├─► US3 (set,bet,w1) ─► US4 (w1,w2,set)
                       ├─► US5 (w3) · US6 (w2) · US7 (w3,plt) · US8 (w1,w3) · US9 (bet,plt,set)
                       └─► Bonus (w3) · Polish (plt)
```

## Parallel examples

- **After the Phase 2 checkpoint**, six engineers work at once:
  - Bet on T019 (US1)
  - W3 on T022 (US1)
  - Platform on T025 (US1)
  - W2 on T027 (US2)
  - Settlement on T031 (US3)
  - W1 on T034 (US3)
- **US3**: T031 (set), T033 (bet contract) and T034 (w1) in parallel, then T035.
- **US8**: T056 (w1) and T058 (w3) in parallel.

## Implementation strategy

1. **MVP**: Phases 1–3 (US1). Bets with guaranteed funds, ack and decision SLOs, load shedding.
2. **The money loop**: US2 (deposits) and US3 (settlement), so a bettor can deposit, bet and get
   paid.
3. **P2 hardening**: US4, US5, US6 and US7, in parallel by chain.
4. **P3 and compliance**: US8, US9 and the bonus operations.
5. **Polish**: the benchmark (T068) should run as early as Phase 2 allows, because it validates
   assumption T1, which the whole sizing rests on.

**Totals**: 72 tasks.

Per chain (rebalanced 2026-12-17): plt 21 · bet 11 · w3 12 · w2 10 · w1 9 · set 9.

| Group | Tasks |
|---|---|
| Setup | 4 |
| Foundational | 14 |
| US1 | 8 |
| US2 | 4 |
| US3 | 8 |
| US4 | 5 |
| US5 | 4 |
| US6 | 4 |
| US7 | 4 |
| US8 | 5 |
| US9 | 5 |
| Bonus | 2 |
| Polish | 5 |
