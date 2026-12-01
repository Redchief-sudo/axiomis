> **Rev.3 addendum:** See [REV3_REVIEW.md](REV3_REVIEW.md) for the new isolated broker contract, read-only Alpaca paper adapter, simulator and acceptance limits. Offline replay remains Rev.2.5-compatible.

# Axiomis Rev.2.5 — review candidate: replay provenance stabilization

**Scope:** research-grade, deterministic historical CSV replay foundation. **NO** real-market API, real broker, Alpaca paper order, live order, AI model training, adaptive strategy evolution, or realistic liquidity model. This archive supersedes the Rev.2 code from which it was patched. Rev.2 through Rev.2.4 databases cannot be resumed under Rev.2.5 (schema v7 and source/configuration compatibility rules); preserve older SQLite files as immutable evidence and create a new database.

## Tests and run

Requires Python 3.12 or newer on Linux (stdlib only; uses `fcntl.flock`). From the project root:

```bash
python3 -m unittest discover -s tests -v
python3 tests/test_replay.py                # all tests in that module, not 10 of 12
python3 main.py --csv /absolute/path/bars.csv --db ./run.sqlite
python3 main.py --csv /absolute/path/bars.csv --db ./run.sqlite --max-bars 100
python3 main.py --csv /absolute/path/bars.csv --db ./other.sqlite --risk-per-trade 0.005 --max-exposure 0.5
```

The CSV requires `timestamp,price,volume`, strictly increasing UTC-offset-aware ISO8601 timestamps, finite positive prices, and finite nonnegative volumes. Source data is not included or fetched. The entire file is loaded into memory; **only strategy lookback deques are bounded**. CSV data is read into one immutable in-process byte snapshot from which both rows and SHA256 are derived.

## Strategy and replay semantics

- The baseline signal requires **positive price momentum** as well as above-baseline recent volume (default early-trend ratio **1.05**, not 0.95; exactly flat volumes no longer qualify). Volume states use ratios to the last `volume_window` observations rather than fixed instrument-specific raw volume. Early observations warm up before signals can fire. Thresholds and strategy windows (reflexivity cutoff/scale, signal-state window, early-trend count, momentum lookback, exit exhaustion lookback) live in validated `Config` and can be set on the CLI. The default reflexivity cutoff is **0.80** (scale 1.5), which blocks borderline early-trend signals with 1.05x–1.20x relative volume; this is a tunable heuristic, not validated predictive reflexivity. There is no empirically validated predictive edge, and this is not a learned reflexivity model.
- Signals from bar N become simulated fills at bar N+1, priced from that bar's observation plus configured fixed slippage/fees. This is a toy fill mechanism: no order book, partial fills, bid/ask spreads, latency, broker statuses, or actual executable liquidity.
- Long-only single position. Quantity increments default to 1e-8 for the **crypto-oriented offline replay**, not Alpaca equities or any real broker. Use venue-specific quantities and execution rules before any future broker development.
- Position sizing estimates entry fees plus expected sell-side slippage and fees at a stop-distance exit. `risk_per_trade` is a *sizing constraint* that does not bind at the default 25% exposure cap, but can bind with a higher cap (tested); it is NOT a guaranteed maximum realized loss. A gap can exceed the stop budget. A conservative configuration gate rejects assumptions where modeled flat-price entry-to-liquidation costs at full exposure exceed **50%** of the maximum drawdown budget; other adverse price moves can still breach that limit.
- Marked equity estimates immediately liquidatable value under fixed slippage and exit fees, rather than the raw mid/last price. Realized P&L on each **sell** row is for that completed trade only; `meta.realized_pnl` is cumulative. Costs exclude financing, taxes, spread/liquidity variability, borrow, and exchange restrictions.
- Every processed observation, associated fill, event, and metadata update is one atomic SQLite transaction. Replay resumes deterministically, verifies processed CSV prefix, verifies normalized configuration, schema version, and the SHA256 of **`main.py`, the seven runtime packages, and recursively discovered project-local static import dependencies** (`agents`, `core`, `data`, `execution`, `intelligence`, `meta`, `risk`), recursively and path-deterministically. Statically imported top-level helpers are covered; the loaded module set is monitored cheaply before each bar commits, and newly loaded project modules cause a refusal. Unimported root-level research scripts, `notebooks/`, virtual environments and tests do not affect replay compatibility. New runtime package modules are included. A new production module changes the fingerprint; edited code requires a new database. Unprocessed bars can be appended to the CSV; changing/removing previously processed bars is refused. Source changes require a new DB. Every validated invocation appends a row to `replay_inputs` with UTC time, snapshot SHA256, total input bars, start/end processed sequences, and `COMPLETED` or `IN_PROGRESS` status. Each processed bar updates its range in the same transaction as its trades/accounting, so interrupted invocations remain traceable without claiming uncommitted rows; no-op invocations are also recorded. A failed invocation is left `IN_PROGRESS` for forensic visibility; this does not imply an OS process remains running. Two processes using the same DB path refuse through an OS file lock (`.lock`). No supported in-place migration of old DBs.
- Impossible pending state (buy while holding, sell while flat, unknown status), negative/invalid holdings, and configuration mismatches are refused. Pending buy rejected at execution is recorded in the `events` table with a reason. SQLite errors are caught by the CLI and reported as `Replay refused`, not silently ignored.
- Drawdown uses marked liquidation equity versus persisted peak, and a breach records an explicit `risk_stop` event and permanently latches `DRAWDOWN_STOPPED` for that run. An open position receives a next-bar `drawdown_exit` sell signal; exits are **not immediate** and gaps can worsen loss. The system does **not** automatically re-enable entries on recovery. For fresh research after review, create a new replay DB with its own experiment evidence; do not delete or silently reset a stopped ledger.

