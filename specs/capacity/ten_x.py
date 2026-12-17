"""Where the single shard-ready cluster saturates, and 10x (D-37, T1). Alarm thresholds.

    python3 -I specs/capacity/ten_x.py
"""
import math

# --- Supply (T1 assumption, replace with benchmark) ---------------------------
WRITER_ROWS = 170_000          # D-39: 2 shards x r8g.8xlarge (85k each); was 1 x 16xl at 140k (T1)
WARN, SPLIT, SHED = 0.60, 0.75, 0.90   # alarm levels as a share of WRITER_ROWS

# --- Lean write path (D-37) ----------------------------------------------------
# Placement, ONE transaction (D-40): bets insert ACCEPTED (1) + 2 balance updates + entry
#            + 2 postings + outbox insert (6) + outbox status update (D-35) (1)      = 8 rows/bet
#            (two-phase D-01 was 9: the PENDING insert followed by an update)
PLACE_ROWS = 1 + 6 + 1
# Settlement per bet: win 8 / loss 6 (+1 outbox status), WIN_RATIO 0.4 → 7.8 (as write_path.py)
SETTLE_ROWS = 0.4 * 8 + 0.6 * 6 + 1
SETTLE_BETS = 500_000 * 0.95 / 60          # one big market at full settlement speed

PEAK, BURST = 4_000, 12_000                # brief, bets/s

settle_rows = SETTLE_BETS * SETTLE_ROWS


def util(bets, settle=False):
    return (bets * PLACE_ROWS + (settle_rows if settle else 0)) / WRITER_ROWS


print(f"rows/bet placement {PLACE_ROWS}, settlement {SETTLE_ROWS:.1f} "
      f"({settle_rows:,.0f} rows/s for one 500k market)\n")
print("== Today (1x) on the 2 shards (aggregate; buckets spread users evenly)")
for name, b, s in [("peak sustained 4k/s", PEAK, False), ("goal burst 12k/s", BURST, False),
                   ("burst + 500k settlement", BURST, True)]:
    print(f"  {name:<28} {b*PLACE_ROWS + (settle_rows if s else 0):>9,.0f} rows/s  {util(b, s):>5.0%}")

print("\n== Saturation: bets/s at each alarm level (placement only | with a market settling)")
for name, lvl in [("WARN (plan the split)", WARN), ("SPLIT trigger", SPLIT),
                  ("SHED (load shedding on)", SHED), ("SATURATED", 1.0)]:
    only = lvl * WRITER_ROWS / PLACE_ROWS
    withs = max(0, (lvl * WRITER_ROWS - settle_rows) / PLACE_ROWS)
    print(f"  {name:<26} {lvl:>4.0%}  {only:>7,.0f} bets/s ({only/PEAK:.1f}x peak, {only/BURST:.2f}x burst)"
          f" | {withs:>7,.0f} bets/s")

print("\n== Growth factor (x today's numbers) at which the 2 shards hit each level")
for name, lvl in [("WARN", WARN), ("SPLIT", SPLIT), ("SHED", SHED), ("SATURATED", 1.0)]:
    g_peak = lvl * WRITER_ROWS / (PEAK * PLACE_ROWS)
    g_burst = lvl * WRITER_ROWS / (BURST * PLACE_ROWS)
    print(f"  {name:<10} sustained peak at {g_peak:.1f}x   goal burst at {g_burst:.2f}x")

print("\n== 10x: shards needed (each 16xl pair at 140k, kept at the SPLIT level)")
for name, rows in [("10x peak (40k/s)", 10 * PEAK * PLACE_ROWS),
                   ("10x burst (120k/s)", 10 * BURST * PLACE_ROWS),
                   ("10x burst + settlement", 10 * BURST * PLACE_ROWS + settle_rows)]:
    n = math.ceil(rows / (SPLIT * WRITER_ROWS))
    print(f"  {name:<24} {rows:>10,.0f} rows/s → {n:>2} shards ({n*2} instances), "
          f"~${n * 2 * 4 * 1694 * 1.3 / 1000:,.0f}k/mo OD mx")
