# Axiomis Rev.5.2.1 — Read-only dispatch recovery and orphan protection

## Scope

This increment is a **read-only recovery foundation**. It DOES NOT implement Alpaca POST, cancellation, actual dispatch, a release/submit authorization, replacement-chain settlement, capital reservations, fees, or trading risk qualification. No real broker order has been placed by this build. All new tests use scripted transport responses or `SimulatedBroker` test evidence. Existing orders on the paper account are not inspected during the build.

This is a new **execution-journal schema 3**, incompatible with the prior schema 2. Prior journals must be preserved as evidence rather than silently migrated. The independently frozen historical-replay schema and fingerprint are untouched.

## New broker discovery contract

`BrokerPort.get_order_history_complete()` returns complete **broker-visible** account order history or raises. Alpaca retrieves `/v2/orders` with GET, `status=all`, `limit=500`, `direction=desc`, `nested=false`, and paginates with `before_order_id`. It continues after *short* pages and terminates only on an empty page. Duplicate order IDs/client IDs, missing/malformed identities, transport failures, repeated cursors, and a 10,000-page limit cause refusal; partial results never escape. The simulator returns its complete scripted orders.

Alpaca's current [Get All Orders](https://docs.alpaca.markets/us/v1.4.2/reference/getallorders-1) API describes `before_order_id` and `after_order_id` as exclusive cursor filters; `before_order_id` must not be combined with timestamp filters. The implementation uses ID cursors only.

**Important:** API completion confirms the entire *provider-visible* sequence under the API's retention and account scope; it cannot independently prove that the broker has preserved all orders since an earlier backup, or that simultaneous order changes were captured atomically. Account history completeness and streaming gaps require broker-backed qualification. A zero-result scan must NEVER authorize a new order by itself.

## Read-only continuity scan

`assess_broker_continuity(journal, broker)` verifies venue, authenticated account identity/status, fetches complete broker-visible order history twice, and compares order identities, statuses, quantities, and replacement references. It refuses orders carrying this journal's `ax<journal_id>-` prefix that lack a local intent (including a restored-backup orphan). It refuses mismatched terms, withdrawn intents with broker orders, regressed filled quantities, and prior observed orders missing from history. Other journals' client IDs are not adopted.

A `ContinuityReport` always has `dispatch_authorized=False` and lists unresolved local intents. Unknown, pending, replacement, and prepared states must not be treated as free exposure; even fully reconciled filled orders do not establish spending capacity. The repeated list is not an atomic snapshot or proof of broker history retention.

## Durable pre-dispatch marker

`IntentJournal.mark_dispatch_pending(client_id, broker)` runs the continuity scan **before** atomically recording `DISPATCH_PENDING`. It refuses local intents that already have a broker order, foreign/orphan orders, mismatched broker identity, and incomplete broker history. The marker survives restart and can transition to `OUTCOME_UNKNOWN` with an audit reference, but cannot be withdrawn or marked pending twice. It does not perform or authorize external submission. Future Rev.5.2 code must add independently reviewed exposure reservations and permission gates, then revalidate broker state at dispatch time.

## Verification and limits

Run `python3 -m unittest discover -s tests -v` and each test file directly. Regression probes include a restored valid backup that loses a submitted intent, 1,050 paginated orders, short-page pagination, duplicate/repeated cursors, changed histories between reads, missing previously observed orders, durable markers, and complete non-GET prohibition in the Alpaca adapter.

**Blockers for Rev.5.2.2 / 5.2.3:** qualified broker account-history retention and concurrency/ordering semantics; handling of successor/replacement chains; account/position/buying-power reconciliation and conservative reservations including unknown intent exposure; market-data unit qualification; dispatch permission boundaries; end-to-end audited paper-order submission and ambiguous response recovery. Do not enable POST before those gates pass.
