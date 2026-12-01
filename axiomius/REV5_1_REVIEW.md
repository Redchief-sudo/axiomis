# Axiomis Rev.5.1 — Execution intent journal (independent review candidate)

## Scope and safety classification

This revision adds **local, durable execution intent recording and read-only broker observation** in the new `order_control/` package. It **does not** enable Alpaca submission, cancellation, or paper/live trading. `AlpacaPaperReadOnly.submit_order` and `cancel_order` still raise `TradingDisabled`; all HTTP requests in the Alpaca adapter remain GET. **PREPARED does not mean submitted, broker-accepted, authorized, sized, or executable.**

Rev.4.6 remains the frozen read-only data baseline. Market-hours quote-size-unit qualification remains outside this revision. No new synthetic quotes or simulated market evidence are provided. The test `SimulatedBroker` is only used as a deterministic contract fixture; it is not proof of Alpaca submission or fills.

## Implementation

- `order_control/journal.py`: SQLite WAL, `synchronous=FULL`, immediate explicit transactions, Linux `fcntl` exclusive file lock, a persistent one-time venue/account binding, canonical decimal quantities, unique client-order IDs, and transactional audit event records.
- A repeated identical request returns its prior durable record and does not append a new PREPARED event; a conflicting request with the same ID is refused.
- `withdraw` affects **only** a PREPARED local intent and **does not** cancel a broker order.
- `mark_external_outcome_unknown` can record an operator-supplied **external reference** to an ambiguous submission; it does not send the order or establish whether the external attempt succeeded. Recovery stays fail-closed.
- `reconcile_observed` performs **read-only** broker account check plus order-specific reconciliation through `reconcile_order_fills`, requiring the broker order's identity, quantity and fill evidence to agree. It never submits or cancels, and it refuses unverified/missing orders or lagging fill activities without advancing local state. Observed status and fill quantity cannot regress, and terminal contradictions require intervention.
- Events are SHA-256 chained and replayed into the current materialized state at open; the chain is a **local consistency check, not a tamper-proof or externally signed audit ledger**. An attacker with full DB write access can rewrite data and hashes; that threat must be addressed before production.
- Independent journal DB; **not** the Rev.2 replay ledger and not a complete broker financial ledger. There is no cash/fee/settlement or reservation accounting here.

## Critical integration boundaries

1. No submission authorization exists in Rev.5.1. There is intentionally no `submit_order`/`cancel_order` on the journal. Its durable PREPARED state is **not** a ticket to submit.
2. A future Rev.5.2 gateway must atomically persist the irreversible pre-dispatch state **before** attempting broker POST, prevent parallel/duplicate client IDs, and treat transport ambiguity as unknown forever until broker evidence resolves it.
3. Before any POST, separately qualify broker-paper credentials, clock, buying power, inventory, open-order reservations, quote freshness and feed-specific size units, fee assumptions and immutable risk authority. Merely observing an order does not qualify any of those.
4. Cross-call broker snapshots are not atomic; a broker may change between `get_account`, `get_order...` and activities. Disagreements refuse, but matching reads are not a guarantee of a quiescent account.
5. This code is Linux-specific due to `fcntl`. DB and `.lock` should be stored on a filesystem with reliable local locking and SQLite durability guarantees. Do not place production journals on an unqualified network filesystem.
6. There are no API keys in journal events, and operator references must not contain secrets; there is no automatic evidence redaction from arbitrary operator-provided strings.
7. This revision does not claim real order or execution evidence: all new tests use an explicit in-memory simulated broker.

## Reviewer tests

From the extracted `axiomis` directory:

```bash
python3 -m unittest discover -s tests -v
python3 tests/test_rev51_intents.py -v
python3 -m compileall -q broker order_control core execution
```

Additional independent checks:

- Compare frozen Rev.4.6 Python files byte-for-byte; ensure `core.store.source_fingerprint()` is unaffected by the **new isolated** `order_control` package.
- Search the Alpaca adapter for HTTP verbs other than GET. Ensure the journal has no network send methods.
- Inject SQL failures during PREPARED and OBSERVED commits and check full rollback.
- Restart after partial fill and after an ambiguous external outcome; require exact durable state.
- Inject a broker order mismatch, omitted fill activity, revoked account, or changed broker ID; verify fail-closed and no local state commit.
- Run two concurrent openers; second must refuse without mutating the journal.
- Edit both a chained event and materialized status directly; reopening must detect either inconsistency.

## Deliberate scope exclusions

Rev.5.2+ must design and review order dispatch gating, verified idempotency and post-submit recovery separately. Rev.5.3+ must address broker financial ledger and fees. Rev.5.4+ must run fault injection with permissioned paper broker, requiring separate operator approval. This archive is **not qualified for paper orders**, much less live trading.
