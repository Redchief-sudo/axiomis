# Axiomis Rev.5.2.1.3 — Broker clock and catch-up hardening

**Status:** review candidate. **No Alpaca broker writes; no submission authorization.**

## Changes against Rev.5.2.1.2

- `order_control/recovery.py`: Alpaca clock timestamps now use the existing `broker.market_data.broker_time` RFC3339 decoder, accepting `Z` and nonzero UTC offsets including Eastern time and fractional seconds up to nine digits. Broker time is normalized to UTC. Host-versus-broker skew policy is unchanged (two seconds). An optional bounded `scan_until` permits a continuity assessment covering one catch-up chunk without fetching the entire backlog.
- `order_control/journal.py`: a single canonical UTC microsecond checkpoint encoder is used for persisted checkpoint events and metadata. Reopen validation compares parsed instants, so equivalent whole-second strings do not create false corruption findings. `catch_up_continuity()` performs one read-only, budgeted window under the exclusive journal transaction and commits a `CONTINUITY_CHECKPOINT` event with its metadata update only after full assessment. Rollback restores the previous checkpoint. This is not a dispatch marker and does not send orders.
- `tests/test_rev5213_clock_catchup.py`: eight additional tests covering wire-format clock parsing via the real adapter, Eastern offsets and nanosecond fractions, whole-second checkpoint reopen, repeated catch-up windows and restart, incomplete responses, detected contradictory broker orders, event-chain tampering, and adapter-clock/recovery integration.
- Journal schema **6**. Existing schema-5 journals are deliberately refused; preserve them rather than overwriting evidence. Historical replay schema unchanged.

## Operational and safety limits

- The catch-up method needs an existing local intent as an event-chain anchor. It does not create one or change the intent's trading state. A journal without any intent cannot use this API, and any unsupported scenario fails closed.
- Catch-up is **one bounded chunk per explicit invocation**, not an unattended background processor. The caller must repeat it as needed. A dense interval that cannot be resolved under Alpaca's request budget refuses and does not advance. A long-idle journal can progress through multiple sparse windows without dispatch.
- A checkpoint is only a bound on previously assessed **broker-visible** history. History retention, delayed visibility beyond the configured margin, hidden API omissions, time-filter precision, account-level rate limits and independently durable external rollback anchoring remain unqualified. This revision does not prove the absence of broker orders.
- `broker_time` uses Python `datetime` and therefore normalizes nanosecond timestamp input to microsecond precision. It correctly interprets offsets; it is **not** a claim that nine-digit fractional time is preserved in checkpoint arithmetic. Nanosecond-exact comparisons elsewhere in market-data processing remain unchanged.
- All non-final and uncertain intents remain unresolved. Replacement-chain resolution, capital reservations, permissioned paper order execution and operator-governed final resolution remain future work.
- The double read is not an atomic Alpaca snapshot. Foreign account activity cannot be locked by SQLite. Broker reconciliation and orphan checks continue to fail closed when evidence is contradictory or unqualified.

## Reproduction

```bash
cd axiomis
python3 -m unittest discover -s tests -v
python3 tests/test_rev5213_clock_catchup.py -v
python3 -m compileall -q broker order_control tests
```

Verify broker adapter's only HTTP method is GET. Review source and tests directly; successful tests with simulated data are not live Alpaca qualification.