## Inspect evidence

```bash
python3 - <<'PY'
import sqlite3
with sqlite3.connect('run.sqlite') as db:
    for table in ('observations','fills','events','replay_inputs','meta'):
        print(table, db.execute(f'SELECT * FROM {table} LIMIT 10').fetchall())
PY
```

## Corrected audit findings

1. Price-aware momentum + relative volume thresholding, both configured (still untrained baseline).
2. Sell-row P&L represents the single completed trade, tested across multiple trades.
3. Explicit schema and strategy/source fingerprint prevents mixed-code resume.
4. Persistent drawdown circuit breaker with event, status and next-bar liquidation signal; no unsafe automatic reset.
5. Invalid pending states refuse without advancing the observation.
6. Denied pending buys recorded with reasons.
7. Sizing accounts for modeled exit costs, with the nonbinding risk-cap interaction documented.
8. Append-only CSV extension supported after verifying processed observations.
9. Input parsing and SHA256 use the same byte snapshot.
10. Direct test execution includes all classes.
11. Decimal config validated and normalized; fees bounded; all config fields exposed as CLI arguments.
12. Replay setup and runtime SQLite errors are handled with deterministic cleanup and single-process locking.

Removed unused legacy `position_manager.py` and `logger.py`; retained `symbol` as explicit dataset labeling/experiment metadata, **not** a broker routing control. The model remains intentionally long-only and offline.

## Rev.2.5 reviewer checklist

- Run `python3 -m unittest discover -s tests -v` and each module directly (`tests/test_replay.py`, `tests/test_remediation.py`, `tests/test_rev22.py`, `tests/test_rev23.py`, `tests/test_rev24.py`, `tests/test_rev25.py`).
- Confirm volume default 1.05 rejects flat-volume entries; a rising relative-volume sample still opens/closes trades.
- Inspect `replay_inputs` after append-only resume and a forced mid-bar failure. An incomplete invocation remains `IN_PROGRESS` with its last committed sequence.
- Try `--fee-bps 100 --slippage-bps 50 --max-exposure 0.90` and confirm preflight refusal (over half the modeled drawdown budget).
- Confirm a new `.py` module **inside a runtime package** changes the fingerprint and prevents resume, while `scratch_analysis.py` and `notebooks/explore.py` do not.
- Verify risk-budget versus exposure-budget binding, configurable lookbacks, and full cash reconciliation.
- This remains Linux-only because locking uses `fcntl`; the complete CSV file still loads into memory. Quantity increments remain crypto-oriented; no broker/API/real-price feed was added.

