# Axiomis Rev.5.2.1.1 — Dispatch continuity hardening (READ-ONLY)

## Scope and evidence

Built on Rev.5.2.1 source. The Alpaca adapter still supports GET only and explicitly refuses submissions/cancellations. No account-backed order submission was attempted. SimulatedBroker and scripted HTTP are test evidence, not live brokerage proof. The frozen historical replay implementation is unchanged.

## Changes

1. The journal has a persisted UTC `created_at` and schema 4. Existing schema-3 journals are **refused**, not silently upgraded. Preserve old journal files as evidence; do not restore, discard, or reset a journal that could have dispatched orders. Journal creation timestamp is a *scan scope*, not proof of no older broker activity.
2. Alpaca has a time-windowed `get_order_history_since(start)` GET operation. It uses the documented `after` and `until` filters (never combines them with order-ID cursors). An exactly saturated 500-row window is subdivided recursively. Malformed data, conflicting IDs, exhaustion and unsplittable saturated windows fail closed. A single normally sparse time window is one GET, regardless of lifetime account order count. The method returns broker-visible orders within the scope, **not provably complete/retained history**. The implementation has a 5,000-request budget. In particular, unknown omissions and broker response lag cannot be detected by these scans.
3. Across two snapshots, immutable order ID/client ID/symbol/side/quantity/type/TIF must be unchanged. Fill/status changes of unrelated orders do not block assessment. Owned order fills must be monotone, statuses coherent, and terminal states cannot regress. Replacement successor identity cannot change after first reported.
4. Every previously observed journal order is rechecked with a direct broker lookup by client ID. An absent or inconsistent result refuses. This check is not substituted with another lifetime scan.
5. An owned broker order with a local `PREPARED` or `WITHDRAWN` intent is a contradiction, and a journal-prefixed broker order without any local intent is an orphan. Both refuse the assessment, including after restoring a backup.
6. `withdraw(client_id, broker)` requires fresh read-only broker account and client-ID lookup while holding the journal transaction and exclusive file/database ownership. Broker presence, error, or uncertainty prevents local withdrawal. This does **not** prove an order never existed or prevent external broker actions.
7. `mark_dispatch_pending` now begins its database transaction **before** the continuity assessment and commits the durable transition under that same exclusive ownership. Any failure rolls back. The marker still does **not** grant permission to submit. Until Rev.5.2.2's reservation layer is independently accepted, the transition refuses other unresolved local intents.
8. All non-final, uncertain and replacement-review intents appear in `unresolved_intents`. **No buying-power reservations, replacement-chain reconciliation, order dispatch, or externally durable rollback anchor are implemented**.

## Reviewer focus

- Time-window pagination under extreme order density, especially orders sharing an identical broker submission timestamp and boundary inclusivity; live paper qualification remains required. The API may omit orders due to retention or lag, neither of which is proven absent by a successful scan.
- Test with simultaneous broker fills, changing foreign orders, order-identity mutations, restored `PREPARED`/`WITHDRAWN` databases, direct-lookup failure, page interruptions, and concurrent writers.
- The exclusive local lock serializes local owners of the same journal; it **does not** make broker reads atomic or serialize external UI order activity.
- The absence of an external journal-chain anchor means rollback to an older internally consistent backup is not independently detectable; the dispatch path must use the live continuity barrier and fail closed on observable contradictions.
- Both scanned pages with fewer than 500 orders and broker-retained history can still be incomplete if the service silently omits records. A successful continuity report is not proof of non-submission. Rate limits and 429 are terminal refusals, not automatic permission to continue.

## Commands

```bash
python3 -m unittest discover -s tests -v
python3 tests/test_rev5211_continuity.py -v
```

No Rev.5.2.2 or Rev.5.2.3 functionality is claimed; do not enable broker writes based on this revision.
