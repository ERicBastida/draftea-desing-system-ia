# ADR 0007: Run in AWS Mexico, with a WORM archive sealed daily under NOM-151

**Status:** Accepted (D-19, D-29, D-30) · **Owner:** Wallet 3 (audit) / Platform

## Context
- Users and money are in Mexico (MXN), with a second country within 12 months.
- Records must be immutable and kept for 5 years.
- A regulator must be able to trust the history without trusting our database.
- Latency budget: p99 < 400 ms.

## Options considered
| Option | For | Against |
|---|---|---|
| us-east-1 | Cheapest (~9% less), every service available | Further from users; data-residency questions with the regulator |
| **mx-central-1** | Close to users; data stays in Mexico | ~9% more; some services and prices to verify |
| DB-only immutability (triggers, revoked grants) | Free | A DBA or a bug can still rewrite history undetected |
| Ledger database (QLDB) | Built-in verification | Deprecated by AWS |
| **S3 Object Lock (compliance mode, 5 years) + daily NOM-151 digest** | WORM that even root cannot delete; a legally recognized time stamp in Mexico | ~$700/month; a NOM-151 provider to contract |

## Decision
- **Region:** AWS mx-central-1 is the primary region.
- **WORM copy:** every journal entry and posting is copied by CDC to S3 Object Lock in
  compliance mode, kept 5 years.
- **Daily seal:** each day's digest per shard is sealed with a NOM-151 timestamp.
- **Proof:** the reconciler compares the ledger with the WORM digest every day.

## What we give up
- ~$2.7k/month against us-east-1.
- A dependency on a NOM-151 provider.
- Detection is daily, not instant.

## What would make us change our mind
- mx-central-1 lacks a service we rely on (to verify: RDS Proxy, quotas).
- The regulator requires real-time proof rather than daily sealing.
- The second country requires data residency there. Then: a region per country, with the same
  design per region.