## Future Rev.3 gate

BrokerPort conformance, authenticated market data, broker calendar and quantity rules, confirmed order attribution, recovery for ambiguous submit outcomes, reconciliation and settlement, continuous risk/integrity verification, plus separate permissioned real paper qualification. **Do not use Rev.2.1 with real capital.**

### Previous Rev.2.2 change log

1. Real above-baseline volume filtering (default 1.05) with price confirmation retained.
2. Configuration preflight for modeled round-trip transaction costs against drawdown budget.
3. Append-only per-invocation input provenance, transactional range updates and explicit interrupted status.
4. Automatic source fingerprint across production Python files, including newly added modules.
5. Validated, CLI-configurable reflexivity and strategy-window parameters.
6. Regression tests showing risk/exposure sizing constraints; documented Linux and full-CSV memory limits.

### Previous Rev.2.3 hardening

1. Default relative-volume reflexivity cutoff raised from 0.70 to 0.80; controlled decision tests show that the cutoff now rejects a borderline early-trend signal while a valid, less restrictive cutoff permits it. This is still a simple strength heuristic, **not** a scientific model of reflexivity.
2. Cost feasibility guard reserves at least half the drawdown budget for adverse market moves, refusing higher modeled round-trip costs at maximum exposure. This is not a loss guarantee.
3. Rev.2.3 hashed the runtime package boundaries and `main.py`; Rev.2.4 additionally tracks imported project-local modules outside those folders, including newly introduced top-level helpers.
4. Source-fingerprint tests work exclusively on disposable temporary copies and never alter the real source checkout.
5. Schema version is now 5; use a new replay database rather than trying to resume older revisions.

### Rev.2.4 final integrity patch

- Runtime source identity hashes `main.py`, all seven runtime package trees, **and every loaded project-local `.py` module**, including imported top-level `helpers.py`. The loaded module list is checked on every replay bar before commit, so a late dynamic import stops the run rather than letting mixed-code observations commit. Do all intended runtime imports before opening a ledger; dynamically importing a new top-level module mid-run requires a new database. Unimported scratch files, `tests/`, virtual environments, and `notebooks/` are ignored. A Python extension module imported from within the project raises a fail-closed error.
- `Config` rejects a reflexivity threshold that cannot independently filter early-trend bars (`reflexivity_cutoff × reflexivity_scale` must exceed `early_trend_volume_ratio`).
- Schema version 6. Use a new SQLite ledger; earlier databases remain preserved as evidence.
- Tests exercise imported helper modification, ignored scratch files, late import refusal, and ineffective cutoff refusal.

**Scope remains offline historical replay only.** No paper/live brokerage connection, no trained AI, and no promised trading edge.


### Rev.2.5 launcher-neutral fingerprint and performance patch

- Source identity is built once when the SQLite ledger opens, from `main.py`, all seven production package trees, and project-local modules reachable through Python `import` / `from ... import ...` statements in those files. This includes statically imported top-level helpers, even if introduced later. An unrelated launch script and its exclusive imports are excluded. Any edited source included in that graph requires a new replay DB.
- Replay snapshots loaded project-local module paths at ledger open. On each bar it compares loaded `sys.modules` names (no filesystem reads). If the module name set changes, it resolves the loaded project-local path set and refuses the bar when that set has changed. Importing a new project module during replay, whether dynamically or statically, is unsupported and fails closed. Ordinary imports of unrelated standard-library modules do not cause a refusal.
- **Reproducibility boundary:** the fingerprint authenticates source files on disk at ledger initialization, not live Python code objects. Running with monkey patches, runtime function replacement, custom import hooks, module eviction/replacement in `sys.modules`, or runtime source editing is unsupported; do not rely on the replay integrity guarantee in those conditions. A module imported and then removed before the next bar boundary may not be detected.
- The runtime no longer re-reads/hash source files for each bar, avoiding Rev.2.4's per-bar source-I/O regression. It does not promise a specific benchmark speed on every host.
- Schema version **7**. Use a new database, preserve all earlier evidence.
- New regression tests cover cross-launch resume in both directions, edits to launcher-only helpers, engine helper edits, late imports, and source hash call counts.

