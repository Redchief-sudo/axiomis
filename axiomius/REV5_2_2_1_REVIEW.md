# Axiomis Rev.5.2.2.1 — Exposure reporting and journal review integrity

## Scope and status

Read-only correction based on the Rev.5.2.2 **foundation** package. This is **not** completion of Rev.5.2.2, authorization to dispatch, certification of Alpaca data, or a working capital-reservation engine. No brokerage write operations were added.

## Changes in executable code

- `order_control/exposure.py`: an unresolved `PENDING_REPLACE` or `REPLACED_REVIEW_REQUIRED` makes **that entire symbol's maximum share commitment unknown**. The report places that symbol in `unbounded_replacement_symbols` and omits a finite total for that symbol from both journal share-commitment lists. This prevents reporting the predecessor's 5-share quantity as a ceiling when a successor could request 50 or more. The original fills remain reflected in broker positions, without attributing successor fills the current model cannot prove. This remains an unsafe-to-dispatch condition. `market_buy_cash_requirement_unbounded` only signals potentially unbounded BUY cash requirements, not an exclusively SELL replacement.
- Broker cash now accepts any *finite signed* Decimal. The separate `broker_cash_negative` flag reports use of negative cash; buying power and long-only position quantities remain finite and nonnegative. A positive buying-power field is **not** spendable capacity or order authorization.
- A `PREPARED` intent remains conservatively included in journal share obligations; `prepared_client_ids` explicitly identifies these local-only commitments.
- `order_control/journal.py`: a shared `_validate_review` function enforces identical intent-state, finding, operator and reference validation when recording reviews and reconstructing the hash-linked audit history. A correctly rehashed `OPERATOR_REVIEW` inserted after a filled intent is refused on reopen.

## Interface notes

`ExposureReport` retains its existing fields and appends three new fields: `unbounded_replacement_symbols`, `broker_cash_negative`, and `prepared_client_ids`. The finite share tuples are **not complete exposure totals** when any symbol is listed as unbounded. `dispatch_authorized` remains `False` for every report. No synthetic prices or assumed replacement sizes were used.

## Verification and reviewer focus

Run `python3 -m unittest discover -s tests -q` and `python3 tests/test_rev5221_integrity.py -q`. The eight new tests cover replaced and pending-replace states, partial fills, finite signed cash, invalid buying power, prepared obligations, tamper-with-rehash detection and valid review replay. Existing Rev.5.2.2 replacement test updated to require unknown, not 5, as the maximum. Inspect the entire flow of financial reporting to ensure no caller assumes that an omitted finite symbol means zero risk.

Outstanding as before: replacement-chain reconciliation, bounded-price capital reservations, account-wide pending orders and external rollback anchoring, real broker qualification, and permission-controlled paper submission. The existing journal SQLite schema remains version 7; the additional validation rejects structurally inconsistent historical evidence rather than migrating or changing stored columns.

Python 3.13 emits pre-existing SQLite ResourceWarnings in some older tests. Passing tests do not constitute production qualification.
