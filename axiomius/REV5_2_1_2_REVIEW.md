# Axiomis Rev.5.2.1.2 — Scoped Broker Discovery Hardening

**Status:** implementation for independent forensic review. **No Alpaca POST or DELETE. No dispatch authorization.**

## Change scope

From approved-for-remediation Rev.5.2.1.1:
- `broker/alpaca_paper.py`: explicit bounded `get_order_history_window(start,end)` using Alpaca `after`/`until` exclusive time filters. Saturated 500-order pages trigger overlapping, progressively smaller sub-windows. At most 40 Alpaca order-list requests per scan, otherwise fail closed. Overlap equality checks immutable identity and monotonic status/fills; duplicates count only once. Dense intervals, unprogressing subdivisions and conflicting evidence refuse.
- `broker/port.py`, `broker/simulated.py`: same read contract; the simulator remains scripted, with no claims about real broker retention.
- `order_control/recovery.py`: broker `/v2/clock` against host UTC within 2 seconds; two bounded window reads, starting at persisted checkpoint minus five minutes (or journal creation minus ten minutes at initial scan). Finish at broker time plus one day. Unresolved broker orders get direct client-ID checks (maximum 100); finalized orders newer than the latest checkpoint event must appear in scoped discovery. Every non-final or uncertain local intent remains unresolved. A successful scan is **never** permission for order dispatch.
- `order_control/journal.py`: schema **5**, with checkpoint stored in `journal_meta` and bound to the SHA-256 event chain by the `DISPATCH_PENDING` event, committed atomically with the marker. Checkpoint is broker clock time at scan start minus 30 seconds. On rollback the in-memory checkpoint is reloaded from SQLite. Existing schema-4 journals refuse automatically; preserve them as evidence.
- Regression tests: split boundary, dense-order refusal, overlapping fill changes, per-scan request cap, clock drift refusal, delayed visibility, restart and checkpoint tampering, failure rollback, 50k historical simulated orders plus 251 completed local intents, no individual completed-order lookups.

## Critical qualifications

1. **Broker history is not complete by mathematical proof.** Alpaca can silently omit orders, show them late, or retain history for less time than the application assumes. Even two equal reads are non-atomic. The five-minute overlap and 30-second checkpoint lag are conservative policy values **not a verified broker visibility SLA**.
2. **Initial journal creation timestamp remains local.** Rev.5.2.1.2 refuses a broker/host clock discrepancy greater than two seconds at assessment. The initial scan begins ten minutes before stored creation. This does not retroactively prove clock accuracy when the journal was created. The initial discovery window and broker retention must be qualified on paper before enabling orders. Schema-4 journals are not migrated.
3. **Terminal orders older than a checkpoint** are not individually looked up on every assessment. Their continued historical availability is an external broker-retention assumption. Recent terminal orders must still appear in scoped discovery. A restored journal can regress to an older checkpoint and cause a broader rescan; an external, independently durable rollback anchor remains unimplemented.
4. **Time filter precision** is not independently qualified against Alpaca. Overlap is measured in minutes; a timestamp encoding discrepancy larger than that gap can still cause omissions. A test with actual rapid paper orders and same-time submissions remains necessary.
5. **Request budget:** at most 40 order-list requests per scan × two scans = 80, plus at most 100 unresolved-order lookups, plus account/clock requests. Real account-wide API consumption may exceed an account limit due to other activity, which must fail closed. Requests are counted by attempted read calls in tests; no live throughput is claimed.
6. **No exposure reservations, replacement-chain resolution, external rollback anchor, or live broker writes exist in this revision.** Rev.5.2.2 must resolve unknown/replaced intents with audited evidence, and Rev.5.2.3 must independently qualify paper submission.
7. **Concurrency:** the journal's database lock spans continuity and the durable pre-dispatch marker; this does not prevent changes made by an outside actor or make Alpaca history atomic.

## Reproduce

```bash
python3 -m unittest discover -s tests -v
python3 tests/test_rev5212_discovery.py -v
python3 -m compileall -q broker order_control tests
```

Review the actual implementation and test fixtures. Confirm no POST methods were introduced. Any new schema-5 journal must use a **new database**; do not overwrite old trading evidence. Live orders remain prohibited.