**Scope:** offline replay only. This release has no broker integrations, Alpaca paper order submission, or trained learning engine.


## Rev.3.1 broker safety update

See `REV3_1_REVIEW.md` for complete corrective scope, shared broker conformance, test evidence, remaining gaps, and the read-only Alpaca boundary. **Do not treat scripted broker data as live market or broker evidence.**


## Rev.3.2 broker snapshot hardening

Read-only `reconcile_snapshot()` compares independent expected holdings and optional cash against broker account and positions. It **does not** scan account-wide FILL history or report an `activity_count`. Consequently its operation does not depend on lifetime fill count. The account and position reads are **not atomic**; use a quiescent paper account and do not interpret a mismatch during concurrent broker changes as a definitive attribution. Order-specific fills remain independently checked using `order_id` by `reconcile_order_fills()`. This snapshot is **not** full broker financial reconciliation (fees, cash transfers, settlement and corporate actions remain outside its scope). No Alpaca write endpoints were added. See `REV3_2_REVIEW.md`.

## Rev.4.1 — read-only market-data foundation

Rev.4.1 adds authenticated GET-only historical U.S. equity bars through Alpaca's
`/v2/stocks/{symbol}/bars` API, explicit feed and adjustment parameters, safe
pagination until an explicit completion token, exact decimal parsing,
strict OHLC validation and RFC3339 timestamp checks (Alpaca nanosecond strings
are accepted). It adds a read-only quote freshness validator and a double-read
broker-state consistency check. Neither the replay engine nor order submission
has been changed. **Rev.4.1 is not the full Rev.4 milestone.**

For an explicitly permissioned, credentialed **read-only** check from your own
machine (do not paste credentials or account identifiers into chat):

```bash
python3 -m broker.market_inspect --symbol SPY \
  --start 2026-11-10T14:30:00Z --end 2026-11-10T16:00:00Z \
  --timeframe 1Min --feed iex
```

`--quote-max-age-seconds 60` optionally checks the latest quote's freshness;
it can correctly refuse outside market hours. No bars are synthesized, and an
empty bar interval is reported as zero bars. The market inspection command only
reports bar metadata rather than exporting unverified data or executing trades.

Run `python3 -m unittest discover -s tests -v` to verify both the frozen
baseline and Rev.4.1. Live Alpaca responses, entitlements, response shapes,
quote freshness and historical completeness are **not yet verified** in this
package. Tests are deterministic scripted responses, not broker evidence.

The double-read check in `broker.state_validation.verified_broker_state` can
reject changes between reads, but matching reads do not prove atomicity or
establish fee/settlement reconciliation. The prior `broker.inspect` remains
available for direct account inspection. No execution permission is granted.

## Rev.4.2 — quote-quality refusal classifications (read-only)

Rev.4.2 adds explicit, stable `QuoteQualityError.code` classifications to the
Alpaca paper stock quote read path and the freshness validator. A real IEX
observation from 2026-11-17 had `bp=335.01`, `ap=0`, `bs=40`, `as=0`, and a
21:00:05 UTC timestamp. This is **not** a tradable two-sided bid/ask quote.
The adapter now refuses it with `INCOMPLETE_QUOTE` rather than a generic
`Invalid broker quote`. That user-provided observation is integration evidence,
not a replay test result or a filled order.

Stable refusal codes:

- `INCOMPLETE_QUOTE`: at least one missing or zero price side;
- `MALFORMED_QUOTE`: unexpected numeric types, negative/non-finite prices,
  missing/malformed quote object, or invalid timestamp;
