"""Write-path capacity model for the single-primary monolith (D-16 / O-16).

Every input is explicit, so anyone can change an assumption and re-run:
    python3 specs/capacity/write_path.py
"""

# --- Brief numbers -----------------------------------------------------------
PEAK_BETS = 4_000          # bets/s sustained
BURST_BETS = 12_000        # bets/s for ~60 s after a goal
MARKET_BETS = 500_000      # open bets on one popular market
SETTLE_95_WINDOW_S = 60    # 95% of a market within 60 s

# --- Assumptions (to docs/assumptions.md) ------------------------------------
WIN_RATIO = 0.4            # share of a market's bets that win (affects rows)
ROW_BYTES_WITH_INDEXES = 300   # avg WAL bytes per row write, incl. index entries
FPW_FACTOR = 1.5           # WAL inflation from full-page writes after checkpoints
SETTLE_CHUNK = 5_000       # bets per set-based settlement transaction

# --- Rows written per operation (ledger model D-09, states D-08) -------------
# Placement, two transactions (D-01: sync intent, async acceptance):
#   tx1 intent: bets insert, bet_history insert                         = 2 rows
#   tx2 accept: 2 account_balances updates (AVAILABLE, HELD), 1 journal_entry,
#               2 postings, bets update, bet_history insert, outbox insert = 8 rows
PLACE_TX = 2
PLACE_ROWS = 2 + 8
# Placement, one transaction (intent + hold together, only possible in a monolith):
PLACE_TX_MERGED = 1
PLACE_ROWS_MERGED = 1 + 2 + 1 + 2 + 1 + 1   # bet, 2 balances, entry, 2 postings, history, outbox

# Settlement per bet (set-based, chunked):
#   win:  entry + 3 postings (HELD, HOUSE shard, AVAILABLE) + 2 balance updates (HELD, AVAILABLE)
#         + bets update + outbox                                      = 8 (HOUSE balance not kept per row)
#   loss: entry + 2 postings + 1 balance update (HELD) + bets update + outbox = 6
SETTLE_ROWS = WIN_RATIO * 8 + (1 - WIN_RATIO) * 6

# Outbox per-row state (D-35): every outbox row is later UPDATEd to PUBLISHED by the relay.
# Batched (few commits) and HOT (no index churn), but still one tuple write per event.
# Counted as a full row write → conservative. Placement emits 1 outbox row, settlement 1 per bet.
OUTBOX_STATUS_UPDATE = 1
PLACE_ROWS += OUTBOX_STATUS_UPDATE
PLACE_ROWS_MERGED += OUTBOX_STATUS_UPDATE
SETTLE_ROWS += OUTBOX_STATUS_UPDATE

settle_rate = MARKET_BETS * 0.95 / SETTLE_95_WINDOW_S


def scenario(name, bets_s, settle_s, merged=False):
    tx_per_bet = PLACE_TX_MERGED if merged else PLACE_TX
    rows_per_bet = PLACE_ROWS_MERGED if merged else PLACE_ROWS
    commits = bets_s * tx_per_bet + settle_s / SETTLE_CHUNK
    rows = bets_s * rows_per_bet + settle_s * SETTLE_ROWS
    wal_mb = rows * ROW_BYTES_WITH_INDEXES * FPW_FACTOR / 1e6
    print(f"{name:<44} {commits:>9,.0f} commits/s {rows:>10,.0f} rows/s {wal_mb:>7,.0f} MB/s WAL")


print(f"settlement rate for one 500k market: {settle_rate:,.0f} bets/s; rows/bet {SETTLE_ROWS:.1f}\n")
for merged in (False, True):
    print("== placement", "1 tx (intent+hold merged)" if merged else "2 tx (D-01 as designed)")
    scenario("quiet weekday (200/s)", 200, 0, merged)
    scenario("peak sustained (4k/s)", PEAK_BETS, 0, merged)
    scenario("burst after goal (12k/s)", BURST_BETS, 0, merged)
    scenario("burst + one 500k market settling", BURST_BETS, settle_rate, merged)
    scenario("10x peak sustained (40k/s)", PEAK_BETS * 10, 0, merged)
    scenario("10x burst (120k/s) + settlement", BURST_BETS * 10, settle_rate, merged)
    print()
