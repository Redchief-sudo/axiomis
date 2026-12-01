# Axiomis Rev.5.2.1.4 — Unresolved-order continuity and journal-scoped events

## Scope and safety boundary

This is a **read-only broker** revision. The Alpaca adapter remains GET-only;
order submission and cancellation remain disabled. The deterministic historical
replay subsystem is unchanged. Journal schema is **7**; older execution journals
are intentionally refused rather than silently migrated. Existing journals
must be preserved as evidence and any prospective new journal requires a
broker-state continuity qualification; recreating a journal is not a way to
resolve unknown orders.

## Corrected failure scenario

A locally `DISPATCH_PENDING` or `OUTCOME_UNKNOWN` intent may have no recorded
broker order ID. Its Alpaca order may become visible **after** bounded catch-up
has advanced beyond the original submission interval. Rev.5.2.1.3 relied on
scoped history for that case and could leave the order unseen indefinitely.

Each continuity assessment, including every catch-up, now performs a direct
broker lookup by client ID for **every** intent in those two states. An intent
with an observed broker ID in another nonterminal state is also rechecked.
Directly discovered orders are reported as owned, even when omitted from the
scoped history. A found order must match immutable order terms and must pass the
shared order-status and monotonic filled-quantity validator. A previously
observed order missing from direct lookup fails closed. An unknown outcome
whose lookup returns not found stays unknown: absence is never proof that no
broker submission occurred. No automatic journal-state advancement or resubmit
permission follows from a lookup. The existing 100-lookups-per-assessment budget
is enforced for **all** unresolved lookups; exhausting it refuses the whole
assessment without advancing the checkpoint.

A complete broker-history scan remains a separate requirement for first-time
orphan detection. The checkpoint and broker evidence remain subject to API
retention, lag, timestamp precision, non-atomic reads and host/broker clock
qualification. These cannot establish a historical negative.

## Journal-scoped checkpoint events

`CONTINUITY_CHECKPOINT` events now have a NULL `client_id` in the same global,
SHA-256-linked `events` table. SQLite foreign-key semantics allow NULL for these
journal-scoped records. Unlike previous revisions, checkpoint events do not
change a trade intent's `revision` or appear in `events(client_id)`.
`journal_events()` exposes global events. Startup replay validates the same
revision chain, checkpoint monotonicity and journal-meta agreement for both
order-scoped and journal-scoped events. Checkpoint updates and event creation
remain one SQLite transaction and roll back together. Catch-up works with zero
prepared intents. This is hash-linked internal audit evidence, not an externally
anchored tamper-proof log.

## Catch-up outcomes

`catch_up_continuity()` returns a `ContinuityReport` with `status='ADVANCED'`
when it commits a verified interval and `status='CAUGHT_UP'` when the proposed
checkpoint makes less than one second of forward progress. `CAUGHT_UP` creates
no event and updates no checkpoint. Broker integrity errors continue to raise
`IntentIntegrityError`, which is distinct from ordinary completion; errors
never advance the checkpoint. This is a safety-lag operational status, not
proof that Alpaca has surfaced every submitted order.

## Files changed relative to Rev.5.2.1.3

- `order_control/recovery.py`: direct unresolved lookup and report status.
- `order_control/journal.py`: schema 7, journal-scoped events and catch-up result.
- `tests/test_rev5213_clock_catchup.py`: checkpoint events now journal-scoped.
- `tests/test_rev5211_continuity.py`, `tests/test_rev521_recovery.py`: revised
  refusal-message assertions, retaining the same failure behavior.
- `tests/test_rev5212_discovery.py`: request-budget regression now accounts
  for one new direct lookup of the unresolved pending intent.
- `tests/test_rev5214_unresolved.py`: nine new adversarial regression tests.
- This review document, README and new checksum manifest.

No previously existing `broker/`, `main.py`, `core/store.py`, or market-data
production code was modified. There is no Alpaca live-account test in this
revision: all broker order and fill evidence in tests is clearly simulated.

## Independent review checklist

1. Verify that an unknown order newly visible **behind** the saved checkpoint is
   discovered by direct lookup and remains unresolved rather than auto-adopted.
2. Verify that both `DISPATCH_PENDING` and `OUTCOME_UNKNOWN` without broker IDs
   are checked; a not-found result cannot authorize a resubmission.
3. Verify returned order identity, terms, status, fills and conflicts are
   checked; outage/101 unresolved lookups refuse with checkpoint unchanged.
4. Verify checkpoint events do not alter any order's revision, survive reopen,
   cannot be silently forged, and roll back on an injected failure.
5. Verify a journal with no intents can catch up and repeat calls eventually
   return `CAUGHT_UP` without a new journal event.
6. Verify schema-6 journals are refused untouched, and the frozen replay source
   and broker read-only boundary remain intact.
7. Re-run the entire suite through discovery and each test file individually;
   verify `REV5_2_1_4_SHA256.txt` and the ZIP CRC.

## Outstanding blockers before paper order submission

Rev.5.2.2 must implement independently reviewed financial exposure reservations,
replacement-chain reconciliation, and evidence-backed operator disposition of
uncertain outcomes. Rev.5.2.3 must implement a separately qualified, permissioned
Alpaca paper-order gateway. The feed-specific quote-size evidence, history
retention, late visibility, timestamp semantics, rate-limit behavior and
rollback protection across journal backup/restore boundaries remain unresolved
broker qualification issues. No feature in this package enables broker writes.