- `CROSSED_QUOTE`: bid price greater than ask price;
- `STALE_QUOTE`: otherwise valid quote older than the caller's permitted age;
- `FUTURE_DATED_QUOTE`: otherwise valid quote too far ahead of the caller's clock.

Validation order is intentionally structural first, temporal second: a stale,
one-sided quote is recorded as incomplete instead of misleadingly treated as
merely stale. The CLI exits with status 2 and a sanitized code on refusal,
without logging raw broker responses or credentials. These messages are **not**
a persistent event ledger: durable market-data evidence is a future milestone.
Zero ask must **never** be replaced with the last trade, a guessed spread, or
synthetic liquidity. A successful historical-bar fetch does not mean the latest
quote is executable. Unverified quotes cannot be used to authorize trading.

Use a separately permissioned read-only quote inspection during RTH:

```bash
python3 -m broker.market_inspect --symbol AAPL \
  --start 2026-11-13T14:30:00Z --end 2026-11-13T21:00:00Z \
  --feed iex --quote-max-age-seconds 120
```

All production Alpaca HTTP operations remain GET-only; submission and
cancellation remain explicitly disabled. The Rev.2 replay baseline and Rev.3
broker reconciliation code are unchanged. Rev.4.2 test fixtures exercise real
observed response *shapes* and adversarial inputs using injected transports.
They are not evidence of new live authenticated verification on this revision.


## Rev.4.3 — Market data integrity hardening (read-only)

See `REV4_3_REVIEW.md` for the full scope and review checklist. Historical single-symbol Alpaca stock bars use an inclusive end timestamp, with nanosecond-safe sequence comparisons. Both null and empty-array bar collections represent no observations; missing bar fields are errors. Page sizes 1–10000 can be requested via `--page-size`.

The stable broker-state verifier compares identity, status, cash, and symbol quantities across two account reads. Valuations are validated separately and may vary between reads. No account snapshot is atomic or proof of cleared in-flight orders.

Stock quotes preserve bid/ask sizes. `get_verified_quote` checks two-sided structure and freshness only; it **does not** authorize execution. A separate `validate_execution_quote` requires an explicitly chosen maximum spread (bps) and minimum displayed size on both sides. These are caller-defined risk parameters, not discovered optimal settings. One-sided, stale, crossed, excessively wide, or under-sized quotes cannot pass the corresponding gate. `QuoteQualityError` is not a transport-outage exception.

The optional `--clock-max-skew-seconds N` checks local time against the Alpaca broker clock and fails closed when the clocks disagree. With `--quote-max-age-seconds`, a quality refusal produces historical-bar metadata with `overall_status: REFUSED` and exit status 2; the bar metadata must **not** be mistaken for a successful full inspection. Real Alpaca credentials and observed market responses are not bundled with this release.

## Rev.4.4 — Quote-size unit integrity (read-only)

Alpaca's stock quote `bs`/`as` numbers are stored **raw**, without assuming
shares or round lots. The documented representations differ, so **no feed is
unit-confirmed by default**. Without an explicit feed+symbol-scoped evidence
record, execution-eligibility validation refuses with
`QUOTE_SIZE_UNIT_UNVERIFIED`; basic quote and historical-bar inspection still
work. **Passing an operator-provided evidence record is an attestation, not
independent proof of Alpaca's semantics.** No orders can be submitted.

Use `--required-bid-shares` and `--required-ask-shares` (always **shares**),
`--max-spread-bps`, `--quote-max-age-seconds`, and optionally
`--quote-size-evidence-json`. The former ambiguous `--required-bid-size` and
`--required-ask-size` options are intentionally removed. The evidence JSON
must contain **exactly** `feed`, `symbol`, `unit`, `verified_at`, `verified_by`,
`source_reference`, and `shares_per_unit`. Feed must be `iex`, `sip`, or
`delayed_sip`; unit must be `SHARES` or `ROUND_LOTS`. For `SHARES`, use JSON
`null` for `shares_per_unit`. For `ROUND_LOTS`, the operator must provide the
independently established **symbol-specific** positive Decimal number of shares
per reported size unit (as a JSON string to preserve precision). The timestamp
must be RFC3339, must not be in the future at evaluation, and the record must
match the inspected feed and symbol exactly. Evidence has no automatic expiry
or authoritative verification; operators must revalidate when feed semantics,
security lot sizes, or vendor policies change. Restrict access to records.

