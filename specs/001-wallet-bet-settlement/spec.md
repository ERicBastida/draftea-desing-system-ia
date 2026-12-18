# Feature Specification: Wallet and Bet Settlement Core

**Feature Branch**: `001-wallet-bet-settlement`

**Created**: 2026-12-16

**Status**: Draft

**Input**: User description: "Wallet and bet settlement core for Draftea, built on the owner's base
design (docs/diagrams/draftea-design-v0.excalidraw) and the 26 decisions recorded in
specs/design-log.md. Scope: wallet (deposits, withdrawals, balance reads), two-phase bet placement
(sync intent, async acceptance) [superseded by D-40: one-step synchronous placement], settlement with versioned results and corrections, events for
downstream teams, and a regulator-grade audit trail."

> Decision references (D-xx) point to `specs/design-log.md`, where the rationale, the options
> considered and what each decision gives up are recorded. This spec states WHAT and WHY; HOW
> belongs to the plan.

## Clarifications

### Session 2026-12-16

- Q: Which bet types does the system cover? → A: Singles only (one selection on one market).
  Multiples/parlays are explicitly out of scope.
- Q: What odds tolerance applies between the odds the bettor saw and the current odds at
  decision time? → A: A percentage margin in either direction, configurable, initially 5%. The bet
  is paid at the current odds at decision time.
- Q: Does the wallet hold bonus balance (promotional money that can be bet but not withdrawn)? →
  A: Yes. Real money is consumed first, then bonus. Winnings and refunds return to each source in
  proportion to its share of the stake. Bonus rules (rollover, conversion, expiry) belong to the
  bonus team. The wallet only executes grant, convert and expire.
- Q: Are there per-bettor limits on placement? → A: Yes, both configurable: a per-bettor placement
  rate limit (initially 10 per second) and a maximum stake per market, set by the risk team. Any
  excess is refused at intake without moving money.
- Q: Does a bettor need approved KYC to withdraw? → A: Yes. KYC status is checked when the
  withdrawal is requested. Without approved KYC the request is refused with a reason and no money
  moves. Betting does not require a KYC check here.
- Q: Which market outcomes must settlement support besides win/lose/void? → A: Only WON, LOST
  and VOID. Dead heats and partial (half-win/half-lose) outcomes are out of scope.
- Q: How long can a consumer team be down and still recover missed events? → A: No retention
  beyond delivery retries. Recovery is on-demand backfill: events are regenerated from the
  5-year history with identical event identifiers.
- Q: Must this system enforce responsible-gambling restrictions (self-exclusion, user-set deposit
  limits)? → A: No. They are fully out of scope and enforced before requests reach this system.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Place a bet with an instant answer and guaranteed funds (Priority: P1)

A bettor picks a selection at the displayed odds and stakes an amount. The platform answers in
the same request: the bet is either ACCEPTED or REJECTED (with a reason), in under 400 ms. Once a
bet is ACCEPTED, its stake is reserved and can no longer be spent elsewhere. A bettor can never
spend the same money twice, however fast they bet. (D-40, D-08, D-26)

**Why this priority**: Bet placement is the revenue path and the source of the hardest burst
(12,000 per second after a goal). Placement and the money guarantee are inseparable: without them
nothing else matters.

**Independent Test**: Seed a funded account and an open market, then fire concurrent and repeated
placement requests. Verify the response times, the decisions, the reserved amounts
and that the spendable balance never goes below zero.

**Acceptance Scenarios**:

1. **Given** a bettor with 100 available and an open market, **When** they place a 40 stake,
   **Then** the response says ACCEPTED with a bet reference, and the balance shows 60 available
   and 40 reserved.
2. **Given** a bettor with 100 available, **When** two 70 stakes arrive at the same instant,
   **Then** exactly one becomes ACCEPTED and the other becomes REJECTED (insufficient funds), and the
   available balance ends at 30.
