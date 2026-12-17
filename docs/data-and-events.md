<!-- HARD LIMIT: 5 pages. -->
# Data and Events

Full field lists live in `specs/001-wallet-bet-settlement/data-model.md` and
`contracts/events.md`. This document explains the choices behind them. Money is always `BIGINT`
minor units plus a currency code, so a second currency is data, not a migration (D-24).

## Stores chosen and why

| Store | Holds | Why this one | Rejected |
|---|---|---|---|
| **Aurora PostgreSQL, 2 user shards** (r8g.8xlarge writer + same-size standby, mx-central-1) | Everything owned by one bettor: accounts, ledger, balances, bets, deposits, withdrawals, outbox, fences | Money needs ACID, a conditional `UPDATE`, unique keys and set-based SQL. Keying by user puts a bet, its hold and its ledger entry in **one local transaction**. I/O-Optimized because the workload is write-heavy. | DynamoDB (transactions capped at 100 items, no set-based settlement), Aurora Limitless (young, opaque cost), one big writer (~70% busy on a 1x burst) |
| **Aurora PostgreSQL, coordination store** (unsharded, small) | Markets, results inbox, settlement runs, durable task leases, bucket map | Global data that belongs to no user. Kept out of the user shards so it never competes with placement. | Putting it in shard 1 (a hot spot and a hidden cross-shard dependency) |
| **Redis** (3 shards, primary + replica) | Versioned balance snapshots, market state and odds, rate-limit counters | 240k balance reads/s at peak. Reads are allowed to be stale; money decisions never read Redis. | Read replicas only (replica lag at 240k reads/s, cost) |
| **SNS standard → SQS per consumer** | Domain events to other teams | Managed, no brokers to run for a 6-person team, per-consumer queues and DLQs. Ordering comes from our sequences, not from the transport. | Kafka/MSK (operational load now; the publisher is a port so it can be swapped, O-25), SNS FIFO (300 msg/s per group limits) |
| **S3 Object Lock** (compliance mode, 5 years) + daily NOM-151 seal | A WORM copy of every journal entry and posting, daily digests | Tamper evidence a regulator can verify without trusting our database. | QLDB (deprecated), blockchain (no need) |

**Why sharding from day one, with only 2 shards.** One 16xl writer covers the peak but sits at ~70% on a
goal burst, which leaves no room for a 500k-bet settlement. Two 8xl writers cost the same as one
16xl and give 170k rows/s. The 1,024 virtual buckets (`hash(user_id) mod 1024`) make the next
split a bucket move, not a re-hash (D-18, D-39).

## Schemas and key design

**Ledger (source of truth).** Double entry, append-only:

- `journal_entries`: one per business event (deposit, hold, settle, reversal…). It carries
  `cause_ref`, `external_ref`, a unique `idempotency_key` and `reverses_entry_id`.
- `postings`: the signed amounts per account. A deferred trigger enforces Σ = 0 per entry and
  currency.
- No `UPDATE` or `DELETE`: privileges are revoked and a trigger raises on any attempt.
- A correction is a reversal entry plus a new entry, never an edit.

**Accounts per user and currency:** AVAILABLE, HELD, BONUS, BONUS_HELD, DEBT and
PENDING_WITHDRAWAL. Each shard also has one HOUSE and one PSP_CLEARING account, so the house side
of every entry stays inside the shard.

**`account_balances` is a projection** of the postings, updated in the same transaction. It
carries `CHECK (balance >= 0)` and a `version`. It exists only to make the guard cheap:

```sql
UPDATE account_balances SET balance = balance - $stake, version = version + 1
 WHERE account_id = $available AND balance >= $stake;   -- 0 rows → REJECTED(insufficient_funds)
```

**Bets.** The bet row is created already decided: ACCEPTED or REJECTED (D-40).

| Field | Purpose |
|---|---|
| `idempotency_key` (unique) | A retry returns the stored outcome |
| `received_at` (DB clock) | Past-post window, audit order |
| `settled_version` | Guard: `WHERE settled_version < vN` |
| unique `(bet_id, result_version)` on settlement entries | No double payout |

**Keys that make duplicates harmless.**

| Duplicate source | Key that absorbs it |
|---|---|
| Client retry of a placement | `bets.idempotency_key` (per user) |
| PSP re-sends a deposit | `deposits.psp_confirmation_id` |
| Withdrawal retry | `withdrawals.idempotency_key` |
| Result webhook re-sent | `results_inbox (market_id, result_version)` PK |
| Settlement chunk re-run | `(bet_id, result_version)` + `settled_version < vN` |
| Event re-published | deterministic `event_id` (uuidv5 of the business fact) |

## Access patterns

