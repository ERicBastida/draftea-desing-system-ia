# ADR 0006: Transactional outbox to SNS + SQS, ordered by per-stream sequences

**Status:** Accepted (D-33, D-35; Kafka revisited in O-25) · **Owner:** Platform / Wallet 3

## Context
- Five teams react to money and bet events: notifications, bonus, risk, analytics, regulatory.
- An event must never describe a change that did not commit.
- Consumers need to deduplicate, order and replay events, and schemas will change.

## Options considered
| Option | For | Against |
|---|---|---|
| Publish after commit (dual write) | Simple | Lost or phantom events on crash |
| CDC (Debezium) from the WAL | No outbox table | Leaks the table schema as the contract; another system to run |
| Kafka / MSK | Retention, replay, partition ordering | Brokers and consumer groups to operate with 6 engineers; cost at idle |
| SNS FIFO | Ordering by group | 300 msg/s per message group limits |
| **Outbox (per-row state) → SNS standard → SQS per consumer** | Atomic with the change; managed; per-consumer DLQ and retries | No transport ordering or long retention, so we add sequences and backfill |

## Decision
- **Outbox write:** the event row is written in the same transaction as the change. It carries a
  deterministic uuidv5 id and a gapless `sequence` per `(stream, partition key)`.
- **Relay:** one relay per shard publishes in batches and tracks state per row (PENDING →
  PUBLISHED | FAILED, with attempts).
- **Envelope and schemas:** CloudEvents. Every type has a JSON Schema, and CI blocks
  non-BACKWARD changes. A breaking change ships as a new `/v2` type that coexists with `/v1`
  during a dated deprecation period.
- **Replay:** beyond SQS retention, events are rebuilt from the ledger with the same ids.

## What we give up
- **Throughput headroom:**
  - The SNS publish quota (30k msg/s, soft) is already needed at the 1x burst (~32k msg/s). We
    raise it before launch.
  - At 10x it forces a partitioned log.
- **Ordering:** consumers get it from `sequence`, not from the transport, so they must buffer or
  tolerate reordering.
- **Retention:** there is no long retention. Replays are an operator action.
- **Write cost:** 2 extra row writes per event (insert + status update).

## What would make us change our mind
- Volume past what a raised SNS quota allows: ~10x, per O-22.
- More consumers that need replay on their own.
- Event volume that makes SNS cost exceed an MSK cluster.
- The team gaining Kafka operations experience.

The publisher is a port, so the switch changes an adapter, not the contract.