3. **Given** a placement whose response was lost by the client, **When** the client retries
   with the same request identifier, **Then** it receives the original bet reference and outcome,
   and no second bet or second reservation exists.
4. **Given** odds that moved more than the configured margin (initially 5%) between display and
   decision,
   **When** the bet is placed, **Then** it is REJECTED (odds changed) and no money is
   reserved. (D-20)
5. **Given** a market that is suspended or closed, **When** a new bet arrives, **Then** it is
   REJECTED (market closed) at once.
6. **Given** a bet ACCEPTED less than the in-flight window before its market is suspended,
   **When** the suspension arrives, **Then** the bet is VOIDED (past-post) and its full stake
   returns to the bettor's available balance. Bets accepted earlier than the window stand.
   (D-22, D-40)

---

### User Story 2 - Deposits credited exactly once (Priority: P1)

The external payment provider confirms deposits and sometimes sends the same confirmation more than
once. Each real deposit increases the bettor's available balance exactly once, and the platform can
recover confirmations it never received. (D-12, constitution II)

**Why this priority**: Money creation by duplicate crediting is a direct loss. Bettors cannot bet
without funds.

**Independent Test**: Deliver the same confirmation several times, concurrently and out of order,
plus a confirmation that is only discoverable by querying the provider. Verify one credit per
deposit.

**Acceptance Scenarios**:

1. **Given** a deposit confirmation for 200, **When** it is received three times, **Then** the
   bettor's available balance increases by exactly 200 once, and every repeat is acknowledged
   without effect.
2. **Given** a confirmation that never arrived, **When** reconciliation queries the provider and
   finds it, **Then** it is processed through the same path as a received confirmation and
   credited once.
3. **Given** a bettor with outstanding debt (see User Story 4), **When** a deposit is credited,
   **Then** the debt is settled first and only the remainder becomes available. (D-21)

---

### User Story 3 - A resolved market is settled fast and exactly once (Priority: P1)

The results provider publishes an outcome per market. Delivery is at-least-once, may be out of
order, and may later be corrected. When a market resolves, every accepted bet on it is settled:
winners are credited, losers are closed, and voided bets are refunded. This happens within the
brief's time objective, even for a market with 500,000 open bets, and it survives a process dying
halfway. (D-03, D-04, D-26)

**Why this priority**: It is the second money-moving path, and it has a contractual time
objective. Paying twice or not paying are both critical failures.

**Independent Test**: Seed a market with a large number of accepted bets and deliver its result.
Include a duplicate, an older version arriving later, and a forced interruption mid-way. Verify the
completion time, that every bet is settled once, and the final balances.

**Acceptance Scenarios**:

1. **Given** a market with 500,000 accepted bets, **When** its result arrives, **Then** at least
   95% of the bets are settled within 60 seconds and all within 5 minutes.
2. **Given** a result already processed, **When** the same result version arrives again, **Then**
   nothing changes.
3. **Given** version 3 of a result already processed, **When** version 2 arrives late, **Then** it
   is ignored.
4. **Given** settlement interrupted after part of the bets were settled, **When** it resumes,
   **Then** the remaining bets are settled and the already settled ones are not settled again.
5. **Given** a market that just closed, **When** its result arrives, **Then** settlement starts
   only after the past-post void check has run and no placement that saw the market open can
   still commit. (D-22, D-40)
6. **Given** a void outcome, **When** it is settled, **Then** each stake returns to the bettor's
   available balance.

---

### User Story 4 - Corrections after payout without rewriting history (Priority: P2)

The results provider corrects a result after winners were already paid. The platform reverses the
original outcome and applies the corrected one. It never edits or deletes past records. If the
bettor no longer has enough funds, the shortfall becomes a debt rather than a negative balance,
and the bettor is restricted until the debt is settled. (D-21, constitution III)

**Why this priority**: Corrections are infrequent, but they are the case where money can most
easily be paid twice or lost, and the one a regulator will ask about.

