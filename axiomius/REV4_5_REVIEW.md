# Axiomis Rev.4.5 — Evidence Lifecycle Hardening

## Change scope

Base: Rev.4.4. Production edits restricted to `broker/market_data.py` and
`broker/market_inspect.py`. Existing offline replay, broker adapter, and order
reconciliation remain unchanged. Rev.4.4 test evidence fixtures are upgraded
to an expiring format; `tests/test_rev45_evidence_lifecycle.py` adds 13 tests.

## Implemented contracts

1. `QuoteSizeEvidence.valid_until` is mandatory, RFC3339, strictly after
   `verified_at`, and at most 30 days later.
2. Evidence is accepted for execution eligibility only while
   `verified_at <= as_of < valid_until`; the exact expiry instant fails closed.
3. For ROUND_LOTS, `valid_until` cannot extend beyond the next May 1 or
   November 1 at 00:00 UTC. This is a deliberately conservative review
   cutoff, **not** a claim of the precise regulatory first-business-day date.
4. The CLI parses evidence before creating the Alpaca client, bars or quote
   requests. Invalid/mismatched/expired evidence is a controlled refusal.
5. Quote size malformed/zero/missing checks run before unit-evidence checks:
   malformed sizes -> `MALFORMED_QUOTE`; missing/zero sizes ->
   `INCOMPLETE_QUOTE`; valid sized quotes with unverified/expired evidence ->
   `QUOTE_SIZE_UNIT_UNVERIFIED`.
6. Successful operator-attested JSON output now includes `valid_until`. It
   **does not imply** Alpaca-certified feed-specific units.

## Verification commands

```
python3 -m unittest discover -s tests -v
python3 tests/test_rev45_evidence_lifecycle.py -v
python3 tests/test_rev44_quote_units.py -v
python3 -m broker.market_inspect --help
```

Independent reviewer should inspect: leap/calendar boundary handling;
expiry `as_of` semantics; pre-network failure paths; inconsistent evidence
fields; quote refusal precedence; immutable baseline diff; GET-only adapter.

## Explicit limitations

- No feed (`iex`, `sip`, `delayed_sip`) has been independently verified by this
  change. Synthetic test records are NOT evidence of actual Alpaca semantics.
- A 30-day age or semiannual cutoff alone does not validate provenance or
  issuer claims. Operator evidence is not cryptographically authenticated.
- This is a read-only implementation; paper/live order submission is disabled.
- Current quote sizes are not proof of executable depth or fill guarantees.
- Existing Python 3.13 replay tests may emit SQLite ResourceWarnings.
