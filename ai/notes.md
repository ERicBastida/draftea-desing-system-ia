<!-- HARD LIMIT: 1 page. -->
# AI Collaboration Notes

One assistant (Claude Code) was used throughout, with spec-kit for structure. The full trail is in
`ai/transcripts/` and `specs/design-log.md`, where every decision is tagged owner or AI.

## Where the AI was wrong or shallow

- **Sized for the peak before looking for cheaper options.** It proposed 8 shards from day 1
  (~$35k/mo of DB). When pushed, it showed that one shard-ready cluster with leaner writes and load
  shedding covers 1x for ~$17.6k/mo (D-37). It also showed that bigger writers never save money,
  because price is linear and throughput is not.
- **Gap detection on event sequences.** It treated any sequence gap as a lost event. A consumer
  subscribed to a subset of event types sees valid gaps, so sequences are defined per stream (D-33).
- **"What we chose not to build" answered with product features** (parlays, cash-out) instead of
  architecture choices. Re-done as 32 architecture items (O-24).
- **Rounded its own numbers.** T1 said 8 rows per bet; the model gives 9. Fixed after re-running.
- **Region assumed without checking regulation.** It priced us-east-1. While researching tamper
  evidence it found that Mexican operators may need in-country infrastructure. Moved to
  mx-central-1 (+8–9% cost).

## What I overrode and why

- **Outbox keeps a state per row**, not the AI's cursor + failures table. This costs about one
  shard. The AI's follow-up analysis supported it: a cursor by id can skip events silently when
  commits land out of order (D-35).
- **The reconciler acts alone only when no money moves.** Everything else alerts, until finance
  agrees to automate a case (D-23).
- **Kept SNS/SQS** while comparing Kafka and Kinesis. Kafka is likely cheaper at 10x but needs
  skills the team lacks. The code is ready to swap adapters (O-25).
- **Conservative business defaults.** Every product rule we lack experience with takes the
  safest option until it is benchmarked against other platforms (D-36).
- **Accepted the AI's corrections after checking them:**
  - read replicas add no write capacity
  - partitioning by event concentrates the burst
  - a validation step before the write is a race, so the conditional `UPDATE` is the guarantee
  - the fence must live in the same database as the writes
  - a unique key stops double payment but not a stale version

## What I verified and how

- **Capacity and cost** are scripts, not claims (`specs/capacity/*.py`), and every input is
  tagged as a brief number, a third-party price or an assumption. Re-run after each design change
  (the per-row outbox moved 7 shards to 8; the single cluster moved the DB from 71% to 55% of cost).
- **Prices** come from third-party aggregators (Bytebase, mid-2026), cross-checked between
  instance sizes and regions. They are not yet checked against the AWS Price List API.
- **Tamper evidence:** AWS Object Lock docs and the Cohasset SEC 17a-4 assessment. For Mexico,
  the NOM-151-SCFI-2016 text and the Secretaría de Economía PSC register.
- **Limits:** the SNS publish quota (30k msg/s) and SNS FIFO limits come from AWS docs. They put the
  first break at about 1x, before the database.
- **Not verified, so they are stated as assumptions:**
  - single-writer throughput (T1, 140k rows/s, to be benchmarked in `src/`)
  - which services exist in mx-central-1
  - the data-residency rule
  - NOM-151 prices
  - provider latency and correction statistics
