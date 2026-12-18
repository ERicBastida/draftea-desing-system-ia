<!-- HARD LIMIT: 1 page. -->
# AI Collaboration Notes

One assistant (Claude Code) was used throughout, with spec-kit for structure. The full trail is
in `ai/transcripts/` and `specs/design-log.md`, where every decision is tagged owner or AI.

## Where the AI was wrong or shallow

- **Kept a design the owner had already overruled.**
  - After we chose the monolith so a bet is checked, held and recorded in one transaction, the AI
    left the two-phase flow (202 PENDING + async acceptance) in every document.
  - I caught it. The AI then modeled both options and showed that one step is faster under load
    and writes fewer rows (D-40).
- **Wrong numbers when it skipped its own scripts.**
  - It claimed one shard fewer at 10x (~$18k/month saved). Re-running `ten_x.py` gave 9 shards
    either way, and it corrected the claim.
  - Earlier it rounded 9 rows per bet down to 8.
  - It also wrote that SNS has "no practical ceiling", contradicting its own O-22 analysis. The
    quota breaks at the 1x burst.
- **Sized for the peak first.** It proposed 8 shards from day one. Pushed for cheaper options, it
  found 2 shards at the price of one big writer (D-37, D-39).
- **Event gaps.** It treated any sequence gap as a lost event, but filtered consumers see valid
  gaps. Sequences are now per stream (D-33).
- **"Not built" answered with product features** (parlays, cash-out) instead of architecture
  choices. Redone as 32 technical items (O-24).
- **Region chosen on price.** It picked us-east-1. Mexican regulation moved us to mx-central-1.

## What I overrode and why

- **Outbox keeps a state per row**, not a cursor: a cursor can skip events when commits land out
  of order (D-35).
- **The reconciler acts alone only when no money moves** (D-23).
- **SNS/SQS over Kafka for now:** team skills. The publisher is a port (O-25).
- **Conservative defaults for every business rule we lack data on** (D-36). For example,
  past-post bets are voided (B10).
- **No code in `src/`:** unrun code is indefensible. The risk is named instead (D-41).
- **Accepted, after checking, the AI's corrections:**
  - replicas add no write capacity
  - validating before the write is a race
  - the fence must live with the writes

## What I verified and how

- **Capacity, latency and cost are scripts** (`specs/capacity/*.py`), with every input tagged as
  brief, price or assumption. I re-ran them after each design change.
- **Prices:** third-party aggregators, cross-checked across sizes and regions, but not against the
  AWS calculator.
- **Tamper evidence and limits:** AWS docs for Object Lock and the SNS quotas; the NOM-151-SCFI-2016
  text and the PSC register.
- **Still assumptions:**
  - writer throughput (T1, benchmark T068)
  - mx-central-1 services
  - data residency
  - NOM-151 prices
  - provider latency and correction statistics
