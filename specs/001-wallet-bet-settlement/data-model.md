# Data Model: Wallet and Bet Settlement Core

Phase 1 output. Money is `BIGINT` minor units plus a `currency` code (D-24). Timestamps are
`timestamptz` and are assigned by the database, never by clients (D-22).

## Stores

| Store | Holds | Partitioning |
|---|---|---|
| User shard ×2 (Aurora PG) | Everything owned by one bettor: accounts, ledger, bets, deposits, withdrawals, outbox, fences | `bucket = hash(user_id) mod 1024`, buckets → shards via the map |
| Coordination store (Aurora PG) | Markets, results inbox, settlement runs/tasks, bucket map, leases | Unsharded |
| Redis | Balance snapshots `{available, held, bonus, debt, version}`, rate-limit counters | By key |
| S3 Object Lock | CDC copy of journal entries/postings, daily digests + NOM-151 receipts | By date/shard |

## User shard schema

### `accounts`
`account_id PK`, `user_id`, `bucket`, `kind` (USER_AVAILABLE | USER_HELD | USER_BONUS |
USER_BONUS_HELD | USER_DEBT | USER_PENDING_WITHDRAWAL | HOUSE | PSP_CLEARING), `currency`,
`created_at`. Unique `(user_id, kind, currency)`. There is one HOUSE and one PSP_CLEARING account
per shard and currency, so the house side never crosses shards.

### `journal_entries` (append-only)
`entry_id PK`, `bucket`, `user_id`, `kind` (DEPOSIT | HOLD | RELEASE | SETTLE_WIN | SETTLE_LOSS |
SETTLE_VOID | REVERSAL | WITHDRAW_REQUEST | WITHDRAW_COMPLETE | WITHDRAW_FAIL | DEBT | BONUS_* ),
`cause_ref` (bet_id / deposit_id / withdrawal_id), `external_ref` (PSP id, result id + version),
`idempotency_key UNIQUE`, `reverses_entry_id NULL`, `created_at`.
- No UPDATE or DELETE: privileges are revoked and a trigger raises on any change (FR-001).

### `postings` (append-only)
`posting_id PK`, `entry_id FK`, `account_id FK`, `amount BIGINT` (signed), `currency`.
- Invariant (deferred constraint trigger): Σ amount per entry and currency = 0.

### `account_balances` (projection)
`account_id PK`, `balance BIGINT`, `version BIGINT`, `updated_at`.
- `CHECK (balance >= 0)` for USER_AVAILABLE, USER_BONUS and USER_HELD.
- The money guarantee: `UPDATE ... SET balance = balance - $stake, version = version + 1 WHERE
  account_id = $a AND balance >= $stake`. Zero rows = insufficient funds (FR-004).
- Rebuildable: `balance = Σ postings.amount` (a daily check, FR-028).

### `bets`
`bet_id PK`, `user_id`, `bucket`, `market_id`, `selection_id`, `idempotency_key UNIQUE`,
`stake_real`, `stake_bonus`, `currency`, `odds_seen`, `odds_accepted`, `odds_version`,
`placement_status`, `reject_reason`, `settlement_status`, `settled_version INT DEFAULT 0`,
`outcome`, `payout_real`, `payout_bonus`, `received_at` (DB clock, also the decision time), `settled_at`.
- REJECTED bets are stored too (no money moves), so a retry with the same key returns the original outcome.
- Index `(market_id, settlement_status, settled_version)` for set-based settlement.
- Index `(market_id, received_at) WHERE settlement_status = 'OPEN'` (past-post void sweep, D-40).

**Placement state machine** (D-08):
```
(one transaction, D-40)
request ──(funds held, odds within ±5%, market OK)──► ACCEPTED
   └────(insufficient_funds | odds_changed | market_closed | limit)──► REJECTED (no money moves)
```
**Settlement state machine** (only when ACCEPTED):
```
OPEN ──(result vN)──► SETTLED(vN: WON|LOST|VOID) ──(result vN+1 ≠ vN)──► RESETTLED(vN+1) ──► ...
OPEN ──(accepted < N ms before suspended_at)──► VOIDED(past_post): full stake released (D-40)
```
- Guard on every settlement write: `WHERE settled_version < :run_version` (D-32 R2).
- Unique `(bet_id, result_version)` on settlement entries: no double payout.

### `deposits` / `withdrawals`
- `deposit_id`, `user_id`, `psp_confirmation_id UNIQUE`, `amount`, `currency`, `status`
  (RECEIVED → CREDITED), `received_at`. The confirmation is persisted before it is processed
  (FR-012).
- `withdrawal_id`, `user_id`, `idempotency_key UNIQUE`, `amount`, `status` (REQUESTED → SENT →
  COMPLETED | FAILED), `psp_ref`, `kyc_checked_at`. Winnings inside the 1 h correction window are
  not withdrawable (FR-014).

### `outbox` (partitioned by day)
`event_id PK` (deterministic uuidv5), `stream`, `partition_key`, `sequence`, `type`,
`schema_version`, `payload JSONB`, `status` (PENDING | PUBLISHED | FAILED), `attempts`,
`next_attempt_at`, `last_error`, `created_at`.
- Unique `(stream, partition_key, sequence)`.
- Partial index `WHERE status <> 'PUBLISHED'`. Low fillfactor (HOT updates). Old partitions are
  dropped (D-35).

### `stream_sequences`
`(stream, partition_key) PK`, `last_sequence`. Incremented in the producing transaction, so the
sequence has no gaps per stream.

### `settlement_fence` / `task_fence`
`(task_id) PK`, `token BIGINT`. Each chunk transaction checks `token = :mine` (with a row lock)
before COMMIT (D-32 R1).

## Coordination store schema

- `markets`:
  - Fields: `market_id`, `event_id`, `status` (SCHEDULED | OPEN | SUSPENDED | CLOSED | RESOLVED),
    `visible_from`, `visible_to`, `suspended_at`, `odds_updated_at`, `current_result_version`,
    `max_stake`, `kill_switch`.
  - Automatic suspension when `now − odds_updated_at > staleness` (FR-030).
- `results_inbox`: `(market_id, result_version) PK`, `provider_result_id`, `outcomes JSONB`,
  `received_at`, `source` (WEBHOOK | RECONCILER).
- `settlement_runs`:
  - Fields: `run_id`, `market_id`, `result_version`, `status` (CREATED | BARRIER (void sweep done + closed_at + 2 s) | RUNNING |
    COMPLETE | FENCED), `created_at`.
  - Partial unique `(market_id) WHERE status IN ('CREATED','BARRIER','RUNNING')`: one active run
    per market.
- `durable_tasks`: `task_id`, `kind` (SETTLE_SHARD | RELAY | RECONCILE | BUCKET_MOVE | BACKFILL |
  DIGEST), `scope`, `status`, `lease_owner`, `lease_until`, `token`, `attempts`, `done_at`.
- `bucket_map`: `bucket PK (0..1023)`, `shard_id`, `state` (ACTIVE | FROZEN | MOVING), `version`.

## Invariants checked continuously (FR-028, SC-005, SC-009)

1. Σ postings per entry = 0.
2. `account_balances.balance` = Σ postings for 100% of accounts (daily, plus sampled hourly).
3. USER_HELD per user = Σ open stakes of that user's ACCEPTED bets.
4. No ACCEPTED bet on a RESOLVED market without settlement after 5 min → alert.
5. WORM copy digest = shard digest per day.
