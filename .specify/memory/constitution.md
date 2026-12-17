<!--
Sync Impact Report
- Version change: 1.1.0 → 1.1.1 (PATCH: ownership rebalanced, Wallet 3 takes event schemas,
  backfill and the audit archive from Platform; 2026-12-17). Before: 1.0.0 → 1.1.0 (MINOR: new
  section "Engineering Delivery Conventions")
- Modified principles: none
- Added sections: Engineering Delivery Conventions (module ownership, incremental stacked PRs of
  ~15 files, mandatory acceptance criteria, local + dev testing per PR, an end-to-end test per
  feature). Owner decision, 2026-12-17.
- Removed sections: none
- Templates: tasks-template.md and plan-template.md read this file at runtime; no template edits
  (the scope of /speckit-constitution is this file only).
- Deferred TODOs: none
- History: 1.0.0 (2026-12-16) rejected "integer minor units" and "fail closed on doubt" as
  principles (left to the data design and ADRs).
-->

# Draftea Wallet & Bet Settlement Constitution

## Core Principles

### I. Immutable Ledger Is the Source of Truth (NON-NEGOTIABLE)

- Every balance change MUST be recorded as an entry in an append-only, double-entry ledger.
  The sum of a user's ledger entries is the authoritative balance.
- Any stored or cached balance (projection, read model, cache) is derived data. It MUST be
  rebuildable from the ledger alone, and the design MUST state how that rebuild is performed and
  how a projection is proven equal to the ledger.
- Ledger entries MUST NOT be updated or deleted. They MUST carry enough context to explain to a
  regulator what changed, why (causing operation and its external reference), and in what order.
- Retention: ledger and audit records MUST be kept immutable for at least 5 years.

Rationale: the brief requires that money is never lost, created, or paid twice, and that every
balance change is explainable. A mutable balance column cannot prove either.

### II. End-to-End Idempotency (NON-NEGOTIABLE)

- Every operation that moves money (deposit confirmation, withdrawal, bet placement, settlement,
  refund, correction) MUST require an idempotency key derived from its origin: the client request
  id, the payment provider's confirmation id, or the results provider's result id/version.
- Re-processing the same key MUST return the original outcome and MUST NOT create new ledger
  entries. Uniqueness MUST be enforced by the store, not only by application checks.
- Every inbound channel declared at-least-once (payment confirmations, results feed, internal
  messaging) MUST be designed under the assumption that duplicates and reordering will occur.

Rationale: clients retry on timeout, the payment provider re-sends confirmations, and the results
provider delivers at-least-once and out of order. Duplicates are the normal case, not an edge case.

### III. Correct by Compensation, Never by Mutation (NON-NEGOTIABLE)

- Errors, result corrections, and reversals MUST be expressed as new compensating ledger entries
  that reference the entries they offset. History is never rewritten.
- Every compensating flow MUST define its behavior when the compensation cannot be fully applied
  (for example, funds already withdrawn), and that behavior MUST be documented as an explicit
  decision, not left implicit.

Rationale: the results provider corrects results after winners are paid. Audit immutability and
explainability require that the original payout and its correction both remain visible.

### IV. Operable by Six Engineers

- Six backend engineers build and run this system, including on-call. Every new component,
  datastore, or technology MUST justify its operational cost (on-call surface, failure modes,
  expertise required) against the simpler alternative it replaces.
- Managed services are preferred over self-operated ones unless a documented reason (cost at
  scale, a hard technical limit) outweighs the operational load.
- The number of distinct datastores and messaging systems MUST be kept to the minimum that meets
  the requirements; each one requires an ADR.

Rationale: an architecture that the team cannot operate at 3 a.m. fails availability regardless of
its theoretical properties.

### V. Numbers Before Claims

- No claim about throughput, latency, capacity, durability, or cost may appear in a deliverable
  without the calculation or source that supports it (rates, sizes, p99 budgets, USD/month).
- Targets from the brief (4,000/s sustained, 12,000/s burst, ~20 reads per bet, p99 < 400 ms,
  95% of settlement in 60 s, 99.95% availability) MUST each map to an SLO with a stated
  measurement method.
- Every load-related design element MUST state what breaks first at 10× peak.

Rationale: scale and measurement are graded explicitly, and unbacked numbers are indistinguishable
from a generic AI answer.

### VI. Events Are a Public Contract

- Events consumed by other teams (notifications, bonuses, risk, analytics, regulatory) are a public
  API. They MUST be published atomically with the state change that produces them
  (transactional outbox or equivalent); dual writes are prohibited.
