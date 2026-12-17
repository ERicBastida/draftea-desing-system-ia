"""Monthly AWS infrastructure cost estimate (us-east-1, USD) for the decided design:
modular monolith + app-level sharded Aurora PostgreSQL (D-16..D-18), cache for balance reads
(D-06), WebSocket push (D-26), SNS/SQS for downstream events (D-16), 5-year audit retention.

    python3 specs/capacity/infra_cost.py

Price tags: [3P] third-party price site, [AWS-list] AWS list price recalled, not re-fetched in this
session, [ASSUMPTION]. Everything must be re-checked against the AWS Price List API before
it goes into docs/operations.md.
"""
H = 730                     # hours per month
S = 730 * 3600              # seconds per month

# ---------------- Volume assumptions ----------------------------------------------
AVG_BETS_S = 300            # [ASSUMPTION] daily average (quiet 200/s, live windows up to 4k/s)
READS_PER_BET = 20          # brief
EVENTS_PER_BET = 3          # [ASSUMPTION] accepted/rejected + settled + money events
CONSUMERS = 5               # notifications, bonuses, risk, analytics, regulatory
SQS_BATCH = 10              # receive/delete batching (max 10 per call)
LIVE_HOURS_PER_DAY = 6      # [ASSUMPTION] hours/day provisioned for burst (fixtures are known ahead, D-10)
RESP_KB = 0.5               # [ASSUMPTION] avg response size
BYTES_PER_BET_DB = 4_250    # [ASSUMPTION] ~17 rows x 250 B (placement + settlement) incl. indexes
HOT_DAYS = 90               # [ASSUMPTION] days kept in Aurora; older → S3 archive
ARCHIVE_COMPRESSION = 5     # [ASSUMPTION] Parquet compression vs DB footprint

# ---------------- Prices -----------------------------------------------------------
AURORA_OD, AURORA_RI = 16_765, 10_556   # D-37: 1 shard-ready cluster, r8g.16xlarge writer + standby, I/O-Opt (was 8 x 4xl: 33,529 / 21,112)
COORD_OD, COORD_RI = 524, 330           # D-31 coordination store: r8g.large writer+replica, I/O-Opt [3P, 1/8 of 4xlarge price]
AURORA_STORAGE_GB = 0.225               # [3P] I/O-Optimized GB-month (AWS blog example, Bytebase)
C7G_4XL_H = 0.58                        # [3P] Holori/DoIT
C7G_2XL_H = 0.29                        # half of 4xl
EKS_H = 0.10                            # [AWS-list]
REDIS_R7G_L_H = 0.219                   # [3P] Holori
ALB_H, LCU_H = 0.0225, 0.008            # [AWS-list]
SNS_PER_M = 0.50                        # [AWS-list] standard publish
SQS_PER_M = 0.40                        # [3P] standard, base tier (FIFO 0.50)
EGRESS_GB = 0.085                       # [3P] blended 10-50 TB tier
XAZ_GB = 0.02                           # [3P] 0.01 out + 0.01 in
NAT_H, NAT_GB = 0.045, 0.045            # [AWS-list]
S3_STD_GB, GLACIER_DA_GB = 0.023, 0.00099   # [AWS-list]
WAF_PER_M = 0.60                        # [AWS-list]
SAVINGS_PLAN = 0.30                     # [ASSUMPTION] compute savings plan / RI discount on non-DB compute

bets_m = AVG_BETS_S * S
reads_m = bets_m * READS_PER_BET
events_m = bets_m * EVENTS_PER_BET

