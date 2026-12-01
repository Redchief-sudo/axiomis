# Axiomis Rev.3 — broker contract and evidence adapters

## Scope and safety

Rev.3 establishes **a broker-neutral contract, an explicit-fill deterministic
simulator, and an authenticated Alpaca PAPER read-only adapter**. Its broker code
is **not connected to `main.py`** and cannot place or cancel actual orders. The
Rev.2.5 offline replay implementation is intentionally unchanged: same
`main.py`, same `core/store.py`, same replay database schema version 7, same
strategy and accounting behavior. `broker` is not part of the replay's source
fingerprint because it is not a dependency of the replay.

### Rev.3 implementation

- `broker/port.py`: typed Decimal account, position, quote, clock, order,
  order-request, and fill-activity records; structural BrokerPort contract;
  distinct definitive rejection, transient unavailability, ambiguous outcome,
  and trading-disabled errors.
- `broker/simulated.py`: entirely local script-driven broker, client ID
  uniqueness, explicit full/partial fills, fractional quantities, cash and
  inventory updates, cancellation preserving partials, ambiguous-accepted
  submission injection. No invented random prices or automatic fills.
- `broker/alpaca_paper.py`: API-key authenticated **GET-only** paper account,
  positions, clock, order history, order-by-client-ID, fill activities and IEX
  US-stock latest quote; fixed hosts and redirect refusal. `submit_order` and
  `cancel_order` always raise `TradingDisabled`.
- `broker/integrity.py`: exact Decimal position/cash snapshot comparison and
  read-only client-order-ID recovery; not-found and outages remain **unknown**.
  Order filled quantity must match enumerated fill activities, otherwise
  reconciliation fails closed. Fees, funding, and non-fill activities are NOT
  reconciled in Rev.3.
- `broker/inspect.py`: opt-in read-only paper-account inspection CLI with
  optional independent expected-positions JSON.
- `tests/test_rev3_broker.py`: isolated conformance, simulated-fault and
  read-only adapter tests, plus a source-scanning regression gate that rejects
  dynamic-import APIs in the *offline engine*.

## Running tests

```bash
cd axiomis
python3 -m unittest discover -s tests -v
python3 tests/test_rev3_broker.py
```

These tests run entirely offline. They use fake keys and a fake request
transport. They do not access Alpaca.

## Optional paper read-only inspection

Set **paper keys** in your own terminal (never share them in chat or commit
`.env` files). The adapter connects only to Alpaca's paper trading host and
Alpaca's shared market-data host:

```bash
export APCA_API_KEY_ID='your-paper-key-id'
export APCA_API_SECRET_KEY='your-paper-secret'
python3 -m broker.inspect --symbol SPY
python3 -m broker.inspect --client-order-id 'an-existing-client-order-id'
```

For a *separately verified* expected position snapshot, create a JSON object
like `{"SPY": "0.125"}` and run
`python3 -m broker.inspect --expected-positions-json expected.json`.
A mismatch exits with code 2. Never assume an offline replay inventory equals
real paper broker inventory. Rev.3 does not establish ledger ownership of
existing paper holdings.

## Deliberate limits / Rev.4–6 acceptance backlog

1. No broker-side submissions/cancels, order intent persistence, or live order
   gateway. These require atomic intent reservation, idempotency, broker
   acceptance/ambiguity handling and audited risk preflight in Rev.5.
2. The Alpaca adapter is **US equities only** for quotes. Crypto, options,
   exchange calendars and asset-class quantity validation require separate
   verified adapters and contracts.
3. `get_orders` refuses when a 500-row response indicates possibly incomplete
   history. The FILL activity reader caps at 100 pages and refuses truncation.
   Production reconciliation will need durable paginated cursors/time windows,
   non-fill activity fees and settlement processing.
4. This read-only snapshot comparison is not a complete broker-ledger
   reconciliation. No attribution of opening balances, fees, corporate actions,
   cash transfers or historical carryovers is attempted.
5. Quote `timestamp` is preserved, but Rev.3 doesn't decide freshness against
   a broker clock or enforce market session eligibility.
6. Alpaca integration was **mock-tested only**. Actual credentials/network
   connectivity and endpoint permissions have **not** been verified here.
7. Historical replay's static source fingerprint does not discover
   `importlib.import_module` / `__import__`. Rev.3 adds an automated guard that
   fails tests if those APIs appear in the offline engine. Other runtime
   monkey-patching and custom import hooks remain unsupported.
8. SimulatedBroker is a conformance fixture, not a realistic fill simulator or
   reliable analog for Alpaca latency, fees, broker settlement or outages.

## Reviewer checklist

- Confirm no broker POST/PATCH/DELETE path or live URL is reachable.
- Confirm missing lookup, HTTP errors and timeout cannot trigger resubmission.
- Probe 404 lookups: the adapter currently treats HTTP 404 as *unavailable*,
  not conclusive nonacceptance; recovery always yields unknown.
- Validate mock response parsing, exact Decimal accounting, duplicate IDs,
  partial fill cancellation and order-to-fill agreement.
- Run all 53 Rev.2.5 baseline tests and new Rev.3 tests.
- Confirm the offline replay files `main.py`, `core/store.py`, config, strategies,
  and schema are byte-identical to Rev.2.5.
- Treat broker read-only connectivity as a *future permissioned test*, not
  paper-trading qualification.


> Superseded in part by `REV3_1_REVIEW.md`: Rev.3.1 uses an order-filtered FILL endpoint, maps order lookup 404 to `None` (recovery remains UNKNOWN), and distinguishes authentication failures.