**Independent Test**: Settle a market, let a winner spend part of the winnings on new bets, then
deliver a correction that flips the outcome. Verify the reversal, the re-settlement, the debt and
the restriction.

**Acceptance Scenarios**:

1. **Given** a winner credited 100 who still has 100 available, **When** a correction flips the bet
   to lost, **Then** a reversal takes 100 back, the bet shows the corrected outcome, and both the
   original payout and its reversal remain visible in the history.
2. **Given** a winner credited 100 who has only 30 available, **When** the correction arrives,
   **Then** 30 is taken back, 70 is recorded as debt, the available balance is 0, and the bettor
   can neither bet nor withdraw until the debt is settled.
3. **Given** winnings settled less than the correction window ago, **When** the bettor requests a
   withdrawal of them, **Then** that portion is not withdrawable until the window ends.
   Other funds remain withdrawable.

---

### User Story 5 - Read my balance constantly (Priority: P2)

Bettors read their balance about 20 times per bet placed (roughly 80,000 reads per second at peak
and 240,000 in a burst). The displayed balance is fast and never goes backwards in time. It is
advisory: the authoritative check always happens when money moves. (D-06)

**Why this priority**: It is the highest-volume interaction and drives the user's perception of
correctness, but it does not move money.

**Independent Test**: Generate reads at peak rates while balances change. Verify read latency, that
a client never sees an older balance version after a newer one, and that a stale display never
allows overspending.

**Acceptance Scenarios**:

1. **Given** a balance change, **When** the bettor reads the balance, **Then** they see the new
   value within a short propagation delay, and the balance carries a version that only increases.
2. **Given** a displayed balance that is momentarily stale, **When** the bettor bets more than
   they actually have, **Then** the bet becomes REJECTED (insufficient funds).

---

### User Story 6 - Withdraw funds (Priority: P2)

A bettor requests a withdrawal. The amount stops being spendable at once and is paid out through
the payment provider. If the payout fails, the amount returns to the bettor. Restricted bettors and
amounts still inside the correction window cannot be withdrawn. (D-21)

**Why this priority**: Required by the brief and regulated, with a lower volume than bets.

**Independent Test**: Request withdrawals with sufficient, insufficient, window-held and restricted
funds. Simulate provider success, failure and lost confirmations. Verify balances in every case.

**Acceptance Scenarios**:

1. **Given** 100 withdrawable, **When** the bettor withdraws 80, **Then** 80 stops being spendable
   immediately, and when the provider confirms, the withdrawal completes.
2. **Given** a withdrawal in progress, **When** the provider reports a failure, **Then** the 80
   returns to the bettor's available balance.
3. **Given** a repeated withdrawal request with the same request identifier, **When** it arrives,
   **Then** only one withdrawal exists.
4. **Given** a bettor whose KYC is not approved, **When** they request a withdrawal, **Then** it is
   refused with a KYC reason and their balance is unchanged.

---

### User Story 7 - Downstream teams receive reliable events (Priority: P2)

Notifications, bonuses, risk, analytics and regulatory reporting react to what happens here. They
receive every relevant fact with documented delivery and ordering guarantees. They can deduplicate.
Event formats evolve without breaking them. (constitution VI)

**Why this priority**: Five teams depend on it, and regulatory reporting depends on completeness.

**Independent Test**: Run all money flows, including failures and retries. Verify that every state
change produced exactly one logical event (possibly delivered more than once), with stable
identifiers and per-bettor ordering, and that no event exists for a change that did not happen.

**Acceptance Scenarios**:

1. **Given** a bet that becomes ACCEPTED, **When** the change is committed, **Then** an
   accepted-bet event is eventually delivered, and if the change is rolled back, no event is ever
   delivered.
2. **Given** an event delivered twice, **When** a consumer receives both, **Then** both carry the
   same event identifier.
3. **Given** a bettor with several money movements, **When** a consumer reads them, **Then** the
   events for that bettor arrive in the order they happened.
