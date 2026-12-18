<!-- HARD LIMIT: 1 page. Reviewers stop reading at the limit. -->
# Draftea — Wallet and Bet Settlement

## Approach
A Go modular monolith on Aurora PostgreSQL in AWS Mexico.

- **The ledger is the truth.** Money lives in an immutable double-entry ledger.
- **One user, one place.** Every user's money and bets live in one shard (by `user_id`), so
  every money movement, including placing a bet, is one local ACID transaction.
- **Everything else is asynchronous and idempotent:**
  - settlement fans out per shard in set-based chunks;
  - events leave through a transactional outbox;
  - every external input (PSP, results, retries) is absorbed by a unique key.

Sized with scripts (`specs/capacity/`): writes bind, reads do not.

## The 5 decisions that matter most
1. **Modular monolith, not microservices** ([ADR 0001](docs/decisions/0001-modular-monolith.md)).
   A bet and its hold in one transaction beats a saga for 6 engineers and 400 ms.
2. **Double-entry immutable ledger** ([0002](docs/decisions/0002-double-entry-ledger.md)).
   Σ postings proves every balance. Corrections are reversals, never edits.
3. **One-step synchronous placement** ([0003](docs/decisions/0003-synchronous-placement.md)).
   A conditional `UPDATE … WHERE balance >= stake` is the double-spend guarantee, and the
   decision is in the response (p99 model: 133 ms in a burst).
4. **Shard by user from day one: 1,024 buckets on 2 shards**
   ([0004](docs/decisions/0004-shard-by-user.md)). Same price as one big writer, room for
   burst + settlement (93%), and 10x is a bucket move.
5. **Versioned, fenced, set-based settlement** ([0005](docs/decisions/0005-settlement.md)).
   Progress lives in the data, fencing tokens stop zombie workers, and `(bet_id, version)` is
   unique.

Also: an outbox to SNS + SQS with per-stream sequences ([0006](docs/decisions/0006-events-outbox-sns.md)),
and a WORM archive with a daily NOM-151 seal ([0007](docs/decisions/0007-region-and-audit.md)).

## The 3 biggest risks
1. **Write capacity is assumed, not measured.** T1 assumes 85k rows/s per 8xl writer, plus one
   commit per bet. Everything in `docs/operations.md` scales from it. Retired by benchmark T068.
2. **Corrections after payout.** Clawback can create user debt, and frequent corrections would
   hurt trust. The 1 h withdrawal hold and the debt account bound the money, not the UX. We need
   the provider's correction statistics.
3. **Past-post bets under synchronous placement.** Bets accepted within ~1 s before a
   suspension are voided (B10). If the business rejects voiding, live markets need a bet delay
   that conflicts with 400 ms.

## What I would do next
1. Run T068 and the burst test (T071); replace T1 and the alarm levels with measured numbers.
2. Raise the SNS publish quota (the 1x burst needs ~32k msg/s); verify mx-central-1 services.
3. Ask Draftea the questions in `docs/assumptions.md`.
4. Build and rehearse the bucket-move tool before WARN (60%).

## What we chose not to build
- **Not built:** microservices, Kafka, event sourcing, distributed SQL, a separate read database,
  exactly-once delivery, automatic rebalancing, reconciliation that moves money.
- **Left unsolved:** regional DR and unmeasured write capacity.
- **Full list (32 items),** each with its cost and the trigger to revisit it:
  [architecture.md](docs/architecture.md#what-we-chose-not-to-build-and-what-we-left-unsolved-brief-q9).

Specs for an AI agent (spec, plan, 72 tasks, design log D-01..D-43, capacity scripts) are in
[specs/](specs/). AI transcripts and notes are in [ai/](ai/).
