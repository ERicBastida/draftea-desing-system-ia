# Design Log (working notes → feeds /speckit-specify, ADRs and docs)

Source of truth for decisions taken in conversation and loose ends still open.
Base design: `docs/diagrams/draftea-design-v0.excalidraw` (Eric, 2026-12-16).

Status legend: **DECIDED** (owner decided) · **PROPOSED** (AI proposal, owner has not ratified) ·
**OPEN** (needs decision) · **ASSUMPTION** (goes to docs/assumptions.md)

---

## Decisions

### D-01 Two-phase bet placement: sync intent, async acceptance — SUPERSEDED by D-40 (owner, 2026-12-17)
- Sync path (Bet Service): receive the bet intent with an idempotency key, persist it, and return
  immediately. Minimal validation only, to keep the experience immediate and avoid collapse from
  sequential service-by-service validation during bursts.
- Async path: the intent is published (outbox → SNS → SQS) and Wallet Service holds the funds and
  writes to the ledger. Only then is the bet **ACCEPTED**. Wallet can also reply REJECTED.
- The bet screen (available bets, history) is hydrated by Bet Service. The balance shown before
  betting comes from Wallet and is advisory.
- ADR candidate: "Accept intent fast, confirm funds async". Must list the counter-option (sync
  conditional hold inside the request) and what is given up.

### D-02 No TTL on fund holds — DECIDED
- A hold is released only by an event (bet rejected, settled, voided). TTL is rejected because it
  can recreate spent money.
- A reconciler detects holds with no matching live bet and resolves them (see O-05).

### D-03 Settlement via a versioned results inbox, batches, a dedicated queue and DLQ — DECIDED (direction)
- Cron-based delayed payouts are dropped: they break the 60 s / 5 min settlement SLO.
- Results are identified and versioned (see D-04). Settlement fans out into batches on a dedicated
  SQS queue consumed by horizontally scaled workers, with retries and a DLQ.
- Corrections after payout are handled by compensation (constitution III). The owner proposes a
  saga. Its scope is still OPEN (O-07).

### D-04 Results are idempotent and versioned — DECIDED
- Every result carries (market_id, provider_result_id, version). Same version → no-op. Older
  version → ignored. Newer version with a different outcome → correction flow.

### D-05 gRPC Settlement→Bet lookup removed — DECIDED
- Replaced by paginated retrieval of a market's bets, feeding workers as pages are read.
  The retrieval model is OPEN (O-08).

### D-06 Balance read path: read/write split + cache with versioned balance — DECIDED (direction)
- A cache holds the balance, and every balance carries a monotonic version per account.
- Clarification (AI): versioning makes staleness detectable and monotonic. It does not remove
  eventual consistency. Correctness is enforced at write time by the conditional hold, so the
  displayed balance is advisory. To state explicitly in the docs.

### D-07 Team topology — DECIDED (to challenge further)
- Wallet monolith: 2 engineers. Bet Service: 1. Settlement: 1. Floaters: 2 (one cross-trained on all
  three services as a contingency).

### D-08 Two state machines: placement and settlement — DECIDED (resolves O-04)
- placement_status: PENDING → ACCEPTED | REJECTED(reason: insufficient_funds | odds_changed |
  timeout | ...).
- settlement_status (only when ACCEPTED): OPEN → SETTLED(WON | LOST | VOID) → RESETTLED(...) on a
  provider correction. No transition ever goes backwards.
- Dropped: CREATED (merged into PENDING: the intent and its outbox row are written in one
  transaction, so "published" is not a business state), ERROR, UNKNOWN (a timeout becomes
  REJECTED(timeout), and anything stuck goes to the reconciler).

### D-09 Double-entry immutable ledger — DECIDED (resolves O-06 except money representation)
- accounts(id, owner_type, owner_id, kind, currency). kind: USER_AVAILABLE | USER_HELD | HOUSE |
  PSP_CLEARING | ...
- journal_entries(id, type, idempotency_key UNIQUE, cause_type, cause_id, reverses_entry_id,
  created_at), append-only.
- postings(id, entry_id, account_id, amount, currency), append-only. Per entry and currency the
  postings sum to 0, enforced in the DB. UPDATE/DELETE revoked.
- account_balances(account_id, balance, version): a projection updated in the same transaction,
  rebuildable as SUM(postings).
- The mutable lifecycle (APPROVED/POSTED/RECONCILED) moves to operation tables (deposits,
  withdrawals). locked_balances is replaced by the USER_HELD account.
- Flows: accept AVAILABLE −s / HELD +s (conditional WHERE balance >= s). win HELD −s, HOUSE −(p−s),
  AVAILABLE +p. loss HELD −s / HOUSE +s. void HELD −s / AVAILABLE +s. correction = reversal entry
  (reverses_entry_id) + a new entry.
- Placement never touches HOUSE (avoids the hot row, O-11).
- Still OPEN: money representation (integer minor units vs NUMERIC).

### D-10 Market catalog is preloaded, with a visibility window and a kill switch — DECIDED
- The ingestion of events/markets/selections is out of scope: the day's markets are already in the
  DB. Each market has a visibility window (from/to) and can be switched off during an incident
  (stops new intents). → ASSUMPTION for catalog ingestion.

### D-11 Odds arrive by webhook into a local price cache — DECIDED (owner rationale: real-time
fidelity, no external latency on viral/important bets)
- Owner's original design: Wallet re-validates the odds by the bet's timestamp, and the reconciler
  handles the worst case. Under AI challenge, see O-02.

### D-12 Providers expose a pull API for reconciliation — ASSUMPTION (resolves O-15)
- The payment and results providers offer a query API. Missed webhooks are recovered by pulling.
  Critical for the Validator/reconciliation modules. Goes to docs/assumptions.md, including what
  changes if it is false.

### D-13 Wallet is a modular monolith on a single SQL database, hexagonal architecture — DECIDED
- Rationale (owner): many tightly coupled wallet entities. Splitting them adds a transport layer,
  retries and waits between services. A single SQL database gives ACID atomic operations. Fewer
  people are needed to run it (contingency with 6 engineers). Modules are already separated, so it
  can be decomposed later. Hexagonal keeps the business logic portable.
