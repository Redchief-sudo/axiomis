# Axiomis Rev.4.1 review — read-only broker market data

## Change inventory
- `broker/market_data.py`: exact OHLC/volume parsing and explicit quote freshness.
- `broker/alpaca_paper.py`: U.S. equities historical bars, token pagination and verified quotes; GET only.
- `broker/state_validation.py`: two-read, fail-closed account and positions comparison.
- `broker/market_inspect.py`: read-only historical bar and optional quote check.
- `tests/test_rev41_market_data.py`: focused production-path contract tests.
- `README.md`: instructions, bounds and unverified external requirements.

## Review checklist
1. Confirm `broker/alpaca_paper.py` contains no POST, PATCH, DELETE or PUT route.
2. Verify last-page handling, advancing tokens, duplicated timestamps, OHLC invariants and decimal precision.
3. Verify time-aware freshness checks reject stale/future-dated/crossed/zero quotes.
4. Verify read consistency rejects changed account balances or positions.
5. Run full suite. Compare frozen `main.py`, `core/store.py`, `core/config.py` with Rev.3.2.
6. Perform actual authenticated Alpaca paper reads separately; mocks cannot establish entitlement or live provider behavior.

## Non-goals and remaining gate
No streaming data, crypto bar support, exchange calendar, order placement, persistence
of broker observations, fee reconciliation, streaming reconciliation, or proven
live endpoint access. Rev.4.2+ must address these according to the roadmap.
Read comparisons are not atomic. Some market feeds may be delayed or require
paid entitlements. No simulated numbers are used outside named test scenarios.
