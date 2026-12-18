<!-- HARD LIMIT: 3 pages. -->
# Operations

Every number below comes from a script in `specs/capacity/` (run with `python3 -I <script>`).
The binding assumption is **T1**: an r8g.8xlarge writer sustains 85k row writes/s. It is not
measured yet; benchmark T068 replaces it.

## Capacity math

**Writes bind, not reads.** One bet placed costs 8 row writes in one transaction (D-40):

- the bet row
- 2 balance updates
- 1 journal entry and 2 postings
- 1 outbox insert and 1 outbox status update

One bet settled costs 7.8 rows on average (8 for a win, 6 for a loss, plus the outbox).

| Scenario (`ten_x.py`) | Bets/s | Rows/s | Share of 2 shards (170k) |
|---|---|---|---|
| Quiet weekday | 200 | 1.6k | 1% |
| Peak sustained | 4,000 | 32k | 19% |
| Goal burst | 12,000 | 96k | 56% |
| Burst + a 500k market settling at full speed | 12,000 + 7.9k settled | 158k | 93% |
| Saturation (placement only) | 21,250 | 170k | 100% |

- **Settlement time (brief Q3).** 95% of 500k bets in 60 s means 7.9k bets/s, or 62k rows/s,
  spread over both shards in chunks of 5k. Settlement always keeps a **reserved floor of ~13k
  rows/s** (8% of capacity): enough to settle all 500k bets within 5 minutes. Above that floor it
  uses spare capacity. Under contention, new bets are shed before the floor is touched (D-43).
  The worst case, a result landing during a goal burst at full speed, still fits: 93% of
  capacity.
- **Reads.** 240k balance reads/s are served by Redis (3 shards). A cache miss goes to a shard
  replica. Reads never touch the writer.
- **Latency budget (`latency.py`, p99).**

  | Writer load | p99 placement |
  |---|---|
  | Normal | 88 ms |
  | Burst | 133 ms |
  | 90% | 350 ms |

  A fixed ~50 ms covers the edge, auth, cache and network. The rest is database time, which
  grows by 1/(1 − utilization).

**What breaks first (brief Q7).** Not the database: the **SNS publish quota**. The default is
30k msg/s per account in us-east-1 and may be lower in Mexico (to verify). The 1x burst already
needs ~32k msg/s: ~2 events per bet plus ~7.9k settled/s. That is a soft limit, so we raise it
before launch. At 10x (~320k msg/s) it is the reason to move events to a partitioned log
(MSK/Kinesis, O-25). Second come the **shard writers** on row writes, which the alarm levels
below watch. The app tier is stateless and Redis scales by shards.

| Level | Writer load | What fires | 1x growth that reaches it |
|---|---|---|---|
| WARN | 60% | Plan a split (weeks of lead time) | Peak ×3.2, burst ×1.06 |
| SPLIT | 75% | Move buckets to a new shard | Peak ×4.0, burst ×1.33 |
| SHED | 90% | Load shedding on new bets (D-38) | Peak ×4.8, burst ×1.59 |
| SATURATED | 100% | — | Peak ×5.3, burst ×1.77 |

10x (120k bets/s in a burst plus a settlement, 1.02M rows/s) needs about **9 shards** of 16xl
pairs (~$159k/month on-demand). It is reached by moving buckets, with no redesign. Below that,
these break in order:

1. Commit rate per writer (to measure in T068).
2. The Redis hot key for a viral market (mitigation: an in-process market cache).
3. Connection fan-in from app tasks to shards (mitigation: RDS Proxy per shard).

## SLOs and how we measure them

| SLO | Target | Measured as (SLI) | Alert |
|---|---|---|---|
| Placement latency | p99 < 400 ms, server side, burst included | API histogram from request in to response out, per shard | Burn rate 2% in 1 h / 5% in 6 h |
| Placement availability (live events) | 99.95% | Non-5xx share of `POST /v1/bets`. A 429 from load shedding counts as an error, so shedding spends budget | Burn rate, paged |
| Settlement speed | 95% in 60 s, 100% in 5 min | Time from inbox insert to the bet's settlement commit, per run | Run open > 5 min |
| Balance read latency | p99 < 100 ms | Redis + API histogram | Burn rate |
| Event delivery | 99.9% published < 5 s | Outbox `created_at` → `PUBLISHED` | Oldest unpublished row > 60 s |
| Money invariants | 0 breaches | Σ postings = 0 per entry; projection = Σ postings (daily, 100%); HELD = Σ open stakes; WORM digest = shard digest | Any breach pages, no auto-fix |
| Past-post voids | < 0.1% of accepted bets | `bet.voided` / `bet.accepted` per market | Above 0.1%: retune N |