4. **Given** a new optional field added to an event, **When** an existing consumer receives it,
   **Then** the consumer keeps working unchanged.

---

### User Story 8 - Explain any balance to a regulator, and prove it (Priority: P3)

An auditor picks any bettor and any moment within the last 5 years. The platform shows every
balance change: what changed, why (the operation and its external reference), and in what order.
It can recompute the balance from that history alone and show that it matches. (constitution I)

**Why this priority**: It is a hard regulatory requirement, but it is exercised on demand rather
than on the hot path. Its guarantees come from how stories 1 to 6 record money.

**Independent Test**: After running all flows, pick random bettors and recompute every balance from
the movement history. Compare with the stored balances. Attempt to modify or delete a historical
record and verify it is refused.

**Acceptance Scenarios**:

1. **Given** any bettor, **When** an auditor requests their history, **Then** each movement shows
   amount, currency, cause, external reference and order, and every movement balances.
2. **Given** the full history, **When** balances are recomputed, **Then** they equal the stored
   balances for 100% of accounts.
3. **Given** a historical record, **When** anyone attempts to modify or delete it, **Then** the
   attempt is refused and logged.

---

### User Story 9 - Operators can suspend a market and stuck items are recovered safely (Priority: P3)

Operations can switch off a market (kill switch) during an incident. The platform also suspends a
market automatically when its price feed goes stale. A reconciler recovers stuck items
automatically only when doing so moves no money. Anything else raises an alert. (D-10, D-20, D-23)

**Why this priority**: It limits the blast radius of incidents. It is valuable, but secondary to
the core money flows.

**Independent Test**: Stop the price feed for one market, switch off another, and inject each
stuck-item scenario. Verify the suspension and that only no-money actions are automatic.

**Acceptance Scenarios**:

1. **Given** a market whose price feed has not updated within the staleness threshold, **When** a
   new bet arrives, **Then** the market is already suspended and the bet is refused.
2. **Given** a VOIDED past-post bet whose stake was not released, **When** the reconciler runs,
   **Then** it raises an alert and does not move money.
3. **Given** an ACCEPTED bet left unsettled on a resolved market, **When** the reconciler detects it,
   **Then** it raises an alert and does not move money.
4. **Given** a result missing after the event ended, **When** the reconciler finds it at the
   provider, **Then** it feeds the result into the normal settlement path, as a late delivery would.

---

### Edge Cases

- One bettor fires many bets within the same second: those within the rate limit are all decided,
  none overspends and their order is preserved. Those beyond the limit are refused at intake.
- A burst of 12,000 bets per second lasts 60 seconds while a 500,000-bet market settles (a goal
  both triggers bets and resolves "next goal" markets).
- The results provider sends version 2 after version 3, sends the same version twice, or never
  sends a result.
- A correction arrives after the winner withdrew or re-bet the winnings (debt path).
- A deposit confirmation arrives for an unknown bettor, or with a currency that does not match the
  account.
- A withdrawal confirmation from the provider is lost: the withdrawal stays in progress and the
  money stays out of the spendable balance until reconciliation confirms the outcome.
- A bet is accepted exactly at the suspension boundary (in-flight window).
- A long-running bet (e.g., a season-long market) holds funds for weeks: this is not stuck.
- The price feed for a market goes silent mid-match.
- Two currencies coexist for one bettor (second country within 12 months): balances never mix
  currencies.
- Payout rounding: winnings are computed with one documented rounding rule, the same for all bets.
- A stake funded partly with bonus wins, then a correction flips it: both portions are reversed
  in proportion, and only the real-money shortfall becomes debt.
- A bonus expires while part of it is reserved in open bets: only the unreserved part expires.

## Requirements *(mandatory)*

### Functional Requirements

**Money integrity**

- **FR-001**: The system MUST record every balance change as an immutable, balanced movement in a
  history that cannot be updated or deleted. Corrections MUST be recorded as new offsetting
  movements that reference the originals.
