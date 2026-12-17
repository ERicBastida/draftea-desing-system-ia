# ADR 0002: An immutable double-entry ledger is the source of truth

**Status:** Accepted (D-09, D-24, D-29) · **Owner:** Wallet (ledger)

## Context
- Every balance change must be explainable to a regulator: what changed, why, and in what order.
- Records are kept for 5 years.
- Money is never lost, created or paid twice.
- Results get corrected after winners were paid.

## Options considered
| Option | For | Against |
|---|---|---|
| A mutable `balance` column plus an audit log | Simple and fast | The log and the balance can disagree; nothing proves the balance |
| Event sourcing (balance = fold of events) | Full history | Rebuild cost on every read, snapshots, team unfamiliarity; more than we need |
| **Double-entry ledger + balance projection** | Σ postings = 0 per entry catches created or lost money; the history explains every cent; the projection keeps reads and guards cheap | Two writes per movement (entry + postings) and a projection to keep in sync |

## Decision
- **Tables:** `journal_entries` (one per business event, with cause, external reference and
  idempotency key) and `postings` (signed amounts per account).
- **Append-only:** privileges are revoked, and a trigger blocks `UPDATE`/`DELETE`.
- **Corrections** are reversal entries plus new entries, never edits.
- **Projection:** `account_balances` is updated in the same transaction. It is checked against
  Σ postings daily for 100% of accounts.
- **Tamper evidence:** a WORM copy in S3 Object Lock and a daily NOM-151 seal (D-29).
- **Money representation:** `BIGINT` minor units plus a currency code, so MXN and the next
  currency are rows, not code.

## What we give up
- More rows per operation. The ledger is about 5 of the 8 rows per bet, so it largely sets the
  write capacity.
- The projection can drift if a bug bypasses the posting path. The daily check catches it, but
  only after the fact.

## What would make us change our mind
- Ledger writes becoming the dominant cost at 10x. In that case:
  - batch postings per user per transaction;
  - move cold entries to the archive sooner.
- We would not drop double entry. It is the proof the regulator asks for.
