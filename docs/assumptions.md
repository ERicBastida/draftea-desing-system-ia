<!-- HARD LIMIT: 1 page. -->
# Assumptions

Gaps and conflicts found in the brief, the assumption taken for each, and what we would have asked.

**Default rule for business questions.** Where the brief leaves a betting-product rule open, we take
the most conservative option (reject rather than guess, fewer features rather than wrong ones) and
make it configurable where cheap. Unfamiliar rules cost users even when the system is correct, so a
rule is relaxed only after Draftea confirms it or after benchmarking how other platforms handle it
(and how their users react).

| # | Gap / conflict in the brief | Assumption taken | Question for Draftea |
|---|---|---|---|
| B1 | Bet types | Singles only, no parlays | Which bet types are needed at launch? |
| B2 | Result outcomes | WON / LOST / VOID only, no dead heat or partial results | Which settlement outcomes do the providers send? |
| B3 | Odds moved between display and acceptance | Accept within ±5% (configurable) at current odds, otherwise reject | What drift tolerance does the product want? Re-quote instead? |
| B4 | Bonus money | Real balance used first, proportional split on settlement; no wagering rules | What are the bonus rules? |
| B5 | Corrected result after payout | Clawback to a debt account; winnings withdraw-held for 1 h | How often are results corrected, and how late? |
| B6 | Withdrawals | Only with approved KYC | Is KYC status available to us as a signal? |
| B7 | Abuse limits | 10 intents/s per user and a max stake per market (configurable) | What limits does risk management require? |
| B8 | Responsible gambling | Out of scope (no self-exclusion or deposit limits) | Does Mexican regulation require them in this system? |
| B9 | Currency | MXN only; currencies table ready for more | Any multi-currency plans? |
| T1 | Write capacity (no benchmark yet) | Two shards on r8g.8xlarge writers sustain **85k row writes/s each (170k total)**. Lean write path (9 rows/bet): normal peak 36k rows/s (21%), goal burst 108k (64%), burst + 500k settlement 170k (100%) → settlement yields and load shedding covers the rest. Replaced by our own benchmark | — (validated by us, not Draftea) |
