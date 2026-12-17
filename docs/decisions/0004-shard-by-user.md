# ADR 0004: Shard by user_id into 1,024 buckets, starting with 2 shards

**Status:** Accepted (D-17, D-18, D-31, D-37, D-39) · **Owner:** Platform

## Context
- Writes bind, not reads: 8 rows per bet.
- A goal burst is 96k rows/s. A 500k-bet settlement adds 62k rows/s.
- One Aurora writer has a ceiling. With assumption T1, a 16xl writer handles 140k rows/s.
- The design must answer what breaks at 10x (brief Q7).

## Options considered
| Option | For | Against |
|---|---|---|
| One big writer + read replicas | Simplest | Replicas add no write capacity; a 16xl sits at ~70% on a 1x burst, no room to settle |
| Shard by market or by event | Settlement stays local | A bet and its user's balance end up on different shards: no single-transaction hold |
| Aurora Limitless / distributed SQL | Sharding handled by AWS | Young product, opaque cost, little team experience (to revisit) |
| **App-level sharding by user_id, virtual buckets** | Each user's money and bets live in one shard, so every money movement stays one local ACID transaction | A shard router, a bucket map, and settlement fanned out per shard |

## Decision
- **Placement of users:** `bucket = hash(user_id) mod 1024`. A `bucket_map` in the coordination
  store maps each bucket to a shard.
- **Shards today:** 2 shards, each an r8g.8xlarge writer plus a same-size standby. That is the
  same price as one 16xl and gives 170k rows/s.
- **Global data** (markets, results, settlement runs, leases) lives in a small unsharded
  coordination store, never joined with user data in a transaction.
- **Growth:** a new shard takes over buckets with a freeze → copy → switch move, triggered at 75%.

## What we give up
- **Cross-shard work.** Settlement of one market touches every shard: one durable task per
  (run, shard).
- **No cross-shard transactions, ever.** House accounts are per shard to keep this true.
- **Operational load of a bucket move.** It is a tool we must build and rehearse before we need
  it.

## What would make us change our mind
- A celebrity-bettor hot spot that no bucket move can fix (one user > one shard). This is
  unlikely with a 10 bets/s per-user limit.
- A managed distributed SQL option that is proven at our write rate and cheaper than N Aurora
  pairs.
- Measured T1 well above 85k rows/s, which would delay the need for more shards.
