"""Shard sizing and monthly DB compute cost: app-level sharding on Aurora (option B)
vs Aurora PostgreSQL Limitless (option A). D-17 / O-16.

    python3 specs/capacity/shard_sizing.py

Every price is an INPUT with its source; none is verified against the AWS Price List API yet.
"""
import math

# --- Demand (from write_path.py) -------------------------------------------------
NEED_ROWS = {"burst + settlement": 193_750, "10x burst + settlement": 1_381_750}  # incl. outbox status updates (D-35)

# --- Supply per shard writer (ASSUMPTION, derate of vendor pgbench) --------------
# Evidence: 16 vCPU r8gd NVMe HA ≈ 14k-25k TPC-B TPS ≈ 56k-100k row writes/s (ClickHouse
# PostgresBench). Our rows carry more indexes + outbox → take the low end, then assume 32 vCPU
# scales ~1.7x (UNVERIFIED). Replace with our own benchmark (src/ slice).
ROWS_PER_WRITER = {"r8g.4xlarge": 50_000, "r8g.8xlarge": 85_000}
HEADROOM = 2.0              # size for 2x the worst observed scenario

# --- Prices, us-east-1, Aurora PostgreSQL, per instance-month --------------------
# Source: bytebase.com/dbcost (updated 2026-07-20); config (Standard vs I/O-Opt) not stated.
PRICE = {"r8g.4xlarge": (1_612, 1_015), "r8g.8xlarge": (3_224, 2_031)}  # (on-demand, 1yr RI)
IO_OPT_UPLIFT = 1.30        # I/O-Optimized instance uplift (Bytebase guide, rough)
INSTANCES_PER_SHARD = 2     # writer + 1 cross-AZ replica for failover (99.95%)

# --- Limitless (option A) --------------------------------------------------------
GIB_PER_ACU = 2             # AWS docs: 1 ACU ≈ 2 GiB
ACU_HOUR = 0.16             # UNVERIFIED: Serverless v2 I/O-Opt rate cited by 3rd parties;
                            # no published Limitless rate found. Limitless requires I/O-Opt.
ROUTER_OVERHEAD = 0.25      # ASSUMPTION: share of ACUs consumed by routers
HOURS = 730


def option_b(name, inst, mem_gib):
    rows = NEED_ROWS[name] * HEADROOM
    shards = math.ceil(rows / ROWS_PER_WRITER[inst])
    od, ri = PRICE[inst]
    n = shards * INSTANCES_PER_SHARD
    print(f"  B {inst:<12} {shards:>3} shards x{INSTANCES_PER_SHARD} = {n:>3} inst | "
          f"OD ${n*od*IO_OPT_UPLIFT:>9,.0f}/mo  1yrRI ${n*ri*IO_OPT_UPLIFT:>9,.0f}/mo (I/O-Opt)")
    return shards, mem_gib


def option_a(shards, mem_gib, util):
    acus = shards * mem_gib / GIB_PER_ACU * (1 + ROUTER_OVERHEAD)
    # Limitless shards also need HA (compute redundancy) — assumed same 2x as option B.
    acus *= INSTANCES_PER_SHARD
    print(f"  A Limitless  ~{acus:,.0f} ACU at max x {util:.0%} avg util | ${acus*util*ACU_HOUR*HOURS:>9,.0f}/mo")


for name in NEED_ROWS:
    print(f"== {name}: {NEED_ROWS[name]:,} rows/s x{HEADROOM} headroom")
    s, m = option_b(name, "r8g.4xlarge", 128)
    option_b(name, "r8g.8xlarge", 256)
    for util in (0.4, 1.0):
        option_a(s, m, util)
    print()
