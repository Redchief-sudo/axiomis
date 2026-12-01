# Axiomis Rev.5.2.2.2 — Mixed-side exposure diagnostic correction

## Scope

This is a narrow correction to the **read-only Rev.5.2.2 diagnostic foundation**, not completion of the capital-reservation milestone. It does not implement replacement-chain reconciliation, release unknown orders, enable trade authorization, or add broker-write operations.

## Defect and correction

An unresolved SELL replacement suppressed finite buy/share totals for its symbol, and the cash-requirement flag was computed after that suppression. Thus a PREPARED BUY for the same symbol could be invisible to `market_buy_cash_requirement_unbounded`. This falsely reported `False` for a real potential BUY obligation.

`order_control/exposure.py` now derives `buy_obligation_symbols` from **all journal obligations before** filtering replacement-affected symbols from finite numeric share lists. It also counts a BUY-side replacement even when the recorded predecessor outstanding quantity is zero, because the successor's executable quantity is unknown. The resulting flag is independent of later filtering.

New `ExposureReport.unbounded_symbols_with_buys` identifies the intersection of replacement-affected symbols and symbols with positive journal BUY commitments or unresolved BUY replacements. It **does not** assert a finite maximum share quantity, price, dollar cash requirement, or permission to dispatch. `unbounded_replacement_symbols` still includes SELL-only replacements, but SELL-only replacement does not by itself turn on the BUY-cash flag. `dispatch_authorized` stays False.

Existing `PREPARED` intents remain included in journal commitments and are identified via `prepared_client_ids`. Journal-owned commitments are not account-wide broker reservations, and latest quotes cannot establish enforceable ceilings for market orders.

## Tests

Run `python -m unittest discover -s tests -q` and `python -m unittest tests.test_rev5222_diagnostic -v` from this directory. Six new tests check: SELL-only replacement; same-symbol SELL replacement plus PREPARED BUY; different-symbol BUY; replaced SELL status; BUY replacement; and potentially executable BUY successor despite fully filled predecessor. The same-symbol test additionally closes and reopens the journal and asserts exact report equality. The full suite in the packaging environment passed 276 tests.

## Review focus and unqualified gates

Independently review that BUY risk is never dropped when a symbol's finite totals are hidden; verify correctness for both replacement statuses and both order sides. No external broker API has certified price limit semantics, replacement chains, history retention, delayed visibility, rate limits or order-filter precision. The complete Rev.5.2.2 financial authorization, account-wide order coverage, evidence-backed resolution, and externally anchored rollback prevention remain unfinished. Rev.5.2.3 paper writes remain prohibited.
