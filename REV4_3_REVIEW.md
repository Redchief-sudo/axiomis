# Axiomis Rev.4.3 — Independent forensic review

## Scope and safety boundary

Built from `axiomis-rev4.2-review.zip`. This revision changes **only** the read-only broker/market-data path and its tests/documentation. No order submissions or cancellations are enabled. Offline replay, accounting, order reconciliation and existing strategy files are unchanged. No live-account/API calls were made during this build. All quote/bar data used by new tests are labeled scripted fixtures; their values are not presented as market observations.

## Behavioral changes

1. **Inclusive bar end**: Alpaca's single-symbol stock-bar `start` and `end` are inclusive. The parser now accepts `timestamp == end`, rejects `timestamp > end`, and compares all nine RFC3339 fractional digits even for timezone-offset timestamps. Bar pages retain strict ascending order. Data are never gap-filled.
2. **Broker state**: `verified_broker_state` checks two reads of account ID, currency, status, cash and symbol quantities, independent of position order. It validates both reads' equity, buying power, average entry and market values, but does not require equal mark-to-market values. Returned snapshot is the second observation. These are not atomic reads and do not establish that no open orders exist.
3. **Quote schema**: preserved Decimal bid/ask size (`bs`/`as`) alongside price and timestamp. The existing freshness-only quote read remains distinct from the new optional `validate_execution_quote`. The latter demands caller-specified positive Decimal minimum bid/ask size and maximum spread in basis points, otherwise rejects `INCOMPLETE_QUOTE`, `INSUFFICIENT_QUOTE_SIZE` or `EXCESSIVE_SPREAD`. It is **not** an execution authorization, and displayed liquidity does not guarantee fills.
4. **Failure classification**: `QuoteQualityError` now derives directly from `BrokerError`, **not** `BrokerUnavailable`; a retry-on-outage handler will not treat a one-sided quote as a transport outage. CLI still reports errors with code 2.
5. **Clock**: optional `--clock-max-skew-seconds` checks the host UTC clock against the Alpaca market clock, then validates the quote using broker-time reference when accepted. It refuses clock drift with `CLOCK_SKEW`. This compares two non-atomic reads and does not solve network latency or prove synchronized clocks absolutely.
6. **Empty intervals and pagination**: explicit `bars: null` and `bars: []` are accepted as *empty* intervals; missing `bars` key is refused. `page_size` is configurable 1–10000; token and sequence checks remain. This behavior is covered by scripted responses, **not** confirmed against a real weekend API response.
7. **Inspection diagnostics**: on quote-quality failure, the read-only CLI emits sanitized historical-bar metadata and an explicit `overall_status: REFUSED` JSON result, exits 2, and does not claim full inspection success. With no optional quote check it emits `overall_status: PASSED` for the historical retrieval only.

## Verification commands

```bash
cd axiomis
python3 -m unittest discover -s tests -v
python3 tests/test_rev43_market_integrity.py -v
python3 -m broker.market_inspect --help
```

All tests are scripted/offline. Do not treat their passing as authenticated broker verification.

## Reviewer adversarial cases

- Exact `end` bar accepted; bar one nanosecond after it rejected, including continuation pages.
- Out-of-order and duplicate bars, repeated tokens, incomplete pages and invalid timeframe still fail closed.
- Changing mark-to-market equity or position market values, or reordering symbols, does not trigger a false inventory mismatch; changed cash, quantity or identity does.
- One-sided quote (`bp=335.01`, `ap=0`, `bs=40`, `as=0`) still fails and isn't retried as a transport outage.
- Positive ask but zero ask size and extreme spread fail *execution-eligibility* checks; valid bounds must be supplied explicitly.
- Broker clock skew is refused before a quote can pass when that policy is enabled.
- Snapshot and order reconcilers do not request lifetime fills and the Alpaca adapter remains GET-only.
- New tests do not modify production code or account state.

## Next live verification (operator only)

With paper credentials loaded locally, test an inclusive mid-session end time and a weekend interval. During market hours, test a two-sided quote with its actual sizes, quote timestamp and clock-skew policy. **Never upload `.env` or keys.** Rev.4.3 is read-only and cannot submit/cancel paper or live orders.

## Remaining limits

Historical bars and account state are not atomic snapshots. Quote freshness and displayed market liquidity are not price-execution guarantees. No externally sourced ground-truth benchmark of market-data completeness was performed. The older SQLite `ResourceWarning` messages under Python 3.13 remain outside this broker-only change. No trading edge has been proven.
