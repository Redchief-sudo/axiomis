# Axiomis Rev.4.6 — Round-Lot Period Boundary Fix

## Scope

Base: Rev.4.5 review archive. Only production source modification is
`broker/market_data.py`. One Rev.4.5 test fixture was corrected because the
old test treated Sunday November 1, 2026 as the boundary. Seven regression
tests added in `tests/test_rev46_round_lot_calendar.py`. README updated.

## Contract

`ROUND_LOTS` evidence cannot cross the first weekday of May/November at
00:00 UTC, the conservative policy cutoff corresponding to the first-business-
day lot-size reassignment. If May 1 or November 1 falls on a weekend, evidence
attested during that weekend still expires by Monday's boundary and does not
automatically qualify a new cycle. Evidence attested on or after the cutoff
can begin a new validity period, subject to the same 30-day ceiling.

The cutoff is intentionally earlier than market opening. This calculation
uses calendar weekdays rather than a live exchange holiday/calendar service;
there are no scheduled regular US market holidays on the first weekday of
May or November. It does **not** establish a particular stock's actual new
lot size, nor does it prove an Alpaca feed's unit convention. Operator evidence
is not independent broker certification.

Boundary comparison retains all nine RFC3339 fractional digits: expiry at the
cutoff is permitted but expired for use at that instant; expiry one nanosecond
after is rejected. No change to SHARES evidence. Malformed evidence continues
to be rejected before broker instantiation.

## Verification

```bash
python3 -m unittest discover -s tests -v
python3 tests/test_rev46_round_lot_calendar.py -v
python3 tests/test_rev45_evidence_lifecycle.py -v
```

Review May 2027 (Saturday 1st / Monday 3rd), November 2026 (Sunday 1st /
Monday 2nd), a weekday May 1, exact nano boundaries, and preflight no-network.
Confirm `GET` only and frozen replay and reconcilers unchanged by diff.

## Remaining blockers

No actual feed-specific `bs`/`as` unit has been established in this revision.
Authenticated market-hours qualification and authoritative feed-unit evidence
remain required before any order-flow milestone. Paper/live brokerage writes
are still disabled.
