# ADR 0005: Set-based settlement in chunks, versioned results, leases with fencing

**Status:** Accepted (D-03, D-04, D-22, D-26, D-32) · **Owner:** Settlement

## Context
- Results arrive at-least-once and out of order, and are corrected after payout (brief Q4).
- 500k bets must settle 95% in 60 s and 100% in 5 min.
- The process can die halfway (brief Q3).

## Options considered
| Option | For | Against |
|---|---|---|
| One message per bet through a queue | Simple workers | 500k messages per market, per-bet overhead, ordering issues |
| Saga across services | — | Not needed inside a monolith |
| Cursor-based progress + failed list | Cheap resume | The cursor and the data can disagree after a crash; zombie workers |
| **Set-based SQL per shard, progress in the data, leased tasks with fencing tokens** | ~5k bets per transaction; crash-safe by construction | Long transactions must be kept short; needs a lease service |

## Decision
1. **Inbox.** The results inbox keys on `(market_id, result_version)`, so duplicates are
   absorbed. An older version is ignored. A newer version fences the running run and starts a
   new one (one active run per market).
2. **Barrier.** Wait until the past-post void sweep has finished and `closed_at + 2 s` has
   passed.
3. **Fan-out.** One durable task per (run, shard). A worker takes a lease with a fencing token
   and writes that token to a fence row in the shard.
4. **Chunks.** Each chunk:
   - selects 5k bets `WHERE settled_version < vN`;
   - posts HELD → HOUSE or HELD → AVAILABLE;
   - marks the bets SETTLED(vN) and writes the outbox rows;
   - checks the fence token before COMMIT.

   A unique `(bet_id, result_version)` blocks double payment.
5. **Corrections.** A correction reverses vN's entries and applies vN+1. A shortfall goes to
   DEBT. Winnings stay non-withdrawable for 1 h.
6. **Load.** Settlement keeps a reserved floor of ~13k rows/s (all 500k bets in 5 min) and uses
   spare capacity above it. Under contention, new bets are shed first (D-38, D-43).

## What we give up
- **Settlement speed depends on spare writer capacity.** A result landing during a goal burst
  settles slower, but still within the 5-minute bound.
- **Leases add a coordination dependency.** The coordination store must be up for settlement to
  start.

## What would make us change our mind
- Corrections become frequent: then we would hold payouts until the result is final.
- Settlement windows stop fitting in spare capacity: then we would add dedicated settlement
  replicas for the read side.
