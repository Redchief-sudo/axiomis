# Axiomis Rev.4.2 — independent review guide

## Scope and invariants

This is a focused hardening of the read-only Alpaca stock quote path after an
authenticated IEX quote returned a positive bid and zero ask after market close.
It does not enable broker writes or produce guessed tradeable prices.

Touched production files: `broker/market_data.py`, `broker/alpaca_paper.py`,
`broker/market_inspect.py` (version label only). Added
`tests/test_rev42_quote_quality.py`, documentation updates.

## Verify

```bash
python3 -m unittest discover -s tests -v
python3 tests/test_rev42_quote_quality.py -v
```

The regression includes a user-observed quote-shaped fixture, a positive
high-precision two-sided quote, missing/zero quote sides, malformed or
nonfinite values, crossed prices, stale and future timestamps, sanitized CLI
exit 2, and the forbidden order-write boundary.

## Review focus

1. Confirm one-sided quotes always fail closed **before** age checks.
2. Confirm positive valid two-sided quotes preserve `Decimal` exactly.
3. Confirm missing/zero ask never becomes executable from a best-effort fallback.
4. Confirm CLI errors disclose stable reason codes, not full payloads/credentials.
5. Confirm the offline replay core and broker order reconciliation remain
   byte-identical to Rev.4.1; broker writes are still disabled.

## Not verified by these scripted tests

This revision has not been authenticated by the assistant against Alpaca. A
user separately observed successful authenticated paper account inspection and
390 AAPL one-minute IEX bars, and one unusable one-sided AAPL IEX quote. Those
observations do not establish that an exchange-time current two-sided quote
has passed live validation. Account snapshot reads remain non-atomic.

The CLI emits a refusal reason but does not persist market-data event history.
No assumptions of strategy profitability or live/paper trade execution follow
from these tests. Existing Python 3.13 SQLite ResourceWarnings from older
replay tests remain a separate maintenance issue.
