# Axiomis Rev.3.1 — Broker Integrity Hardening (read-only)

## Scope and evidence

Rev.3.1 corrects Rev.3 broker behavior identified by independent review. It DOES NOT send, cancel, or modify Alpaca orders. No authenticated Alpaca connection was performed in building this archive. Network test results use scripted transports and test-only credentials, **not broker evidence**.

## Corrections

1. `get_activities(order_id=...)` uses Alpaca `GET /v2/account/activities/FILL?order_id=...`, page size 100, with strict page traversal and duplicate-ID checks. Account-wide retrieval remains bounded and will fail closed at the safety limit; order-specific fill attribution no longer depends on account lifetime history. The order filter is enforced locally on returned FILL identities.
2. Shared conformance scenarios exercise both the simulator and Alpaca adapter: account, clock, quote, client-order lookup, filtered fills, missing lookup (`None`), unknown recovery and invalid filter handling. The adapter maps lookup HTTP 404 to `None`, which **never** means that an earlier submission definitely did not reach the broker.
3. HTTP failures are classified: 401/403 raise `BrokerAuthenticationError`, 404 raises `BrokerNotFound` (converted to `None` by client-order lookup only), other 4xx/5xx raise `BrokerUnavailable` with status code and no response body. Broker errors preserve type through the fixed-endpoint wrapper. No retry on submit is present.
4. Invalid expected-position JSON values (including bool, NaN and invalid strings) return a controlled CLI refusal, exit 2.
5. JSON numerical literals are parsed as `Decimal` rather than binary floats. Simulator errors during the fill stage are separate from definitive order rejections.

## Important boundaries

- The Alpaca adapter has GET endpoints only. Write methods raise `TradingDisabled`. All tests are offline and scripted.
- A broker order can have more than 10,000 FILL records; the per-order reader would then stop at its 100-page cap rather than assert completeness. It cannot silently truncate.
- `get_orders` remains a bounded latest-orders snapshot; its complete history is **not** guaranteed. Account-wide `get_activities()` is bounded and cannot be used to prove lifelong completeness.
- `reconcile_snapshot` gets account and positions at different times; these calls are **not atomic**. Concurrent paper fills may cause discrepancies. Rev.4 should validate a quiet-account inspection or bounded recheck policy. Full cash fees, distributions, settlement, short sales and corporate actions are not covered.
- The adapter and simulator deliberately differ in write permission; read-contract conformance does not qualify order submission. Simulated fills are not actual broker outcomes.
- Quotes are US equity only; Alpaca subscription/entitlement, timestamps and freshness still need real-paper verification in Rev.4. Short positions fail closed in current long-only snapshot comparison.
- BrokerPort remains unconnected to Rev.2 replay engine; `main.py`, `core/store.py`, and `core/config.py` are unchanged from Rev.3.

## Review instructions

```bash
python3 -m unittest discover -s tests -v
python3 tests/test_rev3_broker.py -v
python3 tests/test_rev31_broker.py -v
```

Focus on: 404 semantics, authentication exception propagation, filtered endpoint query, pagination at exactly 100 rows, duplicate and wrong-order activity refusal, malformed expectation handling, and strict no-write constraints. An authenticated, operator-approved, read-only Alpaca paper inspection is a *future* separate qualification step. Do not infer it occurred from the tests.

## API documentation used

Alpaca `GET /v2/account/activities/{activity_type}` parameters `order_id`, `page_size`, `page_token`: https://docs.alpaca.markets/reference/getaccountactivitiesbyactivitytype-1