- **FR-002**: The system MUST derive every balance from that history. Any stored or displayed
  balance MUST be rebuildable from the history alone.
- **FR-003**: Every money-moving operation MUST carry an idempotency identifier derived from its
  origin (the client request, the payment confirmation, or the result identifier and version).
  Repeats MUST return the original outcome without moving money.
- **FR-004**: The system MUST never let a bettor's spendable balance fall below zero.
- **FR-005**: Every amount MUST carry its currency. Amounts in different currencies MUST never be
  combined. Payout rounding MUST follow one documented rule.

**Bet placement**

- **FR-006**: The system MUST decide each placement in the same request, returning a stable bet
  reference and its outcome. (D-40)
- **FR-007**: The outcome MUST be ACCEPTED or REJECTED with a reason. ACCEPTED MUST mean the stake
  is reserved and recorded in the history, atomically with the bet itself.
- **FR-008**: The system MUST accept a bet only if the current odds differ from the odds the
  bettor saw by at most a configurable margin (initially 5%, in either direction), and MUST record
  the bet at the current odds at decision time. Beyond the margin it MUST reject the bet as
  REJECTED (odds changed).
- **FR-009**: The system MUST refuse new bets on suspended, closed or not-yet-visible markets. A
  market MUST be visible only within its visibility window. (D-10)
- **FR-010**: Bets ACCEPTED less than the in-flight window before their market's suspension MUST be
  VOIDED (past-post) with the full stake released, measured by platform clocks only. (D-40)
  The in-flight window equals the odds feed's p99 delivery latency (initially about 1 second, to
  be confirmed with the provider's data).
- **FR-035**: The system MUST refuse placements beyond a configurable per-bettor rate (initially 10
  per second) and stakes above a configurable maximum per market. Both are refused at intake,
  before any money moves, with a distinct reason.
- **FR-011**: The decision on a bet MUST come in the placement response. Every later change to a
  bet (voided, settled, resettled) and to the balance MUST be pushed to the bettor, so the bettor
  never has to refresh to learn an outcome. (D-40)

**Deposits and withdrawals**

- **FR-012**: The system MUST credit each confirmed deposit exactly once, regardless of duplicate,
  concurrent or out-of-order confirmations. It MUST persist each confirmation before processing it.
- **FR-013**: A withdrawal request MUST immediately remove the amount from the spendable balance.
  It MUST complete on provider confirmation and return the amount on provider failure.
- **FR-036**: The system MUST refuse a withdrawal request when the bettor's KYC status is not
  approved at request time, with a distinct reason and without moving money.
- **FR-014**: Winnings MUST NOT be withdrawable until the correction window after their settlement
  has elapsed. The correction window is 1 hour, to be revised with the results provider's
  correction statistics.
- **FR-015**: The system MUST periodically reconcile deposits, withdrawals and results against the
  providers' query interfaces to recover lost notifications.

**Settlement and corrections**

- **FR-016**: The system MUST identify each result by market, provider result identifier and
  version. It MUST ignore repeated and older versions and treat a newer version with a different
  outcome as a correction.
- **FR-017**: The system MUST settle every accepted bet of a resolved market: credit winners, close
  losers, refund voids. Each bet MUST be settled at most once per result version.
- **FR-018**: Settlement MUST resume after an interruption without re-settling bets already
  settled.
- **FR-019**: Settlement of a market MUST start only after its past-post void check has run and no
  placement that read the market as open can still commit.
- **FR-020**: A correction MUST reverse the prior outcome and apply the new one. A shortfall MUST be
  recorded as bettor debt, never as a negative spendable balance.
- **FR-021**: A bettor with debt MUST be restricted from betting and withdrawing. Deposits MUST
  settle debt before increasing the spendable balance.

**Balance reads**

- **FR-022**: Each balance MUST carry a version that increases with every change. A client MUST
  never be shown an older version after a newer one.