**Capacity signals** feed both the alarms and admission control: rows/s per writer, commit
latency p99, replica lag, connections per proxy, and in-flight placement transactions.

## Failure modes

| Failure | Detection | Behavior | Money impact |
|---|---|---|---|
| Writer fails over (Aurora, ~30 s) | Health checks, error rate | In-flight transactions roll back; clients retry with the same key | None: retries are idempotent |
| A shard is overloaded | Commit latency, rows/s > 90% | Shed new bets with 429 + Retry-After. Deposits, settlement and withdrawals are never dropped | None |
| Settlement worker dies mid-run | Lease expires | Another worker takes the lease with a higher token and resumes from `settled_version` | None: the zombie's commit is fenced |
| Duplicate, out-of-order or corrected result | Inbox key, version | Ignored, ignored, or reversal + new run | Corrections may create DEBT |
| Result never arrives | Market ended without a result | The reconciler pulls the provider and injects it as a late webhook | None |
| Odds feed stalls | `odds_updated_at` > threshold | Market auto-suspends; past-post bets are voided | Stakes released |
| PSP sends a duplicate or loses a confirmation | Unique key / reconciliation | Duplicate absorbed; the missing one is recovered by a pull | None |
| SNS/SQS degraded | Outbox age | Events pile up in the outbox and drain later; placement continues | None |
| Redis down | Error rate | Reads fall back to replicas with shedding; placement uses the in-process market cache | None |
| Ledger tampering or a bug | Daily invariant and WORM digest check | Page; no automatic fix when money would move (D-23) | Detected within a day |
| Region loss | — | Restore from cross-region snapshots (RPO minutes, RTO hours). Multi-region active is out of scope | Documented risk |

On-call: one 24/7 rotation of all 6 engineers (D-25). Every alert above links a runbook.

## Rollout plan

1. **Dark launch.** Run settlement in shadow against the current system's results. Compare
   outcomes and ledger totals per market. Exit after 2 weeks with no difference.
2. **Load proof in staging.**
   - Run T068 (the writer benchmark) and T071 (12k bets/s for 60 s while a 500k market settles).
   - Replace T1 and the alarm levels with the measured numbers.
3. **Canary by bucket.** Route 1% of buckets (≈30k users) to the new wallet, then 10%, 50%,
   100%, each over at least one full match weekend. The bucket map makes rollback a routing change.
4. **Migrations.** Expand/contract only. The ledger is append-only, so no migration ever rewrites
   money rows.
5. **Feature flags** on the past-post window, the odds tolerance, the shedding thresholds and the
   rate limits, so the defaults (B3, B7, B10) can change without a deploy.

## Cost estimate (monthly)

`infra_cost.py`, 2 shards, with the WORM + NOM-151 archive. Rows are us-east-1 list prices; the
total applies the Mexico (Central) uplift of about 9%.

| Component | On-demand | Committed (1-yr) |
|---|---|---|
| Aurora PG: 2 shards × r8g.8xlarge writer + standby | $16.8k | $10.6k |
| Aurora storage, backups, coordination store | $3.3k | $3.1k |
| App tier on ECS (EC2) + WebSocket push | $3.4k | $2.4k |
| Redis | $1.0k | $0.7k |
| SNS + SQS (5 consumers, batched) | $2.1k | $2.1k |
| Observability | $1.5k | $1.5k |
| Network, ALB, WAF (writes only), misc | $2.1k | $2.1k |
| WORM archive + NOM-151 seal | $0.7k | $0.7k |
| **Total, mx-central-1** | **≈ $33.0k** | **≈ $24.8k** |

- The database is 55% of the bill, or about $0.04 per 1,000 bets.
- Three choices avoided ~$36k/month:
  - no API Gateway on every request (−$16.6k)
  - WAF on writes only (−$9.9k)
  - batched SQS (−$9.5k)
- Prices come from AWS lists and third-party aggregators, and Mexico pricing is partly inferred.
  All of it needs a check against the AWS calculator before committing to reservations.
