# Quickstart: validate the feature locally and in dev

## Prerequisites
- Go (≥ 1.24), Docker, `make`, k6 (for load scenarios only).
- Local topology (`docker compose`):
  - 2 PostgreSQL "shards" + 1 coordination PostgreSQL
  - Redis
  - LocalStack (SNS, SQS, S3 with Object Lock)
  - a fake PSP and a fake odds/results provider

## Run
```bash
make up          # compose up + migrations on both shards and the coordination store
make test        # unit tests (domain packages, -race)
make it          # integration tests per module (testcontainers)
make e2e         # end-to-end suites, one per user story
make fault       # kill/duplicate/reorder scenarios
```
In dev, every PR in a stack deploys its own ephemeral ECS services (`make dev-deploy`), and CI runs
`make e2e` against it.

## Validation scenarios (map to spec acceptance scenarios)

| Suite | Scenario | Expected |
|---|---|---|
| e2e/us1_placement | 100 available, two concurrent 70 stakes | One ACCEPTED, one REJECTED(insufficient_funds), available 30 |
| e2e/us1_placement | Same Idempotency-Key retried 5× | One bet, original response replayed |
| e2e/us1_placement | Odds moved 6% | REJECTED(odds_changed), no hold |
| e2e/us2_deposits | Same PSP confirmation ×3, concurrent | Credited once |
| e2e/us3_settlement | 500k bets seeded across both shards, result delivered | ≥ 95% settled in 60 s (dev/staging sizing), all in 5 min |
| fault/settlement_zombie | Kill worker after chunk 3, resume, revive zombie | Remaining bets settled once, zombie commit rejected by fence |
| e2e/us3_settlement | v3 processed, then v2 delivered | v2 ignored |
| e2e/us4_corrections | Winner with 30 available, correction flips to LOST | 30 reversed, 70 debt, bettor restricted |
| e2e/us5_reads | Balance changes during reads | Version never decreases |
| e2e/us6_withdrawals | PSP failure | Funds returned to available |
| e2e/us7_events | Rolled-back placement | No event published |
| e2e/us7_events | Backfill range | Same event ids as the originals |
| e2e/us8_audit | Recompute all balances | 100% match; UPDATE on journal_entries refused |
| e2e/us9_ops | Price feed silent past the threshold | Market auto-suspended, bet refused; a bet accepted inside the in-flight window is VOIDED and its stake released |
| load/burst.js | 12k bets/s for 60 s (staging) | Decision p99 < 400 ms, shedding only above 90% |

The data model is in [data-model.md](./data-model.md). The API and events are in
[contracts/](./contracts/).
