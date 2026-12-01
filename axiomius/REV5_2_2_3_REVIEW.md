# Axiomis Rev.5.2.2.3 — replacement-chain evidence increment (not full resolution)

## Scope and non-claims

Added `order_control/replacement.py` and nine deterministic regressions. The new read-only `assess_replacement_chain(journal, broker, predecessor_client_id)` checks a journal-observed `REPLACED_REVIEW_REQUIRED` predecessor against two broker-visible exhaustive history snapshots, follows all visible `replaced_by_order_id` links, validates unique order IDs and client IDs, immutable order identity across both snapshots, status/quantity coherence, same symbol/side, per-order FILL activity sums, unique activity IDs across the chain, and preservation of already recorded predecessor fill IDs. It reports actual visible successor quantity, verified fills across the linked orders and current successor remaining quantity. It cannot release any reservation, resolve a journal status, authorize dispatch, or infer that an absent order was never submitted.

**This is an incremental review artifact, NOT full Rev.5.2.2.3 completion.** The existing adapter does not expose direct order-ID lookup. Whole-account history is potentially expensive, cannot prove server retention or history atomicity, and may not include lagged successors. A missing successor fails closed. Status `filled`/`canceled` cannot alone constitute an independently complete account-wide reconciliation. Thus `chain_terminal` describes *the last broker-visible successor's current status* only. Every `release_authorized` and `dispatch_authorized` is hardcoded false. `OUTCOME_UNKNOWN` remains unresolved and cannot be converted to NOT_SENT by any of these observations.

## Explicitly outstanding before any order submission

1. Broker-neutral direct order-ID lookup and narrowly scoped successor evidence with real Alpaca response fixture conformance.
2. Durable verified chain recording, conservative replay validation, and account-wide duplicate fill attribution.
3. Evidence-backed operator resolution of `OUTCOME_UNKNOWN` and `REPLACED_REVIEW_REQUIRED` without treating lookup 404 as proof of non-submission.
4. Bounded-price limit-order support, actual dollar-capital reservations, account-wide working-order coverage, and external rollback anchor.
5. Live-paper qualification of retention, lag, filters, quote size units, and request rate limits.

Frozen broker adapters, previous journal and exposure report remain unchanged; **no POST, PATCH or DELETE added**. No broker order was submitted by the new module.

## Verify

Run `python -m unittest discover -s tests -q` from the extracted `axiomis` directory. Run `python -m unittest discover -s tests -p 'test_rev5223_replacement.py' -v` for the new tests. Check every entry in `REV5_2_2_3_SHA256.txt` with `sha256sum -c REV5_2_2_3_SHA256.txt`.