**Events for downstream teams**

- **FR-023**: Every state change relevant to other teams MUST produce an event if and only if the
  change is committed (no events for rolled-back changes, no lost events for committed ones).
- **FR-024**: Events MUST be delivered at least once and carry a deterministic identifier derived
  from the business fact (entity, operation, result version). Ordering MUST be guaranteed per
  stream and partition key (per bettor for money and bet events), with a gapless sequence per
  stream. Settlement events MUST carry the result version so that consumers never apply an older
  version over a newer one. No total order per market is guaranteed. (D-33)
- **FR-025**: Event formats MUST be versioned. Changes MUST be backward compatible. Breaking changes
  MUST ship as a new version that coexists with the old one for a documented deprecation period.
- **FR-037**: The system MUST be able to regenerate, on demand, every event for a given time range
  (and optionally a type or bettor) from the movement history. Regenerated events MUST carry the
  same identifiers as the originals so consumers can deduplicate. Beyond delivery retries, no
  separate event retention is guaranteed.
- **FR-026**: The event catalog MUST include at least: deposit credited, withdrawal requested /
  completed / failed, bet accepted / rejected, bet settled / resettled, debt created / settled,
  market suspended / reopened.

**Bonus balance**

- **FR-031**: The system MUST keep a per-bettor bonus balance that can be staked but never
  withdrawn, separate from real money.
- **FR-032**: A stake MUST consume real money first and bonus money only for the remainder. The
  split MUST be recorded on the bet.
- **FR-033**: Winnings, voids and refunds MUST return to real and bonus balances in proportion to the
  bet's recorded split. Reversals from corrections MUST use the same split. Any shortfall becomes
  debt only on the real-money part (any bonus shortfall is forfeited, not owed).
- **FR-034**: The system MUST execute bonus grant, conversion to real money and expiry only on
  request from the bonus team, each idempotent and recorded in the history like any other
  movement.

**Audit, reconciliation and operations**

- **FR-027**: The system MUST retain the full movement history and its explanation for at least
  5 years.
- **FR-028**: The system MUST continuously verify invariants: every movement balances, stored
  balances equal the recomputed balances, and the reserved funds per bettor equal the sum of that
  bettor's open stakes. It MUST alert on any breach.
- **FR-029**: The reconciler MUST act automatically only when no money moves. Recovered results
  MUST enter the normal settlement path. Everything else MUST raise an alert with a runbook.
- **FR-030**: The system MUST suspend a market automatically when its price feed exceeds the
  staleness threshold, and MUST let operators suspend or reopen any market.
- **FR-038**: When load exceeds capacity, the system MUST shed new work gracefully before any
  database work: new bets are refused with a retry-after hint and a clear message, history
  reads may be served stale, withdrawals are queued. Placements already in their transaction, deposits and
  the settlement of accepted bets MUST never be shed. (D-38)
- **FR-039**: The system MUST make tampering with the movement history detectable, including by
  database administrators: an independent write-once copy of every movement, a daily comparison
  against it, and a daily digest sealed with a legally recognized timestamp (NOM-151). (D-29)

### Key Entities

- **Bettor account set**: the per-bettor, per-currency accounts: spendable (real), bonus
  (stakeable, not withdrawable), reserved (open stakes, tracked per source), debt and pending
  withdrawal. All of a bettor's money is always updated together as one
  consistent unit. (D-17)
- **House accounts**: the platform's side of every movement (stakes lost, payouts, provider
  clearing).
- **Movement (journal entry)**: one immutable, balanced business event: cause, external reference,
  idempotency identifier, order, and the optional original it reverses.
- **Bet**: a single bet. The bettor, market, selection, stake (with its real/bonus
  split), odds and their version, and the
  timestamps. It has a placement status (ACCEPTED | REJECTED, decided at creation) and a settlement status
  (OPEN → SETTLED → RESETTLED, or OPEN → VOIDED for past-post). (D-08, D-40)
