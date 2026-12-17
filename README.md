<!-- HARD LIMIT: 1 page. Reviewers stop reading at the limit. -->
# Draftea — Wallet and Bet Settlement

> Status: draft. "What we decided not to build" is being finalized from the O-24 review.

## Approach
A Go modular monolith on Aurora PostgreSQL in AWS Mexico.

- **The ledger is the truth.** Money lives in an immutable double-entry ledger.
- **One user, one place.** Every user's money and bets live in one shard (by `user_id`), so
  every money movement, including placing a bet, is one local ACID transaction.
- **Everything else is asynchronous and idempotent:**
  - settlement fans out per shard in set-based chunks;
  - events leave through a transactional outbox;
  - every external input (PSP, results, retries) is absorbed by a unique key.

We sized it with scripts (`specs/capacity/`), not intuition: writes bind, reads do not.

## The 5 decisions that matter most
1. **Modular monolith, not microservices** ([ADR 0001](docs/decisions/0001-modular-monolith.md)).
   A bet and its hold in one transaction beats a saga, for 6 engineers and a 400 ms budget.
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
1. Run T068 and the staging burst test (T071). Replace T1 and the alarm levels with measured
   numbers.
2. Ask Draftea the questions in `docs/assumptions.md`: odds tolerance, past-post, limits, the
   correction window.
3. Build and rehearse the bucket-move tool before the first split is needed (WARN at 60%).
4. Verify mx-central-1 services and prices, and get a NOM-151 provider quote.

## Repository map
| Path | Content |
|---|---|
| [docs/assumptions.md](docs/assumptions.md) | Gaps and conflicts in the brief, assumptions, questions |
| [docs/architecture.md](docs/architecture.md) | Components, diagrams, code organization |
| [docs/data-and-events.md](docs/data-and-events.md) | Stores, schemas, consistency, event catalog |
| [docs/operations.md](docs/operations.md) | Capacity, SLOs, failure modes, rollout, cost |
| [docs/decisions/](docs/decisions/) | 7 ADRs |
| [specs/](specs/) | Spec, plan, 72 tasks, design log (D-01..D-40), capacity models |
| [ai/](ai/) | Transcripts and notes on AI collaboration |
