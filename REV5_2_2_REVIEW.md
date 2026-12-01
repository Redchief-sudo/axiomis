# Axiomis Rev.5.2.2 — conservative exposure foundation (read-only)

## Status and honest scope

This archive is a **partial implementation of the Rev.5.2.2 milestone**. It is a reviewable increment, **not** Rev.5.2.2 completion or permission to build a POST-capable dispatcher. The original Rev.5.2.1.4 subsystem is preserved. There are no broker writes.

Two additions are implemented:

1. `order_control/exposure.py` supplies `assess_exposure(journal, broker)`. It requires the existing read-only continuity check, retrieves the actual broker account and positions, and reports exact `Decimal` broker inventory and potential **journal-scoped share obligations**. `DISPATCH_PENDING`, `OUTCOME_UNKNOWN`, and `REPLACED_REVIEW_REQUIRED` reserve the full original order quantity conservatively, even if a direct lookup returns not-found. Known partially filled orders record just the outstanding share commitment; broker-held positions are reported separately. Reports never authorize trading.
2. `IntentJournal.record_operator_review(...)` durably records a journal-scoped operator and source-reference annotation in the existing hash-linked history. It does **not** transition an intent to resolved, release exposure, adopt replacement-chain orders, or permit another dispatch. The audit replay validates the annotations on reopen and detects tampering.

## Why dollar reservations are not claimed

Current `OrderRequest`/journal intents support **market/day** orders only. There is no enforceable maximum execution price. A quote-derived dollar reservation would misrepresent the possible broker debit: a market BUY has no fixed maximum purchase cost. Consequently the report explicitly sets `market_buy_cash_requirement_unbounded=True` when it reports pending journal BUY shares. No spendable buying power or new risk capacity is certified. `account_wide_open_order_coverage_unverified=True` also flags that current account-wide working-order discovery is **not** qualified for dispatch authorization.

The report is a conservative *diagnostic* for this journal, not a replacement for an account-wide order/fee/settlement ledger. Broker account and position reads are non-atomic. A changing broker account may require a later fresh assessment. Broker-held quantity and journal order commitment must not be combined as though both represent separately verified fills.

## Outstanding Rev.5.2.2 blockers

- Actual enforceable cash reservations with order-price bounds and fees, broker buying-power and exposure policy, independently evidenced quote eligibility, and transactional reservation records.
- Verified broker-wide working orders (including outside the journal), appropriate account-level reservations and concurrency controls.
- Complete predecessor/successor replacement-chain reconciliation, including cumulative fills, successor ownership and avoidance of double counting.
- Evidence-backed resolution transitions for `OUTCOME_UNKNOWN` and `REPLACED_REVIEW_REQUIRED`. Operator annotations implemented here are **not** those transitions: missing history remains unknown, and an operator acknowledgment cannot release exposure.
- External journal rollback anchoring, broker data-unit qualification, order visibility/retention qualification, and authenticated paper testing.

## Verification

Run `python3 -m unittest discover -s tests -v` and `python3 tests/test_rev522_exposure.py -v` from `axiomis/`. This package has 262 passing tests (250 inherited plus 12 new) in this environment. The new tests cover real broker-vs-journal quantity separation in the simulator, unobserved unknown outcomes, partial fills, replacement lockout, Decimal precision, operator-audit durability/tampering, database rollback, and outages. Simulated broker values are **test fixtures**, not evidence from Alpaca.

All original files from Rev.5.2.1.4 are byte-identical except `order_control/journal.py`, to which a journal-only annotation method and corresponding replay validation were added. `order_control/exposure.py`, this review doc, tests and the manifest are new. SQLite execution-journal schema remains **7**, because no columns or persisted state are added; the additional audit action has a defined decoder. Older journal schemas continue to be refused.

## Security and operational boundary

The Alpaca adapter remains GET-only and raises on submission/cancellation. No capital is committed, no broker order is placed, and no replacement order is adopted. This report is not an approval for Rev.5.2.3.