- **Market**: the visibility window, its state (open, suspended, closed, resolved), price freshness,
  and the current result version.
- **Result**: market, provider result identifier, version, outcome per selection.
- **Deposit / Withdrawal**: the operation lifecycle, linked to the provider reference and to the
  movements it produced.
- **Event**: identifier, type, version, ordering key, payload. Published only for committed changes.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: Bettors learn whether their bet was accepted or rejected within 400 ms for 99% of
  placements, including during a burst of 12,000 bets per second lasting 60 seconds.
- **SC-002**: Fewer than 0.1% of accepted bets are later voided as past-post (monitored; the
  in-flight window is tuned against it).
- **SC-003**: Placement is available 99.95% of the time during live events.
- **SC-004**: For a market with 500,000 open bets, 95% are settled within 60 seconds of the result
  and 100% within 5 minutes.
- **SC-005**: Zero money discrepancies: recomputing every balance from the history matches the
  stored balances for 100% of accounts, every day.
- **SC-006**: Zero double credits and zero double payouts under duplicate, retried and out-of-order
  inputs, verified by fault-injection tests.
- **SC-007**: Any balance change from the last 5 years can be explained to an auditor (what, why,
  and in what order) in under 1 minute.
- **SC-008**: Bettors see their balance in under 100 ms for 99% of reads at 240,000 reads per
  second.
- **SC-009**: Every invariant breach or stuck item is detected and alerted within 5 minutes.
- **SC-010**: The design sustains 10x peak load by adding capacity, not by redesigning.

## Assumptions

- The catalog of events, markets and selections is loaded by an existing process outside this
  scope. Each market has a visibility window and a kill switch. (D-10)
- Odds arrive by push from the odds provider into a local price view. The provider is the source
  of truth for prices. (D-11, D-20)
- The payment and results providers expose a query interface for reconciliation. If they do not,
  missed notifications cannot be recovered automatically and the design must change. (D-12)
- Results carry a provider identifier and a monotonic version per market. (D-04)
- "Settled" in the brief's 60-second objective means credited to the bettor's spendable balance,
  not withdrawable. Withdrawability is gated by the correction window. (D-21)
- The placement latency objective in the brief covers the decision itself: placement is one
  synchronous step. (D-40, supersedes the acknowledgement reading of D-26)
- In-flight window ≈ the odds feed's p99 latency (~1 s) and correction window = 1 hour are
  initial values. Both need the providers' latency and correction statistics, which we do not
  have (questions for Draftea).
- Debt policy: shortfalls from corrections become bettor debt. The house does not absorb them. (D-21)
- The bettor accepts that a bet may be recorded at odds up to the configured margin (initially 5%)
  different from the displayed odds. The UI must make that clear (frontend is out of scope).
- Bonus rules (eligibility, rollover, conversion, expiry) belong to the bonus team. The wallet
  exposes only idempotent grant, convert and expire operations. Bonus money is never withdrawable.
- Settlement outcomes are WON, LOST or VOID only. Dead heat and Asian-handicap partial
  outcomes are out of scope.
- Responsible-gambling controls (self-exclusion, deposit and loss limits) are enforced upstream
  of this system and are out of scope.
- Only single bets (one selection on one market). Multiples/parlays are out of scope: they
  span markets resolving at different times and would change settlement and corrections.
- One currency (MXN) at launch. A second country and currency arrive within 12 months. No
  cross-currency conversion is in scope.
- Authentication, KYC, the payment provider integration itself, odds calculation, the frontend and
  the consumers' internals are out of scope (brief). User identity and KYC status are available
  from existing services.
- Operations work under the team model of D-25: one 24/7 rotation of 6 engineers over the whole
  system.
- Infrastructure runs inside Mexico (AWS Mexico Central), assuming Mexican regulation requires
  in-country servers; to confirm with Draftea's legal team. (D-30)
- Business rules outside the team's experience take the most conservative option. (D-36)
