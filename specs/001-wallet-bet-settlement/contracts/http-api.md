# HTTP API contract (v1)

All money amounts are integer minor units plus an ISO 4217 currency. Every mutating request
requires an `Idempotency-Key` header (a UUID). A replay returns the original status and body.
Errors are `application/problem+json` with a stable `code`.

## Bettor API (authenticated, JWT)

| Method | Path | Purpose | Success | Errors |
|---|---|---|---|---|
| POST | `/v1/bets` | Bet `{market_id, selection_id, stake, currency, odds_seen}` + `Idempotency-Key` | `201 {bet_id, status: ACCEPTED, odds_accepted}` decided in one transaction, p99 < 400 ms (D-40). A retry with the same key returns the original outcome. | `422 {bet_id, status: REJECTED, reason: insufficient_funds \| odds_changed}`, `409 market_closed`, `422 stake_above_max`, `429 rate_limited` / `429 high_demand` + `Retry-After` (load shedding), `403 restricted_debt` |
| GET | `/v1/bets/{bet_id}` | Bet status and outcome | `200` | `404` |
| GET | `/v1/bets?since={cursor}` | The bettor's bet changes (voided, settled, resettled) since a cursor, to catch up after a reconnect | `200 {changes[], next_cursor}` | `400 invalid_cursor` |
| GET | `/v1/balance` | `{available, held, bonus, debt, withdrawable, currency, version}` | `200` (from cache, advisory) | — |
| GET | `/v1/history?cursor=` | Movements with cause and external reference | `200` | may serve stale under load |
| POST | `/v1/withdrawals` | `{amount, currency}` | `202 {withdrawal_id, status: REQUESTED}` | `403 kyc_not_approved`, `403 restricted_debt`, `422 insufficient_withdrawable`, `202 queued` under load |
| GET | `/v1/withdrawals/{id}` | Status | `200` | `404` |
| WS | `/v1/stream` | Push: `bet.decided`, `bet.settled`, `balance.changed` (each with its version) | — | — |

## Provider and PSP webhooks (mTLS + signature)

| Method | Path | Idempotency key | Notes |
|---|---|---|---|
| POST | `/v1/psp/deposits` | `psp_confirmation_id` | Persist first, then credit once. `200` on duplicates |
| POST | `/v1/psp/withdrawals` | `psp_ref + status` | COMPLETED or FAILED (FAILED returns the funds) |
| POST | `/v1/providers/odds` | `(market_id, odds_version)` | Updates the in-process price view, refreshes `odds_updated_at` |
| POST | `/v1/providers/markets` | `(market_id, change_seq)` | Visibility window, suspension, reopen |
| POST | `/v1/providers/results` | `(market_id, result_version)` | Inbox insert, then `200`. Newer version → settlement run |

## Bonus team API (service-to-service)

`POST /v1/bonus/grants`, `/v1/bonus/conversions`, `/v1/bonus/expirations`. Each is idempotent by
the bonus team's operation id and recorded as ledger movements (FR-034).

## Operator API (SSO + role)

| Method | Path | Purpose |
|---|---|---|
| POST | `/v1/ops/markets/{id}/suspend` · `/reopen` | Kill switch (FR-030) |
| POST | `/v1/ops/backfill` | `{from, to, type?, user_id?}` regenerates events with the same ids (FR-037) |
| GET | `/v1/ops/audit/{user_id}?at=` | Balance explanation at a point in time (US8, SC-007) |
| POST | `/v1/ops/buckets/{bucket}/move` | Start a bucket move to another shard (durable task) |
