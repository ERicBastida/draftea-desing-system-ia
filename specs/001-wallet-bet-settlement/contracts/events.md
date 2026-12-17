# Event contract (v1)

## Envelope (CloudEvents 1.0, JSON)

```json
{
  "specversion": "1.0",
  "id": "uuidv5(ns, 'bet:{bet_id}:settled:v3')",
  "type": "draftea.wallet.bet.settled",
  "source": "wallet-core/shard-1",
  "time": "2026-12-17T21:04:05.123Z",
  "dataschema": "schemas/events/bet.settled/v1.json",
  "subject": "bet/{bet_id}",
  "stream": "bet.lifecycle",
  "partitionkey": "{user_id}",
  "sequence": 418,
  "correlationid": "{request or result id}",
  "causationid": "{event id that caused it}",
  "data": { }
}
```

## Guarantees (D-33, FR-023..026, FR-037)

- **Delivery**: at-least-once. An event exists only if its state change committed (transactional
  outbox).
- **Identity**: `id` is deterministic from the business fact (entity + operation + result version
  + step). A backfill reproduces the same id. A correction produces a new id.
- **Ordering**: a gapless `sequence` per `(stream, partitionkey)`. A consumer subscribed to a whole
  stream can detect gaps. A consumer with filtered types must not treat gaps as losses. There is
  no total order per market.
- **Versions**: settlement events carry the full state for `result_version`. Consumers keep the
  highest version applied per bet and ignore older ones.
- **Evolution**: BACKWARD compatible only (new optional fields), checked in CI. A breaking change
  ships as `/v2` and coexists with `/v1` for a dated deprecation period.
- **Replay**: on-demand backfill from the ledger (`POST /v1/ops/backfill`). No retention beyond
  SQS retries.

## Streams

| Stream | Partition key | Event types |
|---|---|---|
| `wallet.money` | user_id | deposit.credited, withdrawal.requested/completed/failed, debt.created/settled, bonus.granted/converted/expired |
| `bet.lifecycle` | user_id | bet.accepted, bet.rejected, bet.voided, bet.settled, bet.resettled |
| `market.state` | market_id | market.suspended, market.reopened, market.settled |

## Catalog

| Event | Producer | Consumers | Key payload | Replay |
|---|---|---|---|---|
| deposit.credited | wallet | notifications, risk, analytics, regulatory, bonus | deposit_id, amount, currency, psp_ref, debt_settled | backfill |
| withdrawal.requested / completed / failed | wallet | notifications, risk, regulatory | withdrawal_id, amount, status, reason | backfill |
| bet.accepted | betting | notifications, risk, analytics, bonus | bet_id, market, selection, stake_real, stake_bonus, odds_accepted | backfill |
| bet.rejected | betting | notifications, analytics | bet_id, reason | backfill |
| bet.voided | betting | notifications, risk, analytics, regulatory, bonus | bet_id, reason (past_post), stake_real, stake_bonus released | backfill |
| bet.settled | settlement | notifications, analytics, regulatory, bonus | bet_id, result_version, outcome, payout_real, payout_bonus | backfill |
| bet.resettled | settlement | same as bet.settled | previous_version, result_version, outcome, delta | backfill |
| debt.created / settled | wallet | risk, regulatory, notifications | amount, cause_bet_id | backfill |
| bonus.granted / converted / expired | wallet | bonus, analytics | bonus_op_id, amount | backfill |
| market.suspended / reopened / settled | markets / settlement | risk, analytics, notifications | market_id, reason, result_version | backfill |

Each event has a JSON Schema in `src/schemas/events/{type}/v{n}.json`, which is the normative
definition. This table is the index.