- Delivery is at-least-once. Every event MUST carry a unique event id for consumer deduplication,
  and its ordering guarantee MUST be stated per partition key (e.g., per user, per market).
- Event schemas MUST be versioned. Changes MUST be backward compatible; breaking changes require a
  new event type or version with a documented coexistence and deprecation period.

Rationale: downstream teams can only rely on guarantees that are written down and enforced at the
producer.

## Deliverable Constraints

- Language: all deliverables (README, docs, ADRs, specs) MUST be written in English, the language
  of the brief. Working conversation may be in Spanish.
- Repository layout and hard page limits follow the brief exactly: README.md (1 page),
  docs/assumptions.md (1 page), docs/architecture.md (6 pages), docs/data-and-events.md (5 pages),
  docs/operations.md (3 pages), docs/decisions/ (5–8 ADRs, 1 page each), specs/ (no limit),
  ai/transcripts/ (complete, unedited), ai/notes.md (1 page), src/ (optional).
- Page limits are a hard gate: a deliverable over its limit is not done.
- src/, if built, MUST be the thinnest slice that retires the riskiest part of the design, and MUST
  state which risk it retires.
- Transcripts MUST be complete and unedited, and MUST NOT contain personal or confidential data
  from any employer; how both constraints are reconciled MUST be recorded in ai/notes.md.

## Engineering Delivery Conventions

These conventions are part of the project scope: every plan and task list MUST follow them.

- **Module ownership.** The team of 6 is split by module: Wallet 3 (`ledger`, `wallet`, event
  schemas and backfill, the audit archive: WORM pipeline and NOM-151 digest), Bet 1 (`betting`,
  `markets`), Settlement 1 (`settlement`), Platform/Infra 1 (`platform`, outbox/relay,
  infrastructure, CI, observability). Ownership may be rebalanced in tasks.md to even the load;
  the module table in the task list is authoritative. Every task MUST belong to exactly one module, so
  that an engineer only takes tasks from their own module and never switches scope. Work that
  crosses modules MUST be split into a contract task (the port interface, owned by the providing
  module) and per-module implementation tasks.
- **Incremental, stacked PRs.** One task = one PR. A PR SHOULD touch about 15 files or fewer
  (generated code, lock files and fixtures excluded). Larger work MUST be split into a sequence
  where each task adds functionality on top of the previous one, reviewed as a GitHub stacked
  PR chain. Every PR in the stack MUST build and pass its tests on its own.
- **Acceptance criteria are mandatory.** Every task MUST state verifiable acceptance criteria
  (Given / When / Then or an equivalent checkable list). A task without them is not ready.
- **Tested in local and dev.** Every PR MUST pass its tests locally (unit tests plus integration
  tests against a local PostgreSQL) and MUST be deployed and checked in the dev environment
  before merge.
- **An end-to-end test closes every feature.** When all tasks of a feature (user story) are done,
  a final task MUST add an end-to-end integration test of the whole flow across modules.

## Quality Gates & Workflow

- **ADR per decision**: any decision that changes cost, correctness, or operations MUST have an ADR
  with context, options considered, choice, what is given up, and what would change the decision.
- **Explicit assumptions**: every gap, ambiguity, or conflict found in the brief MUST be recorded in
  docs/assumptions.md with the assumption taken and the question that would have been asked.
- **Verified AI**: every technical claim contributed by an AI MUST be verified (calculation,
  primary documentation, or test) or explicitly marked unverified. Where the AI was wrong or
  shallow, the override and its reason MUST be recorded in ai/notes.md.
- Spec-driven flow: specify → clarify → plan → checklist → tasks → analyze. A plan MUST pass the
  Constitution Check (principles I–VI) before tasks are generated.

## Governance

- This constitution supersedes any other practice in this repository. Specs, plans, tasks, and
  docs MUST comply; conflicts are resolved by amending the constitution or the artifact, never by
  silent deviation.
- Amendments require a stated reason, an updated Sync Impact Report, and a version bump:
  MAJOR for removing or redefining a principle, MINOR for adding a principle or materially
  expanding guidance, PATCH for clarifications.
- Any justified violation of a principle MUST be recorded in the plan's Complexity Tracking and in
  an ADR.
- Compliance is reviewed at each plan's Constitution Check and again before submission.

**Version**: 1.1.1 | **Ratified**: 2026-12-16 | **Last Amended**: 2026-12-17