For read-only diagnostics without any attestation:

```bash
python3 -m broker.market_inspect --symbol AAPL \
  --start 2026-11-13T14:30:00Z --end 2026-11-13T21:00:00Z \
  --feed iex --quote-max-age-seconds 120 \
  --required-bid-shares 10 --required-ask-shares 10 \
  --max-spread-bps 20
```

For a structurally valid quote this **must refuse** with
`QUOTE_SIZE_UNIT_UNVERIFIED`, unless an independently supported operator
attestation is supplied. The CLI labels passing records `OPERATOR_ATTESTED`,
never `BROKER_VERIFIED`. This feature does not certify a source by checking
text supplied by the operator. Follow `REV4_4_REVIEW.md` for qualification
and adversarial review. Tests only use synthetic unit assumptions; no
live feed's unit has been confirmed in this package.

### Rev.4.5 — Quote-size evidence lifecycle (read-only)

Execution-size eligibility requires an operator-attested JSON evidence file with all
of `feed`, `symbol`, `unit`, `verified_at`, **`valid_until`**, `verified_by`,
`source_reference`, and `shares_per_unit` (null for `SHARES`). Timestamps must
be RFC3339 with an explicit offset. Validity is `[verified_at, valid_until)`;
it may span at most 30 days. Unknown or expired evidence cannot qualify a quote.
Evidence is parsed and validated **before** the first broker request. A file
with invalid JSON, missing fields, stale expiry, invalid factors, or a
feed/symbol mismatch causes a controlled refusal without network activity.

For `ROUND_LOTS`, expiry must not exceed the **first weekday of May/November
at 00:00 UTC**. This is the conservative review cutoff for the regulatory
first-business-day reassignment: the first weekday in these months is not a
regular US stock-market holiday. An attestation made on May 1/November 1 when
that falls on a weekend belongs to the *previous* lot-size period and must
expire no later than the following Monday boundary. UTC midnight is deliberately
earlier than US market opening. The helper computes this boundary, not an
exchange-calendar or security-specific lot-size attestation. A separate source
is still required to qualify the unit and the lot multiplier.
The operator must independently verify current feed-specific API units and
security-specific lot sizes; expiration alone establishes **neither**.

Malformed or zero-size quote fields are refused before unit-evidence
availability is checked, preserving the quote-content failure reason. All
eligibility checks remain non-authorizing and no Alpaca brokerage writes exist.
These settings require a new unit evidence file for Rev.4.5; Rev.4.4 files
without `valid_until` are deliberately rejected.

### Rev.4.6 — First-business-day lot-size boundary (read-only)

`ROUND_LOTS` evidence uses the first weekday of May and November (UTC midnight)
as a conservative semiannual review cutoff, rather than assuming the first
calendar day is a reset. Evidence verified over the preceding weekend cannot
remain valid across the Monday rollover. An expiry exactly at the cutoff is
permitted structurally but becomes unusable at the expiry instant; one
nanosecond beyond the cutoff is rejected. `SHARES` evidence is unchanged.
No feed-size semantics or stock-specific multiplier is certified by this change.
See `REV4_6_REVIEW.md` for review scenarios.

## Rev.5.1 — Durable order-intent foundation (broker writes still disabled)

See [REV5_1_REVIEW.md](REV5_1_REVIEW.md). The isolated `order_control/journal.py`
adds persistent idempotent local intents, an exclusive journal lock, explicit
uncertain-outcome recording and read-only broker-order/fill observation.
`PREPARED` is **not** permission to send an order. No broker POST/DELETE methods
are added, and no actual paper orders are placed by this revision. The new
package is deliberately outside the Rev.2 replay fingerprinted runtime packages
so previous offline replay databases remain compatible.