# ---------------- Compute sizing (peak vs baseline) ---------------------------------
PEAK_READS, PEAK_INTENTS = 240_000, 12_000
READS_PER_VCPU, INTENTS_PER_VCPU, WORKER_VCPU = 2_000, 500, 32   # [ASSUMPTION] to benchmark
peak_vcpu = (PEAK_READS / READS_PER_VCPU + PEAK_INTENTS / INTENTS_PER_VCPU + WORKER_VCPU) * 1.25
peak_app = -(-peak_vcpu // 16)          # c7g.4xlarge count
base_app = 4                            # 2 per AZ minimum
avg_app = (peak_app * LIVE_HOURS_PER_DAY + base_app * (24 - LIVE_HOURS_PER_DAY)) / 24
WS_CONNS_PEAK, CONNS_PER_NODE = 400_000, 50_000   # [ASSUMPTION] per c7g.2xlarge
peak_ws, base_ws = -(-WS_CONNS_PEAK // CONNS_PER_NODE), 2
avg_ws = (peak_ws * LIVE_HOURS_PER_DAY + base_ws * (24 - LIVE_HOURS_PER_DAY)) / 24

hot_gb = AVG_BETS_S * 86_400 * BYTES_PER_BET_DB * HOT_DAYS / 1e9
archive_gb_year = AVG_BETS_S * 86_400 * 365 * BYTES_PER_BET_DB / ARCHIVE_COMPRESSION / 1e9
egress_gb = (reads_m + bets_m) * RESP_KB / 1e6
lcu = max(egress_gb * 3 / H, 100_000 / 3_000)   # processed GB/h (req+resp ~3x) vs avg active conns

lines = [
    # (component, on-demand $, committed $, note)
    ("Aurora PG compute (1 cluster 16xl writer+standby)", AURORA_OD, AURORA_RI, "D-37: shard-ready, split on trigger"),
    ("Aurora coordination store (D-31, unsharded)", COORD_OD, COORD_RI, "markets, results inbox, runs, bucket map"),
    (f"Aurora storage ({HOT_DAYS} d hot ≈ {hot_gb/1e3:.1f} TB)", hot_gb * AURORA_STORAGE_GB, hot_gb * AURORA_STORAGE_GB, "cluster volume shared by replica"),
    ("Aurora backups/PITR beyond free tier", 500, 500, "ASSUMPTION"),
    (f"App monolith (peak {peak_app:.0f} / base {base_app} x c7g.4xl, avg {avg_app:.1f})", avg_app * C7G_4XL_H * H, avg_app * C7G_4XL_H * H * (1 - SAVINGS_PLAN), "scheduled scale-up before live events"),
    (f"WebSocket push (peak {peak_ws} / base {base_ws} x c7g.2xl)", avg_ws * C7G_2XL_H * H, avg_ws * C7G_2XL_H * H * (1 - SAVINGS_PLAN), "400k concurrent conns"),
    ("EKS control plane", EKS_H * H, EKS_H * H, ""),
    ("Redis cache (3 shards x primary+replica r7g.large)", 6 * REDIS_R7G_L_H * H, 6 * REDIS_R7G_L_H * H * (1 - SAVINGS_PLAN), "balances, market state, odds"),
    (f"ALB (~{lcu:.0f} LCU avg)", 2 * ALB_H * H + lcu * LCU_H * H, 2 * ALB_H * H + lcu * LCU_H * H, ""),
    (f"SNS publish ({events_m/1e9:.1f} B events/mo)", events_m / 1e6 * SNS_PER_M, events_m / 1e6 * SNS_PER_M, "standard topics"),
    (f"SQS ({CONSUMERS} consumers, batch {SQS_BATCH})", events_m * CONSUMERS * 2 / SQS_BATCH / 1e6 * SQS_PER_M, events_m * CONSUMERS * 2 / SQS_BATCH / 1e6 * SQS_PER_M, "x10 without batching"),
    (f"Internet egress (~{egress_gb/1e3:.1f} TB)", egress_gb * EGRESS_GB, egress_gb * EGRESS_GB, ""),
    ("Cross-AZ traffic", egress_gb * XAZ_GB, egress_gb * XAZ_GB, "ASSUMPTION: ≈ egress volume"),
    ("NAT gateways (3 AZ)", 3 * NAT_H * H + 500 * NAT_GB, 3 * NAT_H * H + 500 * NAT_GB, "provider calls"),
    ("WAF on write/auth endpoints only", bets_m / 1e6 * WAF_PER_M + 10, bets_m / 1e6 * WAF_PER_M + 10, "NOT on balance reads"),
    ("Observability (logs ~1.5 TB, metrics, traces)", 1_500, 1_500, "ASSUMPTION"),
    (f"Audit archive S3 + Glacier (~{archive_gb_year/1e3:.1f} TB/yr, Object Lock)", archive_gb_year * S3_STD_GB + 4 * archive_gb_year * GLACIER_DA_GB, archive_gb_year * S3_STD_GB + 4 * archive_gb_year * GLACIER_DA_GB, "steady state at year 5"),
    ("KMS, Secrets, Route 53, ECR, CI runners", 300, 300, "ASSUMPTION"),
]

od = sum(l[1] for l in lines); ri = sum(l[2] for l in lines)
print(f"{'Component':<66}{'On-demand':>11}{'Committed':>11}  Note")
for name, a, b, note in sorted(lines, key=lambda l: -l[1]):
    print(f"{name:<66}{a:>11,.0f}{b:>11,.0f}  {note}")
print(f"{'TOTAL / month':<66}{od:>11,.0f}{ri:>11,.0f}")
print(f"\nDB share of total: {lines[0][1]/od:.0%} on-demand. Per bet: ${od/bets_m*1000:.2f} per 1,000 bets")
print("\nWhat NOT to do at this volume (same assumptions):")
print(f"  API Gateway HTTP API on all requests (~$1/M):  ${(reads_m+bets_m)/1e6*1.0:>10,.0f}/mo")
print(f"  WAF on all requests ($0.60/M):                 ${(reads_m+bets_m)/1e6*WAF_PER_M:>10,.0f}/mo")
print(f"  SQS without batching:                          ${events_m*CONSUMERS*2/1e6*SQS_PER_M:>10,.0f}/mo")

# ---------------- Region: Mexico (Central) mx-central-1 ---------------------------
# Aurora: bytebase.com/dbcost (mid-2026), r8g.4xlarge mx $1,694 OD / $1,067 1yr vs us-east-1
# $1,612 / $1,015 → +5.1% [3P]. Every other service: +10% [ASSUMPTION, not found]. Availability
# of ElastiCache/MSK/Kinesis in mx-central-1 is NOT verified.
AURORA_MX, OTHER_MX = 1694 / 1612, 1.10
WORM_NOM = 500    # [ASSUMPTION] CDC to S3 Object Lock + NOM-151 constancias (D-29), quote pending
db_od, db_ri = lines[0][1], lines[0][2]
mx_od = db_od * AURORA_MX + (od - db_od) * OTHER_MX + WORM_NOM
mx_ri = db_ri * AURORA_MX + (ri - db_ri) * OTHER_MX + WORM_NOM
print(f"\nmx-central-1 (+WORM/NOM-151):  on-demand ${mx_od:,.0f}/mo  committed ${mx_ri:,.0f}/mo  "
      f"(vs us-east-1 +{mx_od/od-1:.0%} / +{mx_ri/ri-1:.0%})")
