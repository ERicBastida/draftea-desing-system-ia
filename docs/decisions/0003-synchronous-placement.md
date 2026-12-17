# ADR 0003: One-step synchronous placement guarded by a conditional UPDATE

**Status:** Accepted (D-40, supersedes D-01; D-26) · **Owner:** Bet

## Context
- p99 < 400 ms server side.
- Bursts of 12k bets/s for 60 s.
- Two bets of the same user can arrive at the same instant (brief Q1).
- Clients time out and retry (brief Q2).
- The odds service changes prices many times per second.

## Options considered
| Option | For | Against |
|---|---|---|
| Two-phase: ack an intent (202 PENDING), accept asynchronously in micro-batches | Fast ack even when the DB is slow; batched commits | The bettor does not know the outcome within 400 ms; extra PENDING state, workers, push and sweeper; 9 rows per bet instead of 8 |
| Per-user queue or actor (serialize in the app) | No lock contention | The queue becomes the guarantee and can fail; still needs a DB guard |
| **One transaction: conditional hold + bet + ledger + outbox** | The decision is in the response; the DB enforces no double spend; fewer moving parts | One commit per bet; DB latency shows up directly in the p99 |

## Decision
`POST /v1/bets` runs these steps in one transaction on the user's shard:

```sql
UPDATE account_balances SET balance = balance - :stake
 WHERE account_id = :available AND balance >= :stake;
```

- **Funds available:** INSERT the bet ACCEPTED, then the journal entry, postings and outbox row.
- **Funds missing:** INSERT the bet REJECTED, with no money moved.
- **Concurrent bets:** two concurrent stakes serialize on the balance row lock. The second sees
  the reduced balance and is rejected.
- **Retries:** a retry hits the unique idempotency key and gets the stored outcome.
- **Odds tolerance:** checked against the cache before the transaction (±5%, B3). The bet is
  recorded at current odds.
- **Model estimate (p99):** 88 ms normal, 133 ms in a burst, 350 ms at 90% writer load.

## What we give up
- **Past-post exposure.** A bet can be accepted just before a suspension reaches us. We void bets
  accepted less than ~1 s before the suspension (B10, to confirm). The bettor sees "accepted",
  then "voided".
- **No batching of commits.** The commit rate per writer is unmeasured (benchmark T068).
- **Load shedding at 90% is required**, not optional: it is what keeps the SLO.

## What would make us change our mind
- T068 shows commit latency above ~150 ms p99 at burst load on an 8xl.
- The business requires a bet delay on live markets.

Either case brings back the two-phase design for live markets only.