## Rev.5.1.1 journal hardening

See `REV5_1_1_REVIEW.md`. Journal schema v2 generates scoped client IDs; it intentionally refuses older journals and foreign order IDs. Alpaca remains read-only. Broker order submission, successor-order replacement resolution and allocation/risk reserves are not yet implemented.

## Rev.5.2.1 — Read-only broker/order continuity

`order_control.recovery.assess_broker_continuity()` checks that broker-visible
orders with this journal's client-ID prefix are represented by matching local
intents. `IntentJournal.mark_dispatch_pending()` writes a durable, non-withdrawable
pre-dispatch uncertainty marker only after that scan, but neither it nor the
continuity report can authorize order submission. The Alpaca adapter remains
GET-only. Execution-journal schema 3 deliberately refuses Rev.5.1.1 databases;
keep those databases as audit evidence. See `REV5_2_1_REVIEW.md` for limits.


## Rev.5.2.1.1 read-only continuity hardening

See `REV5_2_1_1_REVIEW.md`. Journal schema 4 requires a new journal for this prototype; do not recreate/restore any journal that could have submitted orders. `withdraw` now requires a broker argument for a fresh read-only existence lookup. The bounded time-window scan is restricted to journal-created history and cannot guarantee Alpaca retention or absence of delayed/omitted orders. No POST/DELETE order capability is enabled.


## Rev.5.2.1.2 broker discovery

See `REV5_2_1_2_REVIEW.md`. New order journals use schema 5; old journals are deliberately refused. Discovery and checkpoints are read-only safeguards, not permission to place orders. Live Alpaca market-data and order-history qualification remains outstanding.

## Rev.5.2.1.3 read-only broker-clock and catch-up recovery

See `REV5_2_1_3_REVIEW.md`. Journal schema 6 requires a new execution-journal database; preserve schema-5 journals as audit evidence. Broker Eastern time offsets and whole-second checkpoint strings are handled consistently. An operator may call `journal.catch_up_continuity(broker, max_window_seconds=600)` repeatedly to advance verified history in bounded chunks, without changing intent trading status or submitting any order. Catch-up is not a guarantee of complete broker retention or a grant of dispatch permission. Real paper-account qualification remains outstanding.

## Rev.5.2.1.4 — Unresolved order continuity and operational checkpoints

See `REV5_2_1_4_REVIEW.md`. Execution-journal schema **7** refuses earlier
execution journals; preserve earlier files as audit evidence. Every continuity
assessment now looks up each `DISPATCH_PENDING` / `OUTCOME_UNKNOWN` intent by
client ID even if the checkpoint is later than its submission window. A not-found
response never resolves uncertainty. Catch-up checkpoint events are scoped to
the journal rather than an arbitrary order. `catch_up_continuity` reports
`ADVANCED` or `CAUGHT_UP`; actual integrity failures continue to refuse.
The Alpaca adapter remains strictly read-only. Neither marker nor continuity
report grants submission permission.

## Rev.5.2.2 exposure research increment (read-only)

See `REV5_2_2_REVIEW.md`. The new exposure report and durable operator-review
annotations **do not** implement final buying-power reservations, replacement
resolution, execution authorization, or broker writes. Any unknown outcome is
still a potential full original share commitment. Market BUY costs are unbounded
by the current market-order contract; a quote is not a guaranteed fill price.


## Rev.5.2.2.1 exposure clarification

See `REV5_2_2_1_REVIEW.md`. Any unresolved replacement makes the share commitment for its symbol **unbounded/unquantified**; finite share lists omit that symbol rather than claim the predecessor quantity is a cap. `prepared_client_ids` shows which local-only PREPARED intents are included conservatively. Negative broker cash is permitted as a finite signed balance but is flagged, and buying power remains independently validated. These reports never authorize an order.
