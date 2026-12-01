# Axiomis Rev.5.1.1 — Execution Journal Integrity Hardening

## Scope and safety

Rev.5.1.1 changes the **read-only** execution intent journal contract. It does not authorize or submit/cancel an Alpaca order. Broker integration remains read-only; the simulator is a test double, not broker evidence.

This is a **new database schema (version 2)** for the execution intent journal, incompatible with Rev.5.1's journal schema (version 1). Old journal files are refused; do not delete or overwrite them. This schema change does **not** modify the separate Rev.2.5 historical-replay SQLite schema.

## Changes

- Persistent random 96-bit journal identity and generated, scoped 43-character `client_order_id` values. Foreign order IDs are rejected at prepare. Existing free-form IDs are not silently adopted.
- Canonical path lock and SQLite `locking_mode=EXCLUSIVE`, with hard-linked database files refused. Cross-process symlink contention is tested. SQLite files must live on a local filesystem with reliable POSIX file-lock semantics; unsupported mounts must be excluded at deployment.
- One validated observation-state contract used by live broker reconciliation and journal history reconstruction, including `pending_cancel`, `pending_replace`, `done_for_day`, `stopped`, `calculated`, `suspended`, `held`, `accepted_for_bidding`, and existing statuses.
- `replaced` orders require an explicit successor order ID, persisted as a link. They are recorded as `REPLACED_REVIEW_REQUIRED`; the successor's fills, ownership, and exposure are **not** yet resolved, so downstream order dispatch must remain prohibited.
- Checks for recorded fill ID monotonicity, non-regressing filled quantity, accepted/filled state consistency, order type and time-in-force equality.
- Preparation validates equity symbol syntax and exact quantities (no more than nine fractional decimal places); only market/day is permitted for this equity-only journal revision.
- The `Order` read model now exposes `replaced_by_order_id`, order type, and time in force. Alpaca response parsing reads the corresponding optional fields; unknown terms fail journal reconciliation, never assumed to be market/day.

## Explicit exclusions / Rev.5.2 blockers

- No dispatcher, broker POST, broker DELETE, real order submission, cancellation, or live execution.
- No conclusive recovery of replacement successor orders. Replacement chains remain an integrity hold until independently verified and designed.
- No complete buying-power, fee, slippage, risk-reservation, or ledger reconciliation. An UNKNOWN, pending, or replaced intent must count as potentially live in any future exposure computation. Rev.5.2 is not approved based only on this patch.
- A local SHA-256 event chain is not an externally anchored audit signature. A privileged attacker modifying the database can potentially recompute the chain.
- This test suite uses simulated broker responses; no authenticated Alpaca write path or live-account execution verification has occurred.

## Review focus

1. Review each Alpaca status and test partial fills in intermediate states, including cancel/replace windows and restart.
2. Try adopting an order ID from another journal; verify its persistent ID prefix prevents it.
3. Attempt two journal owners through symlinks, hard links, and independent processes.
4. Validate broker-terms identity (`type`, `time_in_force`) and rejection of unknown terms.
5. Inspect replacement links and verify unresolved successors cannot be treated as settled.
6. Repeat hash-chain tampering, rollback, fill-activity regression, and no-write checks.
7. Validate old database compatibility refusal and preserve prior journal databases as evidence.

Run `python3 -m unittest discover -s tests -v`; run each test file directly too.
