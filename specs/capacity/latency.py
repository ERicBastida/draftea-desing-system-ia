"""Placement latency p99: A two-phase (D-01) vs B one-step synchronous. Rough model, to be
replaced by the benchmark (T068).

    python3 -I specs/capacity/latency.py

DB time inflates with writer utilization: p99 = base_p99 / (1 - rho) (queueing, ASSUMPTION).
Utilization per scenario comes from ten_x.py (2 shards, D-39).
"""
FIXED = 20 + 5 + 5 + 20   # ms: LB/TLS/auth + idempotency/rate limit + market/odds cache + app/network (O-01)
PUSH = 40                 # ms: decision event → WebSocket (relay batch + gateway), ASSUMPTION
BATCH_WAIT = 50           # ms: micro-batch fills at N items or T ms (D-01 option A)

# base p99 of each DB transaction at low load (ms), ASSUMPTION (Aurora multi-AZ commit + RDS Proxy)
A_INTENT_TX = 15          # 1 insert + commit
A_ACCEPT_TX = 50          # batch of N: conditional holds, ledger, bets update, outbox
B_PLACE_TX = 30           # ~7 statements in one tx: hold, bet insert, entry, postings, outbox, seq

SCENARIOS = [("normal peak (21%)", 0.21), ("goal burst (64%)", 0.64),
             ("WARN level (75%)", 0.75), ("SHED level (90%)", 0.90)]

print(f"{'scenario':<22} | {'A ack':>6} {'A decision':>11} | {'B ack = decision':>16} | SLOs: ack 400, decision 1000/2000 ms")
for name, rho in SCENARIOS:
    k = 1 / (1 - rho)
    a_ack = FIXED + A_INTENT_TX * k
    a_dec = a_ack + BATCH_WAIT + A_ACCEPT_TX * k + PUSH
    b = FIXED + B_PLACE_TX * k
    print(f"{name:<22} | {a_ack:>5.0f}ms {a_dec:>9.0f}ms | {b:>14.0f}ms |")
