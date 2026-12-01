# Axiomis Rev.3.2 — Snapshot History Independence

## Scope

Focused remediation of the independently reproduced Rev.3.1 failure: `reconcile_snapshot()` requested the full account FILL history and hit the 100-page limit on accounts with more than 10,000 lifetime fills. This is a **read-only, scripted-test-only** revision. No actual broker connection was made and no Alpaca orders can be placed or canceled by the adapter.

## Implementation

- `broker/integrity.py`: `reconcile_snapshot()` now reads only `get_account()` and `get_positions()`. Expected positions and optional cash are compared exactly as before. It no longer fetches or claims to validate lifetime FILL activities. The `Reconciliation.activity_count` field was removed because it was not a meaningful property of a point-in-time balance comparison.
- `broker/inspect.py`: removes `activity_count` from the optional `reconciliation` JSON output. **API-output change**: consumers expecting the old field must update.
- `tests/test_rev3_broker.py`: updates the legacy snapshot assertion to match the revised contract.
- `tests/test_rev32_snapshot.py`: eight additional regression tests: matching/mismatched snapshots, fail-closed account status, simulator contract, CLI success/refusal, continued order-specific fill retrieval, and strict no-write behavior. The scripted Alpaca transport explicitly fails on any activity request made by the snapshot path; it does not invent thousands of synthetic historical fills.
- `README.md` and `REV3_1_REVIEW.md`: clarify the reduced snapshot scope and non-atomic broker reads.

## Evidence and limits

- Full suite: 93 tests passing (85 preexisting plus 8 new), executed offline on the build host.
- `main.py`, `core/store.py` and `core/config.py` are byte-for-byte unchanged from Rev.3.1 and the frozen Rev.2.5 baseline.
- `reconcile_order_fills()` continues to use `get_activities(order_id=...)` with the preexisting pagination and identity checks. That path is *not* an account-wide request. Its existing per-order page safety limit remains.
- This is **not** a full financial reconciliation system. It checks current broker account cash and positions against independent expectations. It does not attribute fills, fees, cash transfers, corporate actions, margin changes, or settlement to a broker ledger. Account and positions are read separately, so concurrent broker changes can produce false mismatches. For strong evidence use a quiet paper account; discrepancies must fail closed pending investigation.
- Scripted responses and `SimulatedBroker` are exclusively offline tests, **not real Alpaca evidence**. An authenticated, explicitly authorized paper read-only check is still required in Rev.4.
- Python 3.13 `ResourceWarning`s about SQLite connections may appear in the older replay tests; those warnings predate Rev.3.2 and should receive independent investigation prior to production qualification.

## Reviewer commands

```bash
cd axiomis
python3 -m unittest discover -s tests -v
python3 tests/test_rev32_snapshot.py -v
python3 tests/test_rev3_broker.py -v
python3 tests/test_rev31_broker.py -v
```

## Reviewer checks

1. Replace the Alpaca adapter transport with one that refuses *every* unfiltered FILL request. Run snapshot reconciliation and the `broker.inspect` expectations mode; neither should request activities.
2. Ensure both matching and mismatching position/cash comparisons preserve their result and error behavior.
3. Verify order-specific FILL reconciliation still validates identity, quantity, pagination and duplicate activity IDs.
4. Verify no Alpaca POST, DELETE, PATCH or PUT capability was introduced.
5. Confirm absence of `activity_count` is intentional and documented, and no test result is represented as actual broker evidence.
