# Design Log (working notes → feeds /speckit-specify, ADRs and docs)

Source of truth for decisions taken in conversation and loose ends still open.
Base design: `docs/diagrams/draftea-design-v0.excalidraw` (Eric, 2026-12-16).

Status legend: **DECIDED** (owner decided) · **PROPOSED** (AI proposal, owner has not ratified) ·
**OPEN** (needs decision) · **ASSUMPTION** (goes to docs/assumptions.md)

---

## Decisions

### D-01 Two-phase bet placement: sync intent, async acceptance — DECIDED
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

### D-22 In-flight intents: accept only if received ≥ N ms before suspension, plus a settlement barrier — DECIDED (resolves O-12)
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
