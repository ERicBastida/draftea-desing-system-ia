# ADR 0001: A modular monolith, hexagonal inside each module

**Status:** Accepted (D-13, D-16, O-23) · **Owner:** Tech Lead

## Context
- Placing a bet must check the balance, reserve the stake and record it in the ledger, all
  within 400 ms p99.
- Settlement moves money for 500k bets in 60 s.
- 6 engineers build the system and run its on-call.
- Bet, Wallet and Settlement all touch the same money rows.

## Options considered
| Option | For | Against |
|---|---|---|
| Microservices (Bet, Wallet, Settlement) | Independent deploys and scaling | A hold becomes a distributed transaction (saga + compensations); more network hops inside the 400 ms budget; 6 people running N services |
| Hybrid: a Wallet service plus a Bet service | Isolates money | Still a saga for every bet |
| **Modular monolith** | One local ACID transaction per bet; set-based settlement in SQL; one deployable to run | Shared deploy and shared failure domain; module boundaries need discipline |

## Decision
One Go codebase and one image, running as several process types:
- api
- settlement
- ingestion
- relay
- reconciler

The modules follow business contexts:
- ledger
- wallet
- betting
- markets
- settlement
- events
- platform

Each module is hexagonal: domain / app / ports / adapters. Boundaries are enforced in CI with
Go `internal/` packages and a dependency linter. Each module has a named owner.

## What we give up
- Isolated deploys: a bad release of Bet can take down Wallet.
  - Mitigations: canary by bucket, feature flags, one rollback for everything.
- Independent scaling per module. We scale per process type instead, which covers the real
  hot paths.
- Polyglot freedom.

## What would make us change our mind
- A module whose load or release cadence diverges strongly from the rest. The likely first one
  is the read path or the WebSocket gateway, which are already separate process types.
- The team growing past ~15 engineers with contention on one repository.
- Then extract along the existing ports, starting with the module that has the fewest money
  writes. Never split a bet from its hold.
