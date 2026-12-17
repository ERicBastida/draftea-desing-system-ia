"""Cheaper write-path alternatives to 8 shards from day 1 (owner's options 1-3, 2026-12-17).

    python3 -I specs/capacity/write_alternatives.py

Region mx-central-1 (D-30), Aurora PostgreSQL I/O-Optimized. Every number is an input.
"""
# --- Demand (write_path.py, incl. outbox status updates D-35) --------------------
PEAK_ROWS = 44_000            # 4k bets/s sustained
BURST_ROWS = 132_000          # 12k bets/s for ~60 s after a goal (happens in ANY big match)
BURST_SETTLE_ROWS = 193_750   # burst + one 500k market settling

# --- Supply per writer, rows/s (ASSUMPTION, UNVERIFIED) --------------------------
# 4xl/8xl as in shard_sizing.py. Above that a single Postgres writer scales sub-linearly
# (one WAL stream, WAL insertion locks, Aurora 4/6 quorum per commit). Benchmark replaces this.
ROWS = {"4xl": 50_000, "8xl": 85_000, "16xl": 140_000, "24xl": 170_000, "48xl": 200_000}
SIZE = {"4xl": 1, "8xl": 2, "16xl": 4, "24xl": 6, "48xl": 12}   # price scales linearly with size

# --- Price, mx-central-1, per instance-month (bytebase mid-2026, r8g.4xlarge) ----
P4XL_OD, P4XL_RI = 1_694, 1_067
IO_OPT = 1.30
H = 730


def inst(size, ri=False):
    return SIZE[size] * (P4XL_RI if ri else P4XL_OD) * IO_OPT


def pair(size, ri=False):     # writer + same-size standby (a smaller standby degrades on failover)
    return 2 * inst(size, ri)


def row(name, od, ri, cap, note):
    print(f"{name:<52} ${od:>8,.0f}  ${ri:>8,.0f}  {cap:>8,} rows/s  {cap/BURST_SETTLE_ROWS:>4.1f}x  {note}")


print(f"{'option':<52} {'OD/mo':>9}  {'1yr/mo':>9}  {'capacity':>15}  vs burst+settle\n")
row("0. Current: 8 shards x (4xl writer + standby)", 8 * pair("4xl"), 8 * pair("4xl", True),
    8 * ROWS["4xl"], "2x headroom 24/7")
row("1. One vertical writer 48xl + standby (+ readers)", pair("48xl"), pair("48xl", True),
    ROWS["48xl"], "no headroom; nothing bigger to grow into")
row("1b. One writer 24xl + standby", pair("24xl"), pair("24xl", True), ROWS["24xl"],
    "does NOT cover burst+settlement")

# 2. Base writer sized for normal burst, scheduled upsize for KNOWN big events
EVENT_HOURS = 20 * 6         # ASSUMPTION: 20 known big events/month x 6 h scale-up window
base_od, base_ri = pair("16xl"), pair("16xl", True)
extra = (pair("48xl") - pair("16xl")) / H * EVENT_HOURS
row("2. 16xl pair 24/7 + 48xl pair for known events", base_od + extra, base_ri + extra,
    ROWS["16xl"], f"{EVENT_HOURS} h/mo at 48xl; unplanned goal+settle overlap NOT covered")

# 3. Iterate: shard-ready code, start with the fewest clusters the benchmark proves
row("3. Shard-ready, start 2 shards x 16xl pair", 2 * pair("16xl"), 2 * pair("16xl", True),
    2 * ROWS["16xl"], "1.4x; same code path as 0, split buckets later")
row("3b. Shard-ready, start 1 x 16xl pair (no settle overlap)", pair("16xl"), pair("16xl", True),
    ROWS["16xl"], "covers burst alone (1.06x), not burst+settlement")

# Cheapest lever: fewer rows per bet (same 4xl shards)
import math
LEAN = 150_000   # ASSUMPTION: drop bet_history row, outbox via CDC, 1 balance update per micro-batch
n = math.ceil(LEAN * 2 / ROWS["4xl"])
row(f"L. Leaner write path (~{LEAN//1000}k rows/s) on {n} x 4xl pairs", n * pair("4xl"),
    n * pair("4xl", True), n * ROWS["4xl"], "keeps 2x headroom")

print("\nNote: price is linear in size, throughput is not. Same capacity on fewer, bigger writers")
print("never costs less; savings only come from less headroom, scheduled scaling or fewer rows.")
