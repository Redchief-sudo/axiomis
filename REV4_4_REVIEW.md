# Axiomis Rev.4.4 — Quote-size unit integrity, independent review

## Scope

Build base: approved-for-review Rev.4.3 archive. Focus: prevent quantity-based
execution eligibility from interpreting Alpaca stock quote `bs`/`as` as shares
or round lots without explicit feed+symbol evidence. Preserve read-only broker
adapter, replay accounting, and order reconciliation. No live account access
was performed while making this revision.

## Engineering contract

- Raw `Quote.bid_size` and `.ask_size` remain precise Decimal **raw API
  values**, with **unknown units** until otherwise substantiated.
- `validate_execution_quote` requires a `feed`, an explicit `QuoteSizeEvidence`,
  and thresholds expressed in **shares**; no evidence is the default and
  yields `QUOTE_SIZE_UNIT_UNVERIFIED` on an otherwise valid quote.
- `SHARES`: multiplier 1; `ROUND_LOTS`: a strictly positive, explicitly
  attested symbol-specific Decimal `shares_per_unit`, with no default of 100.
- Evidence must match the quote's symbol and selected feed, identify the
  source and operator, and have a non-future RFC3339 attestation timestamp.
- The CLI's old ambiguous size flags are rejected. The new flags say
  `--required-bid-shares` and `--required-ask-shares`.
- Quality checks for zero-sided quotes, stale timestamps, spread and
  insufficient size are retained. Failure never fabricates a bid, ask, size,
  or execution price.
- `OPERATOR_ATTESTED` is a statement about supplied evidence, **not** a
  cryptographic verification, vendor endorsement, or a live proof of units.
  The tests use explicitly synthetic evidence with no bearing on IEX, SIP,
  or delayed SIP actual semantics.

## Checks

```bash
python3 -m unittest discover -s tests -v
python3 tests/test_rev44_quote_units.py -v
python3 -m broker.market_inspect --help
```

Adversarial checks: wrong feed, wrong symbol, missing evidence, unknown unit,
missing or zero lot factor, NaN factor, future attestation, malformed JSON,
legacy ambiguous CLI flags, zero ask size, stale quote and excess spread.
Check unchanged replay core, order reconcilers and GET-only HTTP boundary.

## Qualification still required

1. In market hours, acquire genuine two-sided quotes and raw `bs`/`as` for
   IEX; capture time, ticker and feed. If entitled, do the same independently
   for SIP and delayed SIP. A comparison to a share-displaying reference
   market feed is corroboration, not conclusive proof if its size units are
   also ambiguous.
2. Obtain authoritative feed/API-specific confirmation of raw `bs`/`as`
   units, not merely a website's display units. For round-lot units, confirm
   the applicable lot-size convention for each security and time period.
3. Record provenance, operator, timestamp, and scope before using any
   evidence file; do not invent or extrapolate from one feed to another.
4. Review any future integration against authorization and order-sizing
   controls independently. Displayed depth does not guarantee fills; no
   brokerage writes are enabled in this revision.

**Outstanding qualification blocker:** Raw Alpaca quote-size units have **not
been independently confirmed for any feed**. Do not treat an operator-supplied
JSON record alone as authoritative confirmation. Rev.5 paper execution must
stay disabled until separate broker evidence and execution safeguards pass.