- For brief Q8: patterns considered and rejected must be listed (e.g., microservices per wallet
  entity, Clean Architecture's full layering, event sourcing as the primary store).

### D-14 DynamoDB for settlement data — SUPERSEDED by D-16/D-18 (owner, 2026-12-16): settlement data stays in SQL, which also makes reporting easier
- Rationale (owner): predictable performance during settlement, easy scaling, key-only access by
  market_id, and no relational queries are needed.
- Must address O-09 (hot partition) and the cross-store hop to the SQL ledger (covered by per-bet
  idempotency, O-10).

### D-15 Step-by-step state review of every flow — DECIDED (task)
- The owner flagged the Wallet/Movements flow "to break it": walk every flow step by step with its
  state machine, so that any failure can be located fast (which state, which step, and the cause).
- Deliverable: a state-transition table per flow (trigger, guard, side effects, ledger entry,
  emitted event, timeout/stuck detection), plus a correlation id across states.

### D-16 Full modular monolith: Wallet + Bet + Settlement, one SQL database — DECIDED (resolves O-13)
- Option B of the 2026-12-16 comparison. Gains: fewer pieces, end-to-end ACID, set-based
  settlement in the DB, coherence with D-13. Gives up: failure isolation of intent intake and a
  shared write path.
- Owner's mitigation for the bottleneck: one writer + N read replicas to split traffic.
- AI challenge: read replicas offload reads only. The bottleneck identified is WRITES on a single
  primary (intent inserts + ledger transactions + settlement credits). See O-16.
- Consequences to propagate: O-08 leans to C (set-based in the DB). D-14 (DynamoDB) loses its
  purpose. SNS/SQS between Bet and Wallet are replaced by in-process async (internal outbox/worker).
  SNS/SQS remain only for downstream events.

---

## Open items (loose ends)

- [RESOLVED → D-26] **O-01 Latency SLO semantics.** p99 < 400 ms: is it time to intent received or to
  ACCEPTED/REJECTED? An SLO for time-to-acceptance (p99) is needed, otherwise the 400 ms claim is
  hollow. → ASSUMPTION + SLO in operations.md.
- [RESOLVED → D-20] **O-02 Odds at acceptance.** Which price is honored when acceptance is async and odds move many
  times per second? AI challenge on D-11: (a) odds validation inside Wallet leaks pricing into the
  money module. (b) Validating after acceptance through the reconciler means a bet may already be
  ACCEPTED at a wrong price. (c) A missed webhook is undetectable without a staleness signal.
  AI proposal: the intent captures (odds, odds_version). Bet Service checks it against the local
  cache with a tolerance policy. A per-market last-update/heartbeat age above a threshold →
  auto-suspend the market (reusing D-10's kill switch) instead of accepting at an unknown price.
  Pending the owner's decision.
- [RESOLVED → D-26] **O-03 Concurrent bets (brief Q1) under D-01.** Per-account serialization. The guarantee must
  come from the store (conditional update). Queue ordering (FIFO per user) is optional.
- ~~O-04 State names~~ → resolved by D-08.
- [RESOLVED → D-23] **O-05 Hold reconciler rule.** "Older than X" is wrong for long-running bets (futures can stay
  open for days). The rule must be: a hold with no ACCEPTED bet, or a bet in a terminal state →
  release by compensating entry.
- [RESOLVED → D-09 + D-24] **O-06 Ledger model.** Double-entry immutable pattern proposed, pending ratification. Money
  representation (integer minor units vs NUMERIC) still to decide (not a constitutional principle).
- [RESOLVED → D-21] **O-07 Clawback policy.** A correction arrives after the winner already withdrew: negative
  balance, a debt account, or the house absorbs it? Saga scope versus plain reversal entries.
- [RESOLVED → D-26] **O-08 Settlement retrieval model.** Options A–D presented. Deferred by the owner until the
  modular monolith vs. separate services question (question 5) is decided. Leaning: C if monolith, B if services.
- [MOOT → DynamoDB dropped (D-14)] **O-09 DynamoDB hot partition.** partition_key = market_id concentrates up to 500k items and
  burst writes for a single market in one partition. Write sharding (market_id#N) or another model.
  Per-partition limits are to be VERIFIED against AWS docs before citing. This is the worst case
  for DynamoDB's "predictable performance" argument (D-14): a single partition key with 500k items.
- [RESOLVED → D-26] **O-10 Idempotency granularity in settlement.** Per bet (bet_id, result_version) in the ledger,
  not per batch: a batch retry can be partially applied.
- [RESOLVED → D-09 (placement user-scoped) + D-17 (HOUSE per partition)] **O-11 Hot house account.** If every bet posts to a single house account row, it becomes a
  write hotspot at 4k–12k/s. Keep placement user-scoped (available → held).
- [RESOLVED → D-22] **O-12 Market close barrier.** Bets in flight (intent created, not yet accepted) when the market
  closes, is suspended (D-10 kill switch) or resolves: are they included, rejected or voided?
- [RESOLVED → D-16] **O-13 Monolith boundary (constitution IV).** D-13 argues for a modular monolith because of ACID
  and the cost of transport between services. The same argument applies to Bet → Wallet
  acceptance, which today crosses SNS/SQS. Open question: are Bet (and Settlement) modules of the
  same monolith or separate services? This decides O-08 and the number of stores.
  Owner's rationale for keeping Bet separate: absorb bursts on intent intake without depending on
  Wallet. Options compared (2026-12-16): A all separate · B full monolith, one DB · C one codebase
  with per-role deployables, one DB · D Bet separate + Wallet and Settlement in one monolith.
  Key facts: the queue load-levels bursts (time-to-ACCEPTED grows, see O-01). The real coupling is
  the shared DB writer, not the app tier. Single-writer capacity at burst still needs to be
  calculated.
- [RESOLVED → D-25] **O-14 On-call coverage.** 1 engineer per Bet/Settlement means a bus factor of 1, and Settlement
  pays money. Rotation math for 6 people, 24/7.
- ~~O-15 Missed webhooks~~ → D-12 (assumption). Webhook receivers must be persist-first (inbox
  table) before processing.
- [RESOLVED in direction → D-17/D-18; benchmark (src/) still pending] **O-16 Write scaling on a single primary (D-16).** Replicas do not add write capacity.
  Candidate levers, to compare with numbers: (1) capacity math first, since a single writer may
  suffice (instance limits to be VERIFIED). (2) Fewer writes per bet: intent + hold in one
  transaction, group commit. (3) Internal load-leveling: the writer drains at a sustainable rate,
  which trades away time-to-ACCEPTED (O-01). (4) Partition by user_id: placement only touches user
  accounts (O-11), so the ledger is naturally partitionable; the HOUSE account gets sharded.
  (5) A separate intake store (that is option D again). Rule: decisions that move money never read
  from a replica (replica lag).

### O-16 capacity math — first pass (2026-12-16)
Model: `specs/capacity/write_path.py` (explicit inputs; re-run to change assumptions).

| Scenario | Commits/s (2 tx) | Commits/s (1 tx) | Rows/s | WAL MB/s |
|---|---|---|---|---|
| Peak 4k bets/s | 8,000 | 4,000 | 32–40k | 14–18 |
| Burst 12k bets/s | 24,000 | 12,000 | 96–120k | 43–54 |
| Burst + one 500k market settling (7.9k/s) | 24,000 | 12,000 | 150–174k | 67–78 |
| 10x peak (40k/s) | 80,000 | 40,000 | 320–400k | 144–180 |
| 10x burst + settlement | 240,000 | 120,000 | 1.0–1.25M | 456–564 |

Supply evidence (vendor-run benchmarks, NOT independent, NOT our workload):
- pgbench TPC-B (~4 row writes/tx), r8gd 16 vCPU/128 GB local NVMe, 1 primary + 2 sync standbys:
  ~14k–25k TPS (≈56k–100k row writes/s). 4 vCPU: ~4.7k–6.2k TPS. Source: ClickHouse PostgresBench.
- Aurora PostgreSQL on Graviton4 r8g: up to 1.7x write throughput vs r6g (AWS blog, HammerDB).
  No absolute TPS figure found. → UNVERIFIED for our numbers.

Reading:
- Peak sustained fits a single large primary with headroom. Plausible, still to verify.
- Burst + settlement (~150–174k rows/s) is above the published 16 vCPU evidence. A bigger instance
  may hold it, but there is no evidence → main risk, retire it with a benchmark (src/ candidate).
- 10x does not fit any single primary → this answers brief Q7: the single writer breaks first.
- Commits are not the binding constraint if acceptance is micro-batched: the async worker accepts
  N intents per transaction with set-based conditional updates. That keeps D-01 and cuts commits
  ~100x. Row writes/WAL stay the bound.
- Pure load-leveling cost: with the writer capped at 6k accepts/s, a 60 s burst at 12k/s leaves
  360k intents of backlog. It drains at ~2k/s net once traffic drops to the 4k/s peak → ~3 min,
  so time-to-ACCEPTED reaches minutes. Unacceptable alone.

### D-17 Partition the write path from day one — DECIDED (owner, 2026-12-16)
- Owner's rationale: special events and several big events on the same day must already be
  covered, without migrating under pressure.
- AI challenge on the partition KEY: the owner's mental model is "one partition per event".
  Partitioning by event/market would (a) put a viral event's whole burst into ONE partition, which
  is the hot spot we want to avoid, and (b) split a user's balance across partitions when they bet
  on several events, losing the single-row conditional hold (brief Q1) and forcing distributed
  transactions. Partitioning by user_id spreads every event's burst across all partitions and keeps
  each user's money on one partition. Settlement of a market then runs in parallel on every
  partition (its slice of the 500k bets).
- KEY DECIDED: user_id (owner, 2026-12-16). All of a user's accounts, bets, ledger entries and
  outbox rows are co-located on the user's partition. HOUSE is one account per partition; the
  house total is computed by aggregation. Settlement of a market fans out to every partition in
  parallel.
- Pending: the technology (managed sharded Postgres vs app-level sharding vs distributed SQL),
  with an ADR against constitution IV (operable by six). The cloud is not yet formally chosen:
  the v0 diagram implies AWS (SNS/SQS/DynamoDB).

### O-17 Partitioning technology: Aurora Limitless (A) vs app-level sharding on Aurora (B) — first pass (2026-12-16)
Owner leans B: this is money, so control and observability are worth more than the ops saving.
Adding one engineer is cheaper than losing money to an opaque layer. Owner asked for numbers.
Model: `specs/capacity/shard_sizing.py`.

| Scenario (2x headroom) | B r8g.4xlarge, writer+replica, I/O-Opt | A Limitless (same RAM, +25% routers, HA) |
|---|---|---|
| Burst + settlement (174k rows/s) | 7 shards / 14 inst · ~$29k OD · ~$18k 1yr RI per month | ~1,120 ACU · ~$52k/mo at 40% avg util · ~$131k at 100% |
| 10x burst + settlement (1.25M rows/s) | 51 shards / 102 inst · ~$214k OD · ~$135k RI | ~8,160 ACU · above the 6,144 ACU default max (contact AWS) |

Qualitative findings (AWS docs):
- Limitless does NOT support triggers. Our ledger guarantees (sum-to-zero check, append-only
  enforcement) rely on triggers. Under A they would move to the application (weaker than constitution I).
- Serializable isolation is not supported (per a CN mirror of the docs, to re-verify in English).
  The shard key cannot be updated in place. One shard group per cluster. Blue/Green deployments are
  not supported, which affects the rollout plan.
- Limitless billing is ACU-hours on I/O-Optimized. No public per-ACU Limitless rate was found;
  $0.16/ACU-h is the Serverless v2 I/O-Opt rate cited by third parties → UNVERIFIED.

Price inputs: bytebase.com/dbcost (us-east-1 Aurora PostgreSQL, r8g.4xlarge $1,612 OD / $1,015 RI;
r8g.8xlarge $3,224 / $2,031; config not stated), I/O-Opt uplift ~30% (rough). All to re-check
against the AWS Price List API before they go into operations.md.

Reading: B is cheaper at both scales on these inputs, and it keeps triggers and full Postgres
features. A wins only on ops effort and elasticity: B pays for burst capacity 24/7. The cost of B is
engineering: routing, resharding, migrations on N clusters → mitigate with virtual buckets
(user_id → hash → one of e.g. 1,024 buckets → bucket-to-cluster map), so resharding moves buckets
instead of re-hashing users.

### D-18 App-level sharding on Aurora PostgreSQL, keyed by user_id with virtual buckets — DECIDED (resolves O-17)
- Owner's rationale: money first. Control and observability over an opaque managed layer; one more
  engineer is cheaper than undetected money loss.
- Supporting facts: lower cost on current (unverified) inputs. Keeps triggers for the ledger
  invariants (Limitless has none). Keeps Blue/Green for rollout. 10x stays within the model
  (Limitless needs AWS above 6,144 ACU).
- Gives up: elasticity (burst capacity is paid 24/7) and ops simplicity (routing, resharding and
  migrations on N clusters are ours).
- Design consequences: user_id → hash → 1 of 1,024 virtual buckets → bucket-to-cluster map (a
  versioned config). Each cluster = writer + cross-AZ replica. Settlement fans out per cluster.
  Cross-user/cross-shard reads (reports, analytics) go through events/CDC, never online joins.
- Team: the owner accepts that a 7th engineer may be needed. Record it in the ops/cost doc.
- To verify before docs: AWS Price List API prices, our own write benchmark (src/ slice).

### D-19 Cloud: AWS — DECIDED (owner: "safe and reliable")
- AI note: "safe and reliable" alone counts as an unjustified choice by the brief's own rule. The ADR
  needs concrete reasons: managed Aurora PostgreSQL (D-18), SNS/SQS for downstream events,
  the team's familiarity (ASSUMPTION), and an AWS region in Mexico for latency and possible data
  residency of a regulated money system (region availability and the regulatory requirement are
  to VERIFY). Alternatives to name: GCP (Cloud SQL/AlloyDB + Pub/Sub), Azure (Cosmos DB for
  PostgreSQL = managed Citus).

### D-20 Odds validated only in Bet; a stale feed suspends the market — DECIDED (resolves O-02)
- The odds check is removed from Wallet. Bet validates (odds, odds_version) of the intent against
  the local price cache.
- When the feed for a market goes stale (no update/heartbeat within a threshold), the market is
  auto-suspended (D-10 kill switch) instead of accepting at an unknown price.
- Owner's note: the cache entry lifetime must cover the whole event. Cache TTL (keeping the entry)
  and staleness (whether it is fit to accept bets) are separate signals. Interpretation to confirm
  with the owner.

### D-07 (updated) Team topology — DECIDED (owner, 2026-12-16)
- Wallet 3 · Bet 1 · Settlement 1 · Infra 1 (+ a possible 7th from D-18).
- AI challenge, still open (O-14): it is now ONE deployable monolith, so on-call is for the whole
  system, not per module. Bet and Settlement still have a bus factor of 1, and Settlement moves money.

### O-01 latency budget — first estimate (2026-12-16, AI estimate, to validate with the benchmark)
Sync: intent ack (the brief's p99 < 400 ms applies here)
| Step | p99 budget |
|---|---|
| LB/gateway + TLS + auth (JWT local verify) | 20 ms |
| Rate limit + idempotency lookup | 5 ms |
| Market state + odds cache check (in-process/Redis) | 5 ms |
| Insert intent + accept-queue row on the user's shard (1 commit, Multi-AZ) | 20–40 ms |
| App + serialization + network back | 20 ms |
| **Total** | **~70–90 ms** (≈4x margin vs 400 ms) |

Async: intent → ACCEPTED visible to the client
| Step | p99 budget | Delay driver |
|---|---|---|
| Micro-batch wait (fills at N items or T ms) | ≤ 50 ms | T knob: latency vs commits |
| Batch accept tx (conditional holds, ledger, outbox) | 30–80 ms | rows per batch, lock waits |
| Notify client (push over WebSocket/SSE vs polling) | 20–50 ms push / ≤ poll interval | biggest swing: polling at 1 s adds up to 1 s |
| **Total (no backlog)** | **~100–200 ms push** | |
| Burst with backlog | + backlog / drain rate | only if writers are undersized (O-16 sized at 2x) |
Candidate SLOs: intent ack p99 < 400 ms (brief). Time-to-decision (ACCEPTED/REJECTED) p99 < 1 s
normal, < 2 s in a burst. Main delay risks, in order: client notification by polling, an
undersized writer (backlog), lock waits from one user firing many bets at once.

### D-21 Clawback: credit within the SLA, hold withdrawals of recent winnings, debt account for shortfalls — DECIDED (resolves O-07)
- Winnings are credited within the brief's settlement SLA (95% in 60 s, all in 5 min). Delaying the
  payout would breach it.
- Withdrawal of recently settled winnings is held during a correction window (duration = ASSUMPTION,
  to justify from provider correction statistics, which we lack → question for Draftea).
- Correction after a payout: a reversal entry takes what is available. The shortfall goes to a
  USER_DEBT account, so AVAILABLE never goes below 0 (the invariant holds). A user with debt is
  RESTRICTED (no bets, no withdrawals). The next deposits settle the debt first.
  Example: AVAILABLE 30, payout 100 reversed → AVAILABLE −30, USER_DEBT +70 / HOUSE +100.
- Events: user.debt_created, user.debt_settled (risk, regulatory, notifications).
- Considered and rejected: negative balance (breaks the ≥ 0 invariant), house absorbs below a
  threshold (direct cost and abuse vector).

### D-22 In-flight intents: accept only if received ≥ N ms before suspension, plus a settlement barrier — AMENDED by D-40 (rule kept, applied as a void after the fact)
- At acceptance: if the market is not OPEN, accept only intents whose received_at is at least N ms
  earlier than the market's suspended_at. Otherwise REJECTED(market_closed). No money moves.
- N is calibrated against the odds/results feed latency (the gap between the real-world event and
  the suspension reaching us). ASSUMPTION + question for Draftea (feed latency stats).
- Timestamps come from one clock domain: received_at is assigned by the DB on intent insert, and
  suspended_at by our own ingestion of the suspension. Client clocks are never used.
- Barrier (still needed): settlement of a market starts only when it has no PENDING intents left.
  They resolve on the next batch as ACCEPTED (inside the window) or REJECTED.
- Risk to state: N > 0 knowingly accepts some bets placed after the real-world event but before the
  feed reflected it. It is bounded by N and is a deliberate business tradeoff → ADR.
- Considered: reject everything not OPEN (safest, worse UX), accept anything created before the
  suspension (past-posting exposure).

### D-23 Reconciler acts automatically only when no money moves; everything else alerts — DECIDED (resolves O-05)
- Owner's rule: automate only actions that do not move money. Everything else is an alert + manual
  runbook. An action is promoted to automatic later only when accounting agrees it is safe.
- Mapping:
  - a. Stuck PENDING intent (no hold was posted) → AUTOMATIC: retry, then REJECTED(timeout).
  - b. ACCEPTED bet skipped by settlement on a resolved market → ALERT (it also signals a settlement
    bug).
  - c. Missed void / d. missing result → the reconciler's own action is read-only (pull from the
    provider API, D-12). Inject the fetched result into the
    results inbox exactly as a late webhook would, so that the normal settlement pipeline, not the
    reconciler, moves the money. CONFIRMED by the owner (2026-12-16): AUTOMATIC by that path. If the
    provider has no result either → ALERT.
  - e. HELD ≠ Σ stakes of OPEN bets → ALERT (invariant breach, incident).
- Tradeoff to state: manual handling of b can breach the "all bets within 5 min" SLO. That is
  accepted because b is an anomaly, not the normal path. It gets an SLO on detection time.

### D-24 Money as BIGINT minor units + a currencies table — DECIDED (closes the money part of O-06)
- currencies(code PK, exponent): MXN 2, plus the second currency within 12 months.
  postings.amount BIGINT, and every account carries its currency.
- Explicit rounding rule for payouts, e.g. payout = floor(stake × odds_num / odds_den). Odds are
  stored as a rational number or a fixed scale, never as a float. The house keeps the remainder
  → state it in the ADR.
- At the API/JSON boundary amounts travel as decimal strings with a currency code, never as floats.
- Considered: NUMERIC(19,4). Rejected because of its variable size and the WAL volume at ~150k
  rows/s (O-16), and because extra decimals hide rounding.

### D-25 On-call: a single 24/7 rotation of all 6 engineers over the whole monolith — DECIDED (resolves O-14)
- Weekly primary + secondary. Each engineer is on call 2 weeks out of 6 (1 primary, 1 secondary).
- The module owner is the escalation path (best effort out of hours). Every alert has a runbook.
- Prerequisite: cross-module shadowing (Bet/Settlement ↔ Wallet), so the bus factor of 1 on Bet and
  Settlement does not block incident response.
- The 7th engineer (D-18) stays as a later option, not a prerequisite.

### D-26 Ratified SLOs and design rules — DECIDED (owner, 2026-12-16; resolves O-01, O-03, O-08, O-10)
- SLOs: intent ack p99 < 400 ms. Time-to-decision (ACCEPTED/REJECTED) p99 < 1 s normal,
  < 2 s in a burst. Client notification by push (WebSocket/SSE), not polling.
- Concurrency (brief Q1): the hold is a store-enforced conditional update on the user's partition.
  Per-user FIFO ordering is an optional optimization, never the guarantee.
- Settlement: set-based in the DB, in chunks, fanned out per shard (option C).
- Settlement idempotency: per (bet_id, result_version), enforced by a unique key in the ledger.
  Batches are only transport.

### D-27 Initial window values — DECIDED (owner, 2026-12-16)
- In-flight window (D-22) = the odds feed's p99 delivery latency, ~1 s initially.
- Correction window for withdrawing winnings (D-21) = 1 hour.
- Both are provisional, pending the providers' latency and correction statistics (questions for
  Draftea → docs/assumptions.md).

### D-28 Clarify session (2026-12-16) — scope and odds tolerance
- Singles only. Multiples/parlays are out of scope.
- Odds tolerance: ±X% margin, paid at the current odds at decision time. X is configurable,
  initially 5%. The owner wants it in an environment variable (plan level). AI note: an env var
  needs a restart or redeploy to change. During a live incident a runtime config (or per-market
  override) may be needed → decide in the plan.
- Bonus balance IN SCOPE (owner). Real money consumed first, then bonus. Winnings, voids and
  reversals return in proportion to the stake's split. The debt shortfall applies to the real part
  only. Grant, convert and expire run on the bonus team's request. AI flag: this is a scope
  expansion beyond the brief (which only says bonuses "react"). To record in assumptions.md
  as a deliberate choice with its cost (USER_BONUS account, split tracking on held funds).
- Limits: per-bettor intent rate limit (initially 10/s) + max stake per market (risk team), both configurable, refused at intake (FR-035).
- Withdrawals require approved KYC, checked at request time (FR-036). Betting has no KYC check in this system.
- Outcomes: WON/LOST/VOID only; dead heat and partial outcomes out of scope.
- Event recovery: no retention beyond delivery retries; on-demand backfill regenerates events from history with identical event ids (FR-037). AI note: event ids must be deterministic (derived from the movement/state change), not random.
- Responsible gambling: fully out of scope, enforced upstream (owner). Goes to assumptions.md with the regulatory question for Draftea.

### O-18 Monthly infrastructure cost — first estimate (2026-12-16)
Model: `specs/capacity/infra_cost.py` (us-east-1, every price tagged [3P] / [AWS-list] /
[ASSUMPTION]). Scope: infra only (owner). Team cost excluded.

| | On-demand | Committed (DB 1yr RI + 30% savings plan on compute/cache) |
|---|---|---|
| **Total / month** | **~$42k** | **~$30k** |
| Aurora compute (7 shards x writer+replica) | $29.3k (69%) | $18.5k |
| App monolith + WebSocket (scheduled scale-up for live windows) | $3.5k | $2.4k |
| Aurora storage (90 d hot ≈ 9.9 TB) | $2.2k | $2.2k |
| SNS + SQS (2.4 B events/mo, batched) | $2.1k | $2.1k |
| Observability | $1.5k | $1.5k |
| Everything else (Redis, egress, ALB, WAF, NAT, archive, misc) | $3.8k | $3.5k |

Key volume assumption: an average of 300 bets/s over the day (≈ 790 M bets/month) → ≈ $0.05 per
1,000 bets. Live windows of 6 h/day are pre-scaled (fixtures are known ahead, D-10), because a
60 s burst is shorter than any autoscaling reaction.

Cost traps found (same volume):
- API Gateway on every request ≈ $16.6k/mo → use the ALB.
- WAF on every request ≈ $9.9k/mo → WAF on write/auth paths only, rate limiting in the app.
- SQS without batching ≈ $9.5k/mo → batch receive/delete in groups of 10.
- Balance reads are 20x the bets. Pushing the balance over the existing WebSocket on change (instead of
  polling) would cut reads, egress and ALB cost. Candidate optimization; it changes the brief's
  read assumption → assumptions.md.

Levers on the dominant item (DB, 69%): headroom x2 → x1.5 (≈ −25% DB), 3-yr RI, confirm the
real rows/s per writer with the benchmark (it could cut shards in half, or double them).
Open for the plan: the compute platform (EKS vs ECS; ECS has no control-plane fee), FIFO vs
standard + per-bettor sequence numbers for ordering (FIFO costs more and has throughput limits).

### Brief Q1–Q9 coverage check (2026-12-16)
| Q | Status | Where / gap |
|---|---|---|
| 1 Concurrent bets over balance | Covered | D-26, FR-004, US1 sc.2 |
| 2 Client timeout + retry | Covered | FR-003, US1 sc.3 (retry while PENDING returns the same reference + current state) |
| 3 Settle 500k: how, how long, crash halfway | Mostly | D-26 (set-based per shard), FR-018. Estimate: 3.4 M rows → ~10 s idle, ~15 s during a 12k/s burst (7 shards x 50k rows/s, UNVERIFIED) + barrier ≤ ~2 s. Gap O-19: where chunk progress is stored and how a resume finds it |
| 4 Duplicate / out-of-order / correction | Covered | D-04, D-21, FR-016, FR-020 |
| 5 Source of truth, rebuild, prove | Partial | D-09, FR-028. Gap O-20: tamper-EVIDENCE. Grants and triggers stop the app, not a DBA. Candidate: a per-shard hash chain plus periodic anchoring to S3 Object Lock |
| 6 Events: guarantees, ordering, schema evolution | Partial | FR-023..026, FR-037. Gap O-21: schema format + registry, ordering mechanism (FIFO vs per-bettor sequence numbers), deterministic event ids |
| 7 What breaks first at 10x | Stale | The answer predates sharding (D-18). Gap O-22: redo it for the sharded design (writers/resharding, 2.4 M reads/s on the cache, 4 M WebSocket connections, SNS/SQS throughput, hot single user) |
| 8 Code organization + patterns used/rejected | Partial | D-13 (hexagonal modular monolith). Gap O-23: module map + a pattern list (used: outbox, idempotency keys, double-entry ledger, set-based batch, reconciler. Rejected: microservices, saga, event sourcing as the store, CQRS read store, Limitless) |
| 9 What we chose not to build/solve | Scattered | Gap O-24: consolidate (parlays, dead heat, responsible gambling, bonus rules, odds calc, multi-currency FX, Limitless, DynamoDB, ...) into README/assumptions |

### O-22 What breaks first at 10x — sharded design (2026-12-16)
Ordered by when each one breaks (with the current sizing):
1. **SNS publish quota — breaks at ~1x, not 10x.** AWS: 30,000 messages/s per account in us-east-1,
   shared by Publish and PublishBatch and by standard and FIFO topics (soft limit). Our 1x burst:
   12k bets/s x ~2 events + ~7.9k settled/s ≈ 32k msg/s. At 10x ≈ 320k msg/s. FIFO is worse:
   3,000 msg/s per topic, 300 per message group → FIFO is ruled out, so ordering = per-bettor
   sequence numbers on standard topics (resolves part of O-21).
   Options: raise the quota (soft); coalesce events (one event per batch per bettor); move
   downstream to a partitioned log (Kinesis Data Streams / MSK) with partition key = bettor, which
   also gives native per-key ordering and replay. → decision pending.
2. **Cache hot key** for a viral market (market state/odds read on every intent): 12k/s at 1x on a
   single key is fine. At 10x, 120k/s on ONE key = a single cache shard. Mitigation: an in-process
   cache of market state/odds in every app instance, pushed from ingestion (no network hop).
3. **Connection fan-in to the shards.** Every app instance talks to every shard. At 10x: ~140 app
   instances x pool 20 ≈ 2,800 connections per shard writer → Postgres memory/connection limits.
   Mitigation: a pooler per shard (RDS Proxy / PgBouncer) and bucket-affine workers for async
   acceptance and settlement.
4. **DB writers beyond the x2 headroom.** By design capacity grows by adding shards (bucket
   moves), but moving live buckets has lead time and operational risk → capacity plan: trigger
   resharding at 50% sustained utilization, never during live windows; rehearse in staging.
5. **Horizontal with cost only:** app fleet, WebSocket (4M connections ≈ 80 nodes), ALB, cache for
   balances (2.4M reads/s ≈ 24+ shards). Constant regardless of load: per-bettor contention (the
   rate limit caps it at 10/s).

### O-25 Downstream event transport alternatives — comparison only, NOT a change (owner, 2026-12-16)
Owner: keep SNS/SQS as the working assumption. Compare alternatives and their cost (reducing event
types, Kafka for replay). Inputs: ~1 KB events, 900/s average, 32k/s burst, 320k/s at 10x,
5 consumers, ~2.4 TB/month ingested.

| Option | 1x month | 10x month | Burst 32k/s | Replay | Ops cost (constitution IV) |
|---|---|---|---|---|---|
| A. SNS+SQS as is | ~$2.1k | ~$21k | Over the 30k/s quota → quota increase needed | No (FR-037 backfill) | Lowest |
| A'. SNS+SQS + fewer/coalesced events (~½ messages) | ~$1.1k | ~$11k | ~16k/s fits at 1x; 10x still over | No | Low. Consumers lose granularity; contract changes |
| B. Kinesis Data Streams (provisioned, per-bettor partition key) | ~$1.5–2.5k (32–80 shards, 7 d retention, fan-out) | ~$10–20k | Fits (shards sized for the burst) | Yes: 24 h–365 d retention | Medium: shard sizing/resharding, consumer checkpoints |
| C. MSK Kafka (3 brokers m7g.xlarge, RF3, 7 d) | ~$1.1k | ~$12k (≈9 x m7g.4xlarge) | Fits if brokers are sized for the burst (throughput per broker UNVERIFIED) | Yes: configurable retention, tiered storage | Highest: partitions, rebalancing, upgrades, lag |

Prices: MSK kafka.m7g.large $0.204/h and storage $0.10/GB-mo [3P + AWS localized pages];
Kinesis $0.015/shard-h, $0.014/M PUT units, extended retention $0.02/shard-h, enhanced fan-out
$0.015/consumer-shard-h + $0.013/GB [AWS-list, NOT re-verified]. Broker/shard throughput per
unit = UNVERIFIED.

Reading: per-capacity pricing (Kinesis/MSK) beats per-message pricing (SNS+SQS) at this volume,
and both give replay (which would make FR-037 backfill the >7-day fallback instead of the only
path). Reducing event types buys a 2x margin at 1x but does not solve 10x, and it shifts cost onto
consumers. Decision pending → ADR candidate "downstream event transport".
- O-25 status (owner, 2026-12-16): kept OPEN as an ADR candidate "Downstream event transport".
  Working assumption = SNS/SQS with standard topics and per-bettor sequence numbers. Known risk: the
  burst already exceeds the 30k msg/s default quota → listed among the 3 biggest risks until the
  ADR is decided.

### O-20 Tamper evidence — what is used in practice (research 2026-12-17)
- **WORM storage, the de facto standard for financial records:** S3 Object Lock in compliance mode
  was assessed by Cohasset for SEC 17a-4(f), FINRA 4511(c) and CFTC 1.31. In compliance mode no
  user, including root, can delete or shorten retention; the only escape is deleting the AWS
  account. It must be enabled at bucket creation. Legal holds are independent of retention.
- **Legal value in Mexico:** NOM-151-SCFI-2016 "constancias de conservación de mensajes de datos",
  issued by a PSC accredited by the Secretaría de Economía (e.g., Codex, Sovos/Reachcore): a
  SHA-256 digest + an accredited timestamp = legal evidence that the data existed unaltered at that
  date. Price per constancia NOT found → request quotes. Design implication: seal a periodic
  DIGEST (e.g., the daily Merkle root/hash of each shard's export), not every entry → ~7 shards x
  30 days ≈ 210 constancias/month (hourly: ~5k).
- **Costs (rough, to verify):** Object Lock has no surcharge beyond S3 storage (already in O-18,
  ~$217/mo). CDC to S3 (DMS or logical replication → Firehose) ≈ $0.1–0.6k/mo. Daily verification
  query over ~3.3 TB/month ≈ tens of $. NOM-151 constancias: per-unit quote.
- **SIDE FINDING, high impact on D-19:** sources say Mexican online betting operators must be tied to
  a SEGOB/DGJS land-based permit and "have their servers and infrastructure inside the country". If
  confirmed → AWS Mexico (Central) region instead of us-east-1. Prices differ (O-18 is
  us-east-1) and service availability must be checked (Aurora r8g, ElastiCache, MSK/Kinesis).
  The law is under reform (SEGOB, 2026). → ASSUMPTION + top question for Draftea.

### D-29 Tamper evidence: WORM copy + daily NOM-151 seal — DECIDED (owner, 2026-12-17; resolves O-20)
- CDC copies every ledger entry to S3 Object Lock (compliance mode, 5-year retention, bucket created
  with the lock enabled). A daily job compares each shard against its WORM copy (counts + digest)
  and alerts on any mismatch → incident.
- The daily digest (Merkle root/hash) of each shard's export is sealed with a NOM-151-SCFI-2016
  constancia from an accredited PSC → legal evidence in Mexico of existence and integrity at a date.
- Plus: pgaudit and break-glass DBA access, with the logs also shipped to WORM.
- Rejected: per-entry hash chain (hot-path cost and serialization, breaks under resharding), QLDB
  (discontinued), access audit alone (detects who, not what).

### O-18b Cost in Mexico (Central) mx-central-1 (2026-12-17)
- Aurora PG r8g.4xlarge: mx $1,694 OD / $1,067 1yr vs us-east-1 $1,612 / $1,015 → +5.1% [3P,
  bytebase mid-2026]. r7g also has a 3yr RI in mx ($898).
- Other services: +10% ASSUMED (no source found). One FinOps post confirms mx-central-1 is more
  expensive than us-east-1 but gives no figures.
- Result (`infra_cost.py`, incl. ~$0.5k for WORM CDC + NOM-151, D-29): **~$45.7k/mo on-demand,
  ~$32.9k/mo committed (+8–9% vs us-east-1).**
- To verify: availability of ElastiCache, MSK and Kinesis in mx-central-1 (the region opened Jan
  2025 with 3 AZs); internet egress price there; Graviton instance families offered.
- Open consequence: disaster recovery. If residency forbids running outside Mexico, there is no
  second region inside Mexico today → DR = multi-AZ only + WORM backups. State it in the risks.

### D-30 Primary region: AWS Mexico (Central) mx-central-1 — DECIDED (owner, 2026-12-17; amends D-19)
- Driver: the reported requirement that Mexican operators keep servers and infrastructure inside
  the country (to confirm with Draftea/legal, the law is under reform). Bonus: lower latency to
  Mexican bettors.
- Cost: ~$45.7k/mo on-demand, ~$32.9k committed (+8–9% vs us-east-1, O-18b).
- Preconditions before committing in docs: verify that ElastiCache, the event transport
  (SNS/SQS or the O-25 alternatives), Aurora r8g/r7g and the Graviton compute families are
  available in mx-central-1. If a service is missing, it is a design change, not a price change.
- Accepted risk: no second AWS region in Mexico today → DR = 3-AZ high availability + WORM
  backups (D-29). A cross-border DR region would need legal sign-off. → README top risks.

### D-31 Global coordination store, separate from the user shards — DECIDED (owner, 2026-12-17)
- One small unsharded Aurora PostgreSQL cluster (writer + replica, mx-central-1) holds the global
  data: markets and their state, the results inbox, settlement runs, the bucket-to-cluster map,
  the price cache source, and the reconciler state.
- User shards keep only per-user data (accounts, ledger, bets, outbox). Needs an ADR
  (constitution IV, an extra store) and a line in the cost model (~1 cluster r8g.large-class, TBD).

### D-32 Settlement crash/concurrency: leases + heartbeat + fencing tokens — DECIDED (owner; R1–R4 accepted 2026-12-17, flagged FOR LATER REVIEW by the owner)
Owner's rules:
- A worker holds a lease on a (run, shard) task and renews it by heartbeat. When the lease expires,
  another worker takes the task with a NEW fencing token. Writes carrying an older token are rejected.
- The token is validated at commit time. Chunks and finalization are idempotent. Newer result
  versions are processed in order. Admission to the market is closed before the PENDING barrier.
AI refinements (accepted by the owner. The owner confirmed the key insight: the unique key prevents double payment, not a stale version):
- (R1) **The fence must live in the same DB as the writes.** The lease and token can live in the
  coordination store, but a commit on a user shard cannot atomically check a row in another DB.
  → each shard has a `settlement_fence(run_id, token)` row. Taking a task over first bumps the fence
  in that shard. Every chunk transaction checks `token = :mine` (row lock) before COMMIT, so a zombie's
  next commit fails.
- (R2) **Version guard, the real reason fencing matters here.** Per-bet idempotency (bet_id,
  result_version) already prevents double payment by two live workers. What it does NOT prevent is
  a zombie still running v2 applying v2 after v3 has re-settled the bet. Guard on every row:
  `UPDATE bets ... WHERE settled_version < :run_version`, plus at most one active run per market
  (unique constraint in the coordination store). A new version fences the old run, which stops.
- (R3) **Order of a market close:** suspend admission → wait out the in-flight window (D-22, ~1 s)
  → PENDING barrier → settle. Finalization = idempotent upsert "shard k done for run r". The run
  completes when all shards are done.
- (R4) **A reusable "durable task" module** (lease + heartbeat + fence + idempotent steps + done marker)
  for the recurring jobs: settlement, reconciler, outbox relay, bucket moves (resharding), event
  backfill (FR-037), daily WORM/NOM-151 digest.
Alternatives considered: SQS visibility timeout as the lease (managed and simple, but no fencing
→ relies only on R2), Postgres advisory locks / SKIP LOCKED (liveness tied to the connection,
still needs fencing under a network partition), Step Functions / Temporal (durable orchestration,
but one more platform to operate for 6 people; Step Functions = vendor lock-in plus per-transition cost).

- O-19 → RESOLVED by D-32 (implicit progress: work left = bets with settled_version < run_version;
  takeover through lease expiry + fence bump in the shard). REVIEW PENDING (owner).

### D-33 Event contract: streams, ordering, identity, schemas, catalog — DECIDED (owner, 2026-12-17; resolves O-21)
- **Sequence per stream, not per bettor overall.** Streams are defined explicitly (e.g.,
  `wallet.money` per bettor, `bet.lifecycle` per bettor, `market.settlement` per market/version).
  Each stream has its own gapless sequence per partition key, assigned in the producing transaction.
  A consumer only checks gaps on the streams it is subscribed to in full. Filtered subscriptions
  must not infer losses from gaps.
- **Settlement ordering = result_version, enforced by the consumer.** SNS standard may deliver v3
  before v2. Consumers keep the last applied version per bet/market, never apply an older version
  over a newer one, and detect "future" versions. AI addition: make settlement events
  state-carrying (the bet's full outcome/payout for that version, not a delta). Then
  "latest version wins" is safe and a consumer rarely has to wait, only when it needs a strict
  sequence.
- **Deterministic event ids over the full business fact:** id = uuidv5(ns, entity + operation
  type + result version + step), e.g. `bet:{id}:settled:v3`, `bet:{id}:reversed:v2→v3`.
  A backfill reproduces the same id. A correction produces a different one.
- **Schemas:** JSON + JSON Schema, CloudEvents envelope + extensions (sequence, stream,
  partition_key, correlation_id, causation_id). Git registry with an AUTOMATIC compatibility check
  in CI (BACKWARD). Incompatible changes ship as a new version, with a coexistence/deprecation
  period carrying a date.
- **Event catalog** (to data-and-events.md): per event type → producer, consumers, stream,
  partition key, ordering policy, version, replay strategy (FR-037 backfill today; retention if
  O-25 moves to Kafka).
- **Kafka-ready (owner):** SNS at 10x is not conservative. Kafka is the most cost-effective
  alternative, but it needs specific team skills → analyze later (O-25). Design so that the
  migration is an adapter swap: a publisher port (hexagonal, D-13) with an SNS adapter now; a
  transport-neutral envelope; the partition key is already the bettor (maps to a Kafka key); avoid
  SNS-only features in the contract (per-team routing through filter policies must map to
  topics/streams, so that Kafka consumers can do the same).

### O-23 Code organization — patterns considered and REJECTED (owner's rationale, 2026-12-17)
- **Hybrid (wallet modular monolith + bet/settlement microservices)** — the starting design (v0).
  Rejected because a bet can only become ACCEPTED after the balance was checked and held, and the
  whole placement must be one ACID transaction (concurrency safety + rollback on error). The
  SNS/SQS hops between services also stretched the latency budget.
  AI precision for the defense: the latency argument applies to placement (time-to-decision,
  D-26: p99 < 1 s; intent ack < 400 ms). Settlement has its own 60 s / 5 min SLO.
- **Event sourcing** — first considered to rebuild/replay an account's current state. The
  double-entry ledger already gives that (balance = Σ postings, rebuildable and provable) without
  extra event-store infrastructure or projections.
- **Saga** — first considered for compensations. It targets distributed systems without a shared
  rollback. Once everything is a monolith on one ACID store per user, local transactions plus
  compensating ledger entries (D-21) cover it.
- **Aurora Limitless** — rejected: money requires a proven, trusted technology. Supporting facts
  (O-17): no triggers (ledger invariants), no Blue/Green, needs AWS above 6,144 ACU.
  FLAG (owner): deep dive pending, because the DB is ~69% of the budget (O-18).
- **DynamoDB** — rejected: with everything in the monolith, another DB type adds nothing (D-14).
- Still to state: CQRS with a separate read store (candidate for the rejected list).

### O-23 — CQRS: USED in a light form (owner, 2026-12-17)
- Applied because reads vastly outnumber writes (~20:1). Separate read and write models, but the
  projections stay on the existing infrastructure (account_balances projection in the user shard
  + the versioned cache, D-06) to absorb high read volume. No independent read database until
  metrics justify its cost.
- AI addition: define the trigger metrics in advance (e.g., read QPS reaching the shard writers
  > X% of their capacity, cache hit ratio < Y%, replica lag > Z s on the history screens), so that
  "until metrics justify it" is testable.
- Balance used to AUTHORIZE money movements: never the read model. Owner: "always validated
  beforehand, that is what the validation module is for". AI precision (critical): a validation
  step BEFORE the write is a check-then-act race (TOCTOU). Two concurrent bets can both pass it.
  The authoritative check must be the conditional write itself, inside the same transaction as
  the ledger entry (`UPDATE ... SET balance = balance - s WHERE balance >= s`, D-26). The
  validation module can pre-check (fast rejection, a better message), but it is never the guarantee.

### O-23 — Code organization and patterns USED (owner's rationale, 2026-12-17)
- **Modular monolith.** The monolith exists for the time-to-ACCEPTED and the single ACID placement
  transaction (see the rejected list). Modules exist to separate business scopes:
  - Ownership: whoever owns betting knows exactly where their work ends.
  - Extractability: if the business rules change and the synchronous need disappears, a module can
    become a microservice. Preconditions: very clear boundaries, DB access segregated per module,
    and inter-module calls simple enough to turn into a service call.
  - AI precisions: (a) boundaries must be ENFORCED in the build (dependency rules), or they erode.
    The tool depends on the language, which is still undecided (open). (b) betting+ledger share a
    unit of work by design. That coupling is explicit, and it is the one thing an extraction would
    have to redesign (into a reservation/saga).
- **Hexagonal.** Business rules centralized in the domain layer, so they can be tested exhaustively
  (the system moves money). Ports and adapters to adapt to a changing market: SNS+SQS → Kafka is an
  adapter swap (D-33), the same goes for the DB.
  AI precision (the DB): the port reduces the friction, but it is not transparent. The ledger relies
  on the store's guarantees (ACID transactions, conditional updates, unique constraints, row locks).
  Any replacement must offer them, so the realistic swap is "another Postgres-compatible engine",
  not any DB.
- **Idempotent consumers / inbox.** Money must never be processed more than once.
- **Idempotency keys.** AI precision on terms: idempotency keys belong to client COMMANDS (deposit,
  bet, withdrawal, PSP webhooks). Events are deduplicated by their deterministic event id (D-33).
  Same goal, two mechanisms.
- **Double-entry ledger.** Accounting readability: every movement has its counterpart (debit/credit),
  so the origin of an inconsistency can be traced.
- **Versioning (results).** Detects changes, diffs against previous versions and drives the
  compensation (reverse vN entries + apply vN+1, D-21). Also the guard of D-32 (R2).
- **Lease + fencing token (durable task).** Consistency under parallel workers, so that no two
  workers take the same task without context.
- **Set-based batch processing.** Meets 500k bets on one market: chunk + parallelize, scale the
  workers if needed, up to a point ("two pregnant women don't make a baby faster"). AI precision:
  the ceiling is the writer of each shard; parallelism = shards x chunks per shard, beyond that
  more workers only add contention.
- **Cache-aside + versioned balances.** Protects the DB from extra hits, speeds up reads, and the
  version reveals a change. With TTL alone, a change inside the TTL is invisible. AI precision:
  also invalidate on write (after commit) and keep a TTL as a safety net. The version lets the
  client detect a stale value. It does not make the cache strongly consistent (D-06).
- **Durable tasks.** Process info as state: status, attempts, lease time, access token (fence).
- **CQRS-lite** (see above). **Transactional outbox:** owner's rationale PENDING.

### O-23 — Transactional outbox (owner, 2026-12-17)
- The business change and the intent to publish its events are persisted atomically in the same
  transaction. An independent relay reads pending events and publishes them. Events keep a state
  to manage retries and failed publications. Delivery is at-least-once → consumers idempotent.
- AI precisions:
  - Relay = a durable task per shard (D-32 lease + fence): one active relay per shard, which also
    preserves the per-stream sequence order on publication.
  - A poison event must not block its stream forever: after N attempts → FAILED + alert + park, and
    the stream continues (the consumer sees a sequence gap and can request the backfill, FR-037).
  - COST WARNING (principle V): marking every row PUBLISHED is one extra UPDATE per event. At the
    burst (~32k events/s) that doubles the outbox writes and bloats Postgres (dead tuples, vacuum).
    Alternative: the relay keeps a cursor (high-water mark of sequence per shard) in its durable-task
    state. Only failures get a row in an `outbox_failed` table. The outbox table is partitioned by
    time and old partitions are DROPPED (no DELETE). Option B: CDC/logical replication reading the
    outbox. → owner to decide (O-26).
- O-26 → RESOLVED by D-35.

### D-34 Language: Go — DECIDED (owner, 2026-12-17)
- Reasons: the owner's experience (shorter learning curve, faster delivery), goroutines and
  channels as simple, efficient concurrency tools (settlement, event processing, background tasks).
- AI precisions:
  - Concurrency is bounded by the DB, not by goroutines → bounded worker pools
    (errgroup.SetLimit / semaphores) sized to the shard's connection pool. `context` deadlines tied
    to the lease, so that a worker that loses its lease stops (D-32).
  - Module boundaries in Go: `internal/` packages per module + a dependency linter in CI
    (depguard or go-arch-lint) → enforces O-23.
  - Money as int64 minor units (matches BIGINT, D-24). Floats are banned (lint rule).
  - "The team moves faster" assumes the team knows Go → state it as an assumption (ramp-up plan if not).

### D-35 Outbox keeps a state per row — DECIDED (owner, 2026-12-17; resolves O-26)
- Each outbox row has status (PENDING / PUBLISHED / FAILED), attempts, next_attempt_at, last_error.
  Owner's choice for the operability and auditability of each event. Cursor + failures table rejected.
- Accepted cost: one extra UPDATE per event (~32k/s at the burst, split across shards).
- Required mitigations:
  - Batched status updates (`UPDATE ... WHERE id = ANY($1)` per published batch), not one per event.
  - Low fillfactor + no index on status → HOT updates (no index churn).
  - Partial index only on pending rows (`WHERE status <> 'PUBLISHED'`) for the relay scan.
  - The table is partitioned by time. Old partitions are dropped after retention (events are
    already in WORM/consumers), so there is no DELETE and no long vacuum backlog.
  - Autovacuum tuned per partition.
- ADR rationale, cursor + failures rejected (analysis 2026-12-17):
  - What the cursor would give: -1 shard (back to 7 at 6.96/7, no margin; ~$4.4k OD / $2.8k
    committed in Mexico, 7–9% of the total), ~9 MB/s less WAL at the burst, an insert-only table
    (no dead tuples), no contention between producers and the relay, trivial replay.
  - Why rejected: COMMIT ORDER ≠ ID ORDER. Tx A takes id 100, tx B id 101, B commits first; the
    relay advances the cursor past 101; A commits later → event 100 is never published, SILENTLY.
    Mitigations: a safety lag (reduces, does not eliminate, adds latency) or CDC/logical replication
    (commit order by LSN, but one more component). Per-row state is correct by construction
    ("pending", not "greater than X") and answers "was X published?" with a column (support/audit).
  - Losing an event silently in a money system is worse than paying one shard.
  - Future path (DB-cost deep dive): CDC on the outbox, not an id cursor.
- TODO: add the outbox UPDATEs to `specs/capacity/write_path.py` and re-check the 2x headroom of
  the 7 shards (principle V).

### Capacity re-check after D-35 (outbox per-row state) + D-31 (coordination store) — 2026-12-17
- write_path.py: +1 row write per outbox event (status UPDATE, counted as a full row, conservative).
  Burst + 500k settlement: 173,833 → **193,750 rows/s** (+11%). 10x: 1.25M → 1.38M rows/s.
  Extra commits are negligible (batched status updates).
- shard_sizing.py: 193,750 x 2 headroom / 50k rows/s per r8g.4xlarge writer = 7.75 → **8 shards**
  (was 7, which was already at the edge: 6.96). D-18 amended: 8 shards. Side benefit: 1,024
  buckets / 8 = 128 per shard (even split).
- infra_cost.py: + the 8th shard and the coordination store (r8g.large writer + replica, ~$0.5k).
  us-east-1: $47.2k OD / $33.2k committed (was $42.4k / $30.2k).
  **mx-central-1 (D-30), the baseline: ~$50.7k/mo on-demand, ~$36.0k/mo committed** (was $45.7k / $32.9k).
  The DB is now 71% of the total.
- Owner's decision cost made visible: the per-row outbox state costs ≈ one shard ≈ $4.4k/mo OD,
  ~$2.8k committed (Mexico). Valid trade-off for operability. To revisit with the benchmark: HOT
  updates write less WAL than a full row, so the real cost may be lower.

### D-36 Business-rule questions: conservative default — DECIDED (owner, 2026-12-17)
- Brief Q9 is answered with ARCHITECTURE/technical choices, not betting-product choices.
  Correction to the AI draft, which mixed in product items (parlays, cash-out, dead heat, bonus rules).
- For any business rule outside the owner's domain experience: always the most conservative
  option (reject rather than guess; e.g., singles only, WON/LOST/VOID, reject on odds drift).
  Rationale: a technically perfect system with unfamiliar betting rules loses users. Benchmark
  other platforms (their rules + app-store user complaints) before relaxing anything.
- O-24 working template: `specs/o24-not-built.tsv` (27 rows), filled in by the owner one by one.
- D-36 applied to docs/assumptions.md: default-rule paragraph + rows B1–B9 (2026-12-17).

### O-27 Cheaper alternatives to 8 shards from day 1 — OPEN (owner raised, 2026-12-17)
Model: `specs/capacity/write_alternatives.py` (mx-central-1, I/O-Opt, unverified single-writer
ceilings above 8xl: 16xl 140k, 24xl 170k, 48xl 200k rows/s, sub-linear).
| Option | OD/mo | 1yr/mo | Capacity vs burst+settle (194k) |
|---|---|---|---|
| 0 Current 8 x 4xl pairs | $35.2k | $22.2k | 2.1x |
| 1 Vertical 48xl pair | $52.9k | $33.3k | 1.0x, no room left to grow |
| 2 16xl pair + 48xl for known events | $23.4k | $16.9k | 0.7x unplanned |
| 3 Shard-ready, 2 x 16xl pairs | $35.2k | $22.2k | 1.4x |
| 3b Shard-ready, 1 x 16xl pair | $17.6k | $11.1k | 0.7x (burst alone 1.06x) |
| L Leaner write path, 6 x 4xl pairs | $26.4k | $16.6k | 1.5x |
Findings:
- Aurora price is LINEAR in instance size, throughput is SUB-linear → the same capacity on fewer,
  bigger writers never costs less. Savings only come from: less 24/7 headroom, scheduled scaling,
  or fewer rows per bet.
- Correction: replicas are read-only, they add no write capacity (owner's option 1 wording).
- Correction: sharding by user_id does NOT break ACID for our operations. Placement, deposit,
  withdrawal = one user = one shard. Settlement is per-bet local. The cost of sharding is
  operational (routing, resharding, the fan-out barrier, cross-shard reporting), not ACID.
- Option 2 ("dedicated hardware per event") is only valid as a scheduled upsize of the SAME writer.
  A separate DB per event = partitioning by market, which breaks the bet+balance ACID tx (rejected
  in O-xx). Goal bursts happen in any big match, so they are not schedulable.
- Owner's option 3 is the 1,024-bucket design (D-17) with N=1 cluster at start: the code is
  identical, only the bucket map changes.
AI proposal (pending the owner's decision): 3b + L + settlement yields to placement during bursts,
with a benchmark as the gate and a split trigger (e.g., writer CPU > 60% sustained, or measured
headroom < 1.5x) → ~$17.6k OD / $11.1k committed (saves ~$17.6k / ~$11.1k per month vs option 0).

### D-37 Start with ONE shard-ready cluster, leaner writes, settlement yields — DECIDED (owner, 2026-12-17; resolves O-27, amends D-18)
- The 1,024-bucket routing ships from day 1 with every bucket mapped to one cluster:
  r8g.16xlarge writer + same-size standby (+ readers as needed). Splitting = changing the bucket map +
  moving buckets with the durable-task module (D-32). No code migration later.
- Leaner write path: drop the bet_history row, one balance update per user per micro-batch,
  evaluate CDC for the outbox (D-35 alternative). Target ~150k rows/s at burst + settlement.
- During a placement burst, settlement uses only the spare capacity (priority to placement).
  Accepted risk: the 95%-in-60 s SLO can slip when a market result coincides with a burst.
- Gate: a benchmark must prove the single writer's capacity, otherwise start with 2 clusters.
  Split trigger (to tune): writer CPU > 60% sustained, or measured headroom < 1.5x.
- Owner's rationale: room to scale tomorrow without painful migrations.
- Cost (infra_cost.py): **mx-central-1 ~$33.1k/mo on-demand, ~$24.9k committed** (was $50.7k / $36.0k).
  The DB drops from 71% to 55% of the total.

### D-38 Load shedding with graceful degradation — DECIDED (owner, 2026-12-17)
- Owner: when we exceed capacity, shed operations gracefully. Stop accepting new bets until the
  ones already received are processed, and tell the user ("limited capacity").
- AI precisions:
  - An ACKed intent is a promise: never shed after the ack. Shed at the edge, BEFORE any DB work.
  - Signals for admission control: depth/age of the PENDING queue, writer commit latency, replica
    lag. Adaptive concurrency limit per cluster (or per shard, after the split: only the hot shard sheds).
  - Priority order (shed first → last): history/statement reads (serve cache or stale) → new bet
    intents (429/503 + Retry-After) → withdrawals (queue, not reject) → deposits and settlement of
    already-accepted bets: never shed (money in, promises already made).
  - Fairness is kept by the per-user limit (10 intents/s, B7).
  - UX copy, conservative (D-36): avoid "limited spots" scarcity wording, which can read as
    pressure to bet (a responsible-gambling/regulatory concern). Prefer "High demand, try again in a
    few seconds" with a countdown from Retry-After. → product/legal to confirm.
- T1 assumption (owner, 2026-12-17): r8g.16xlarge writer = 140k rows/s, leaving room for normal
  activity (peak 23% with the lean path). Recorded in docs/assumptions.md. O-24 template
  regenerated after D-37/D-38 (32 rows).

### O-22b What breaks first at 10x — single shard-ready cluster (D-37), with alarm thresholds (2026-12-17)
Model: `specs/capacity/ten_x.py` (T1: 140k rows/s, lean path 9 rows/bet placement, 7.8 settlement).
Correction to T1's rounded figures: the lean path is 9 rows/bet, not 8 → peak 36k (26%), burst
108k (77%), burst + settlement 170k (121%). docs/assumptions.md T1 updated.
- **Saturation of one writer:** 15.6k bets/s placement only (3.9x sustained peak, 1.30x burst).
  8.7k bets/s while a 500k market settles at full speed.
- **Alarm thresholds (share of writer capacity, measured as rows/s or commit latency):**
  | Level | Share | Bets/s (placement only / with settlement) | Growth that reaches it |
  |---|---|---|---|
  | WARN, plan the split | 60% | 9.3k / 2.5k | peak 2.3x · burst 0.78x |
  | SPLIT trigger | 75% | 11.7k / 4.8k | peak 2.9x · burst 0.97x |
  | SHED, load shedding on | 90% | 14.0k / 7.1k | peak 3.5x · burst 1.17x |
  | SATURATED | 100% | 15.6k / 8.7k | peak 3.9x · burst 1.30x |
  Alarms use two windows: sustained (15-min p95) and burst (weekly max of 1-min peaks).
- **KEY FINDING:** at 1x the goal burst already sits at 77% → above WARN, at the SPLIT trigger.
  The single cluster works today only with settlement yielding during bursts: the settlement rate
  drops to (140k − 108k)/7.8 ≈ 4.1k bets/s during the ~60 s burst → the 95%-in-60 s SLO slips by
  about 30–60 s in an overlap. So the split is a near-term action (months), not "someday".
  Option for the owner (same price as D-37): 2 shards of r8g.8xlarge (pairs) = $17.6k OD, the same
  as 1 x 16xl, but 170k rows/s (sub-linear scaling favors smaller writers), and the bucket split
  path is exercised from day 1. Cost: shard routing + barrier fan-out live from the start.
- **Break order with load (1 cluster):**
  1. SNS publish quota (30k msg/s) — already ~1x (unchanged, O-25).
  2. The DB writer — burst at 1.3x, sustained peak at 3.9x. Action: split by buckets (75% trigger).
  3. Connection fan-in — now ALL app connections hit ONE writer; Aurora max_connections caps out
     before 10x → RDS Proxy / PgBouncer from day 1 (cheap, keep it).
  4. Cache hot key for a viral market at ~10x (unchanged: in-process market cache).
  5. Horizontal with cost only: app fleet, WebSocket (4M conns), ALB, Redis.
- **At 10x:** 1.14M rows/s → 11 shards (16xl pairs at the 75% level) ≈ $194k/mo OD (Mexico). The
  1,024 buckets allow up to 1,024 shards, so the same code path applies.
- 2026-12-17: docs/architecture.md written (context, containers, placement/settlement/failure
  sequences in Mermaid, code organization). ai/notes.md first full draft.

### D-39 Start with 2 shards of r8g.8xlarge instead of 1 x 16xl — DECIDED (owner, 2026-12-17; amends D-37)
- Same price (~$17.6k OD / $11.1k committed in Mexico, Aurora compute), 170k rows/s instead of 140k
  (sub-linear scaling favors smaller writers), and the bucket split path runs from day 1 instead of
  being tried for the first time under pressure. Cost: shard routing + barrier fan-out live from the start.
- New thresholds (ten_x.py, aggregate of 2 shards, users spread evenly by buckets): peak 21%,
  burst 64%, burst + settlement 100%. Saturation 18.9k bets/s (4.7x peak, 1.57x burst). WARN is
  reached by a 0.94x burst, SPLIT (3rd shard) by a 1.18x burst.
- T1 updated in docs/assumptions.md. Total cost unchanged: ~$33.1k OD / $24.9k committed (Mexico).
- 2026-12-17: progress dashboard published as a private artifact (Data type). Data built by
  `specs/dashboard/build_data.py` (measured: words, tasks; estimated: % per deliverable/question),
  page source in `specs/dashboard/index.html`. Re-run the script and re-upload after each session.

### O-28 Placement: two-phase (D-01) vs one-step synchronous — OPEN (owner raised, 2026-12-17)
- Inconsistency found: the owner's O-23 rationale for the monolith ("a bet is accepted only after the
  balance is checked, all in one ACID tx, within 400 ms") describes a ONE-STEP synchronous
  placement, while D-01 (two-phase, PENDING + async micro-batched acceptance) stayed recorded.
- Latency model `specs/capacity/latency.py` (p99, rough, DB time inflated by 1/(1−utilization)):
  | Scenario | A ack | A decision | B ack = decision |
  |---|---|---|---|
  | Normal peak (21%) | 69 ms | 222 ms | 88 ms |
  | Goal burst (64%) | 92 ms | 321 ms | 133 ms |
  | WARN (75%) | 110 ms | 400 ms | 170 ms |
  | SHED (90%) | 200 ms | 790 ms | 350 ms |
  Both meet the SLOs (ack < 400 ms, decision < 1 s / 2 s burst). Only B also meets the strict
  reading of the brief (the DECISION within 400 ms) at every level up to load shedding.
- Cost of B vs A (same 2 × r8g.8xlarge at 1x, so no direct saving today): lean rows 9 → 8 per
  bet; burst + settlement 100% → 93% of capacity; saturation 18.9k → 21.3k bets/s (+12%);
  10x: CORRECTION after re-running ten_x.py with 8 rows — both need 9 shards of 16xl (~$159k/mo OD);
  the earlier "11 → 10 shards, ~$18k saved" was a back-of-envelope error. The 10x saving is margin
  (burst + settlement 1.02M vs 1.14M rows/s), not a shard. Also removes the
  acceptance worker pods and the PENDING sweeper. B costs more commits/s (one per bet, not
  batched): CPU impact unmeasured, part of the T068 benchmark.

### D-40 One-step synchronous placement — DECIDED (owner, 2026-12-17; resolves O-28, supersedes D-01, amends D-22)
- POST /v1/bets runs ONE transaction on the user's shard: rate/limit checks, market state and odds
  tolerance (cache), conditional hold (`UPDATE … WHERE available >= stake`), bet INSERT already
  ACCEPTED, journal entry + postings, outbox row. Response: `201 ACCEPTED` or `422/409 REJECTED`
  with a reason. Idempotency key unique per user: a retry returns the original outcome.
- Owner rationale: this is why we moved to the monolith — the bet is accepted only after the
  balance is checked, all in one ACID transaction, within 400 ms.
- Removed: PENDING state, acceptance workers, micro-batching, decision push as a separate step,
  PENDING sweeper. Lean rows per bet 9 → 8. Commits are one per bet (CPU impact → T068).
- In-flight window (D-22) under sync: the decision happens before the suspension can be known.
  Conservative rule (D-36): when a suspension arrives, bets on that market ACCEPTED less than N ms
  before `suspended_at` are VOIDED (stake released in full, no win, `bet.voided` event, reason
  `past_post`). Same money outcome as D-22's rejection; the bettor sees "accepted" then "voided".
  Considered: a bet delay of N ms before answering (breaks the 400 ms SLO with N ≈ 1 s); keeping
  them (past-posting exposure). → question for Draftea (B10).
- Settlement barrier becomes: start a market's settlement only after (a) the past-post void sweep
  for it finished and (b) `closed_at + max placement tx time` (statement timeout 2 s) has elapsed,
  so no placement transaction that read the market as OPEN is still in flight.
- SLOs: decision p99 < 400 ms (model: 88 ms normal, 133 ms burst, 350 ms at SHED 90%); the
  separate decision SLO of D-26 collapses into it. Load shedding at 90% is what keeps the SLO.

### D-41 No code in src/ — DECIDED (owner, 2026-12-17)
- The brief makes src/ optional. The owner chose not to submit code: time goes to the design and
  its defense. Code that was not run would be indefensible anyway (no Go/Docker in this setup).
- The riskiest assumption (T1 write capacity and one commit per bet) stays an explicit, named risk
  in the README, retired by benchmark T068 as the first implementation task.

### O-24 What we chose not to build — RESOLVED (owner, 2026-12-17)
- The owner answered 27 of 32 rows (why, cost of not having it, trigger to revisit) in
  `specs/o24-not-built.tsv`. The AI drafted the other 5 (rows 4, 5, 7, 8, 16) from D-08..D-39,
  marked "[borrador IA, a confirmar]".
- Rows 5, 13, 24 and 29 were stale after D-39/D-40 and were updated. Row 13 flipped: the owner's
  own trigger ("when the SLO needs a synchronous definitive answer that one local transaction can
  guarantee within budget") is exactly what D-40 met, so two-phase is now the thing not built.
- Published in English as the Q9 section of docs/architecture.md, summarized in the README.

### D-42 Compute: ECS on EC2 (Graviton), not EKS — DECIDED (owner, 2026-12-17; closes O-24 row 23)
- Owner: the team already carries a heavy learning load and few resources; no more complexity.
  The owner has ECS experience. Kubernetes experience exists too, but in one person only.
- ECS with EC2 capacity providers (c7g, managed scaling) rather than Fargate: tasks start faster
  on warm capacity during a 60 s goal burst, and the cost model stays the same. Scheduled
  scale-up before live events (unchanged).
- Keep a migration to EKS cheap (possible outsourcing later), as guardrails from day one:
  1. Images and config orchestrator-agnostic: env vars + Secrets Manager, health endpoints,
     graceful SIGTERM, logs to stdout, OpenTelemetry.
  2. No ECS APIs in application code. Coordination (leases, fencing, durable tasks) lives in our
     DB, not in the orchestrator — it moves unchanged.
  3. One Terraform module per process type, with its inputs (CPU, memory, replicas, scaling
     signals) declared once, so they translate mechanically to Deployments/HPA.
  4. Traffic through ALB target groups, so ECS and EKS can run side by side with weighted
     routing during a migration and roll back by weight.
- Cost: −$73/month (no EKS control plane).
- Revisit: multi-cloud portability, operators or fine-grained scaling (Karpenter/KEDA) needed, or a
  team that can sustain Kubernetes on-call.

### D-43 Settlement keeps a reserved capacity floor — DECIDED (owner, 2026-12-17; amends D-37)
- Owner (O-24 rows 7 and 30): reserve capacity for settlement instead of assuming other traffic
  stops; under contention, control the admission of new bets.
- Reconciled with D-37 ("settlement yields during bursts"): settlement always keeps a floor of
  ~13k rows/s (500k bets × 7.8 rows / 300 s ≈ 8% of 170k), which guarantees the 5-minute bound.
  Above the floor it uses spare capacity and slows during placement bursts. At SHED (90%), new
  bets are refused before the floor is touched (consistent with D-38's priority order).
- Burst + floor = 96k + 13k = 109k rows/s (64%): no shedding needed at 1x.
- O-24 rows 4, 7, 8 and 16 rewritten by the owner (AI drafts replaced).

### Analyze remediation (owner, 2026-12-17)
- FR-011 rewritten: the decision comes in the response; later bet changes (voided, settled,
  resettled) and balance changes are pushed. Owner: without a push the bettor keeps refreshing,
  which is a bad experience; after a result, the bettor just waits to be told.
- T046 extended to push bet changes, with `GET /v1/bets?since=` to catch up after a reconnect.
- T070 extended with placement latency/availability burn rates, the past-post void rate, outbox
  age and SNS throttling. Owner: every alarm that helps detect problems is welcome.
