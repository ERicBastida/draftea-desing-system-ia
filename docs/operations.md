<!-- HARD LIMIT: 3 pages. -->
# Operations

Every number below comes from a script in `specs/capacity/` (`python3 -I <script>`). The
binding assumption is **T1**: an r8g.8xlarge writer sustains 85k row writes/s. It is not measured
yet; benchmark T068 replaces it.

## Capacity math

**Writes bind, not reads.**
- **Placing a bet** is one transaction with 8 row writes (D-40):
  - the bet
  - 2 balance updates
  - 1 journal entry and 2 postings
  - the outbox insert and its status update
- **Settling a bet** costs 7.8 rows on average.

| Scenario (`ten_x.py`) | Bets/s | Rows/s | Share of 2 shards (170k) |
|---|---|---|---|
| Peak sustained | 4,000 | 32k | 19% |
| Goal burst | 12,000 | 96k | 56% |
| Burst + a 500k market settling at full speed | 12,000 + 7.9k settled | 158k | 93% |
| Saturation (placement only) | 21,250 | 170k | 100% |

- **Settlement (brief Q3).**
  - 95% of 500k bets in 60 s means 7.9k bets/s (62k rows/s), in chunks of 5k per shard.
  - Settlement keeps a **reserved floor of ~13k rows/s**, enough for all 500k bets in 5 minutes,
    and uses spare capacity above it.
  - Under contention, new bets are shed before the floor is touched (D-43).
- **Reads.** 240k balance reads/s come from Redis. A miss goes to a replica, never to the writer.
- **Latency (`latency.py`, p99).**

  | Writer load | p99 placement |
  |---|---|
  | Normal | 88 ms |
  | Burst | 133 ms |
  | 90% | 350 ms |

  About 50 ms is fixed (edge, auth, cache, network). Database time grows with 1/(1 − utilization).

**What breaks first (brief Q7).**
1. **The SNS publish quota, at 1x.** The default is 30k msg/s, and the 1x burst needs ~32k
   (2 events per bet plus settlements). It is a soft limit, so we raise it before launch. At 10x
   (~320k msg/s) it forces a partitioned log (MSK/Kinesis).
2. **The shard writers.** The alarm levels below watch them.

| Level | Writer load | Action | 1x growth that reaches it |
|---|---|---|---|
| WARN | 60% | Plan a split (weeks of lead time) | Peak ×3.2, burst ×1.06 |
| SPLIT | 75% | Move buckets to a new shard | Peak ×4.0, burst ×1.33 |
| SHED | 90% | Shed new bets (D-38) | Peak ×4.8, burst ×1.59 |
| SATURATED | 100% | — | Peak ×5.3, burst ×1.77 |

**At 10x** (1.02M rows/s) we need about **9 shards** of 16xl pairs (~$159k/month on-demand). We
get there by moving buckets, with no redesign. Next in line to break:
- the commit rate per writer (T068)
- a Redis hot key on a viral market (mitigation: in-process market cache)
- connections from app tasks to shards (mitigation: RDS Proxy per shard)

## SLOs and how we measure them

| SLO | Target | SLI | Alert |
|---|---|---|---|
| Placement latency | p99 < 400 ms, burst included | Server-side histogram per shard | Burn rate 2%/1 h, 5%/6 h |
| Placement availability | 99.95% in live events | Non-5xx share of `POST /v1/bets`; a shedding 429 counts as an error | Burn rate, paged |
| Settlement | 95% in 60 s, 100% in 5 min | Inbox insert → settlement commit | Run open > 5 min |
| Balance reads | p99 < 100 ms | Redis + API histogram | Burn rate |
| Event delivery | 99.9% published < 5 s | Outbox `created_at` → `PUBLISHED` | Oldest unpublished > 60 s |
| Money invariants | 0 breaches | Σ postings = 0; projection = Σ postings (daily, 100%); HELD = open stakes; WORM digest matches | Page, no auto-fix |
| Past-post voids | < 0.1% of accepted bets | `bet.voided` / `bet.accepted` | Retune the window |

The same signals drive alarms and admission control:
- rows/s per writer
- commit latency
- replica lag
- connections
- in-flight placements

## Failure modes

| Failure | Behavior | Money impact |
|---|---|---|
| Writer failover (~30 s) | In-flight transactions roll back; clients retry with the same key | None: idempotent |
| Shard overloaded | 429 + Retry-After on new bets; deposits, withdrawals, settlement continue | None |
| Settlement worker dies | Lease expires; a new worker with a higher token resumes from `settled_version` | None: the zombie is fenced |
| Duplicate / late / corrected result | Ignored, ignored, or reversal + new run | Corrections may create DEBT |
| Result never arrives | The reconciler pulls it and injects it as a late webhook | None |
| Odds feed stalls | Market auto-suspends; past-post bets voided | Stakes released |
| PSP duplicate or lost confirmation | Unique key absorbs it; reconciliation pulls the missing one | None |
| SNS/SQS degraded | Events wait in the outbox; placement continues | None |
| Redis down | Reads fall back to replicas with shedding | None |
| Ledger tampering or bug | Daily invariant + WORM check pages; no automatic fix (D-23) | Detected within a day |
| Region loss | Multi-AZ does not cover it; restore from backups (accepted risk, see Q9) | Service down until restored |

On-call: one 24/7 rotation of all 6 engineers (D-25). Every alert links a runbook.

## Rollout plan

1. **Shadow settlement.** Compare outcomes and totals per market with the current system for
   2 weeks.
2. **Staging load proof.** T068 and T071 (12k bets/s for 60 s while 500k bets settle) replace
   T1 and the alarm levels.
3. **Canary by bucket.** 1% → 10% → 50% → 100% of buckets, one match weekend each. Rollback is a
   routing change.
4. **Expand/contract migrations only.** The ledger is never rewritten.
5. **Feature flags** for the past-post window, odds tolerance, shedding thresholds and rate
   limits (B3, B7, B10).

## Cost estimate (monthly)

`infra_cost.py`: us-east-1 list prices per row; the total adds the ~9% Mexico uplift.

| Component | On-demand | Committed (1-yr) |
|---|---|---|
| Aurora: 2 shards × r8g.8xlarge writer + standby | $16.8k | $10.6k |
| Aurora storage, backups, coordination store | $3.3k | $3.1k |
| App tier on ECS (EC2) + WebSocket push | $3.4k | $2.4k |
| Redis | $1.0k | $0.7k |
| SNS + SQS (batched) | $2.1k | $2.1k |
| Observability | $1.5k | $1.5k |
| Network, ALB, WAF (writes only), misc | $2.1k | $2.1k |
| WORM archive + NOM-151 seal | $0.7k | $0.7k |
| **Total, mx-central-1** | **≈ $33.0k** | **≈ $24.8k** |

- **The database is 55% of the bill,** about $0.04 per 1,000 bets.
- **Three choices avoid ~$36k/month:**
  - no API Gateway on every request (−$16.6k)
  - WAF only on writes (−$9.9k)
  - batched SQS (−$9.5k)
- **Prices** come from AWS lists and aggregators, and Mexico prices are partly inferred. Check
  them in the AWS calculator before reserving.