| Pattern | Rate (peak) | Path | Index / key |
|---|---|---|---|
| Place a bet | 4k/s, 12k/s burst | API → user shard writer, one transaction, 8 row writes | Balance row by PK; `bets.idempotency_key` |
| Read balance | 240k/s | Redis snapshot, versioned; miss → shard replica | `user_id` |
| Bet history | Low | Shard replica, served stale under load shedding | `(user_id, received_at)` |
| Deposit / withdrawal | Low | Shard writer, idempotent | Unique PSP and idempotency keys |
| Settle a market | 500k bets in < 60 s | One durable task per (run, shard), chunks of 5k, set-based `UPDATE … FROM` | `(market_id, settlement_status, settled_version)` |
| Past-post sweep | On each suspension | Per shard, bets of the market accepted in the last N ms | `(market_id, received_at) WHERE OPEN` |
| Relay the outbox | ~2 events per bet | One relay per shard, batched | Partial index `WHERE status <> 'PUBLISHED'` |
| Rebuild or prove a balance | Daily and on demand | Σ postings per account vs the projection, plus the WORM digest | `postings(account_id)` |

## Consistency model

- **Money is strongly consistent and local.** Every money movement is one ACID transaction on one
  shard, because a user lives in exactly one bucket. Nothing crosses shards in a transaction:
  settlement fans out per shard and each shard commits on its own.
- **Concurrency (brief Q1).** Two bets that together exceed the balance race on the same balance
  row. The conditional `UPDATE` takes the row lock: the first one commits and the second sees the
  reduced balance and gets REJECTED. Validating earlier would be a TOCTOU race, so the guarantee
  sits in the `UPDATE`, not in a check before it.
- **Retries (brief Q2).** The idempotency key is unique per user. A retry either finds the
  committed bet and returns its outcome, or waits on the same key and gets it. It never creates a
  second hold.
- **Results (brief Q4).** The inbox key absorbs duplicates. An older version that arrives late is
  ignored (`settled_version < vN`). A newer version fences the running run and starts a new one.
  A correction after payout reverses the earlier entries and applies the new ones; a shortfall
  becomes DEBT, never a negative balance. Winnings stay non-withdrawable for the 1 h correction
  window (D-21).
- **Settlement crash (brief Q3).** Progress lives in the data (`settled_version`), not in a
  cursor. Leases with heartbeats and a fencing token checked before each commit stop a zombie
  worker from writing after it lost its lease (D-32).
- **Reads are eventually consistent.** Redis and the replicas may lag by milliseconds to seconds.
  The balance shown can be stale; the balance spent never is.
- **Global data is decoupled.** Market state comes from the coordination store via the cache. A
  bet can be accepted a few hundred ms before a suspension reaches us. Those past-post bets are
  voided when it does (D-40, conservative rule pending confirmation, B10).
- **Source of truth for a balance (brief Q5)** is the sum of its postings. The projection is
  checked against it daily for 100% of accounts and sampled hourly. The WORM copy plus the daily
  NOM-151 seal prove that the postings themselves were not altered.

## Event catalog, schemas and guarantees

**Envelope:** CloudEvents 1.0 (JSON), with `stream`, `partitionkey`, `sequence`, `correlationid`
and `causationid`. Each type has a JSON Schema in `src/schemas/events/{type}/v{n}.json`; that
schema is the contract.

| Stream (partition key) | Events | Main consumers |
|---|---|---|
| `wallet.money` (user_id) | deposit.credited · withdrawal.requested / completed / failed · debt.created / settled · bonus.granted / converted / expired | Notifications, risk, regulatory, bonus |
| `bet.lifecycle` (user_id) | bet.accepted · bet.rejected · bet.voided · bet.settled · bet.resettled | Notifications, analytics, bonus, risk, regulatory |
| `market.state` (market_id) | market.suspended / reopened / settled | Risk, analytics, notifications |

**Guarantees consumers can rely on (brief Q6):**

1. **At-least-once, never phantom.** An event is written to the outbox in the same transaction
   as the change. If the change rolls back, the event never existed.
2. **Stable identity.** `id` = uuidv5(entity, operation, result version, step). A redelivery or
   a backfill carries the same id, so consumers deduplicate by id. A correction is a new fact
   with a new id.
3. **Ordering per partition key, with gap detection.** `sequence` is gapless per
   `(stream, partitionkey)` and assigned in the producing transaction. A consumer reading a whole
   stream can detect a missing event and ask for a backfill. A consumer that filters types will
   see gaps and must not treat them as losses. There is no global or per-market order: SNS
   standard does not give one, and consumers do not need one.
4. **Versions are explicit.** Settlement events carry the full outcome for a `result_version`.
   A consumer keeps the highest version per bet and ignores older ones.
5. **Replay.** SQS keeps messages for its retention window, with a DLQ per consumer. Beyond that,
   an operator backfill rebuilds events from the ledger with the same ids.

**Schema evolution.** Only BACKWARD-compatible changes (new optional fields), checked in CI
against the previous schema. A breaking change ships as a new `/v2` type that coexists with
`/v1` for a dated deprecation period, announced in the event catalog with owner, consumers,
partition key and replay strategy for every type.

**Why not Kafka today.** Kafka would give retention and replay for free, but it means brokers,
partitions and consumer groups for a team of 6 that also runs on-call. The outbox publisher is a
port, and events already carry key, sequence and stable id, so moving to MSK changes an adapter,
not the contract (O-25, to revisit).
