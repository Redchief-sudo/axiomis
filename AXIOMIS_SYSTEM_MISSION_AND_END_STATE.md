# AXIOMIS — SYSTEM MISSION AND END STATE

**Project:** Axiomis\
**Document status:** Target-state requirements; not a statement of completed functionality\
**Issued:** 2026-12-08\
**Authority:** Read with repository-root `AGENTS.md` and [Engineering roadmap and acceptance gates](AXIOMIS_ENGINEERING_ROADMAP_AND_ACCEPTANCE_GATES.md). More restrictive safety controls prevail.\
**Source:** Separated and expanded from `AXIOMIS_ENGINEERING_MISSION_AND_ROADMAP.md` (2026-12-01 handoff), preserving its intended mission and operational restrictions.

## 1. Mission

Axiomis shall become an **independent, evidence-first quantitative trading research and, eventually, controlled execution platform**. It must acquire authentic, provenance-tracked market observations; study regimes, momentum, relative volume and reflexivity; generate explainable strategy proposals; reject weak or unverified trading hypotheses; and, only following explicit authorization and independent qualification, submit, monitor, reconcile and recover brokerage orders within deterministic capital and safety limits.

**Success has two separate requirements:**

1. **Engineering validity:** Reproducible research, correct financial accounting, broker-faithful order state, independently verifiable risk and evidence, recoverability across failure, and secure operations.
2. **Economic validity:** A repeatable, out-of-sample **net-of-costs** advantage under realistic liquidity, spread, slippage, fees, latency and tail-risk assumptions, supported by sustained forward evidence. A passing backtest, positive comparison against a losing baseline or functioning execution engine is not proof of economic advantage.

If the economic requirement is not met, Axiomis remains a research/diagnostic platform or carefully scoped paper experiment; it must **not** become an autonomous live trader simply because engineering milestones are finished.

## 2. Trading scope and boundaries

| Dimension | Intended end state | Current authorization boundary |
|---|---|---|
| Initial instruments | U.S. listed equities and ETFs, subject to verified instrument/session/quantity contracts | Historical replay, read-only diagnostics and deterministic simulator tests |
| Initial broker | Alpaca via an explicitly verified broker-neutral adapter | Alpaca paper read-only (`GET`) inspection; no authorized order submission |
| Additional brokers or markets | Separately designed, conformant and explicitly approved; **not** assumed part of the present scope | No implied authorization for crypto, forex, futures, options, margin, shorting or leverage |
| Strategy styles | Evidence-qualified momentum, relative-volume, reflexivity and regime-sensitive strategies; others only after an independent research case | Existing momentum/reflexivity logic is a heuristic baseline, not proven alpha |
| Operating mode | Supervised, fail-safe operation with strong monitoring, safe stops and audited recovery | Research and inspection first; paper and live require separate explicit GO decisions |

Axiomis is **not** a renamed copy of TradePulse AI, Ecosystem/Nexis or Volatility Ghost. It owns its research claims, strategy qualification, broker control and accounting. Any later Silvereyes-wide integration may share *advisory* intelligence and independently verified read-only status, never silently surrender local execution authority or journals.

## 3. What the finished system must actually do

### 3.1 Market-data intelligence and provenance

- Ingest authenticated bars, quotes, trades and supported reference data, with source/feed identity, timestamps, acquisition and coverage metadata, market-session authority, freshness and quality flags.
- Refuse or quarantine stale, duplicated, out-of-order, gapped, malformed or otherwise untrustworthy observations as appropriate; do not synthesize real observations to hide gaps.
- Maintain point-in-time research datasets with immutable input/configuration/source identity and exact time semantics (UTC elapsed time; New York exchange-local session rules, holidays and half-days).
- Support deterministic, byte-comparable replay where the agreed contract requires it, including interruption/resume and source-fingerprint verification.

### 3.2 Strategy research and decision intelligence

- Treat current momentum, relative-volume and reflexivity research as a **baseline to test**, not presumed profitable intelligence.
- Support explainable, interchangeable strategy proposals and market-regime assessments. Each proposal records its inputs, model/version, timestamps, confidence or uncertainty and invalidation conditions.
- Evaluate hypotheses through frozen training/validation/test boundaries, controls against look-ahead and leakage, negative controls, walk-forward and untouched out-of-sample cohorts, cost sensitivity and regime robustness.
- Measure expectancy, net return, drawdown, tail/gap loss, exposure, turnover, execution cost and attribution by strategy, symbol and regime, with uncertainty and limitations reported.
- Promote a champion over a challenger only on predeclared statistical **and** economic criteria after independent review. AI may eventually propose or rank ideas; **AI never authorizes capital, dispatch, release or override of stops**.
- Keep adaptive learning and retraining offline until a reviewed, explicitly approved promotion path exists. No live self-modifying strategy policy.

### 3.3 Deterministic risk and capital authority

- Enforce independently authoritative pre-trade eligibility: broker/account state, calendar and session, data freshness, symbol/instrument rules, concentration, exposure, maximum loss, drawdown, sized worst-case cash commitment and unresolved liabilities.
- Maintain **atomic, durable, account-wide** reservations covering inventory, every working order, pending intent, partial fill, replacement chain, uncertain submission and fee liability, including when processes race or restart.
- Bound buy commitments with broker-conformant executable order-price limits. A market quote or unbounded market order cannot justify a finite guaranteed cash reservation.
- Implement hard stop latches, kill switches, controlled operator review and safe shutdown; no UI, model, config convenience flag or disconnected control plane may bypass local safety.
- Treat a 404, timeout, missing activity, canceled label, balance equality, or a favorable second snapshot as **insufficient** evidence to erase an unresolved obligation.

### 3.4 Broker execution, evidence and recovery

- Provide a broker-neutral contract with adapter-specific conformance for order IDs, instrument rules, precision, clock, lifecycle state, statuses, pagination, replacement chains, partial fills, activity delays, retention and rate limits.
- Use an append-only, integrity-checked order-intent journal with stable idempotency identity, single-writer/lease controls and restore fencing; distinguish prepared, dispatched, acknowledged, uncertain, replaced, filled, terminal and reviewed obligations correctly.
- Preserve exact fill-to-order attribution and known predecessor/successor relationships across restart. Contradictions, gaps or ambiguous outcomes remain blocked until authenticated evidence establishes safe resolution.
- Reconcile actual broker account cash, positions, activities, orders, realized/unrealized P&L and fees without invented fills, funds, liabilities or terminality.
- Make operator recovery observable and evidence-bound. An operator acknowledgment is not a substitute for a missing order history or accounting proof.
- Separate `REPLAY`, `RESEARCH`, `SIMULATOR`, `READ_ONLY_PAPER`, `AUTHORIZED_PAPER` and `AUTHORIZED_LIVE` through default-deny capabilities, not just an environment variable.

### 3.5 Operations, security and independent evidence

- Offer an operator CLI and, if justified, a monitoring interface for health, account and risk state, strategy qualification, alerts, reconciliation, freezes/stops, incident response and audit export.
- Protect credentials, support least-privilege API access and enforce isolation of private records and financial journals between hosts, branches and agents.
- Preserve immutable, attributable provenance, external rollback anchors, reproducible reports and protected evidence suitable for independent forensic verification.
- Demonstrate crash/restart, concurrent writers, connectivity loss, delayed broker evidence, clock skew, invalid data, malformed API responses, idempotent retry and deterministic shutdown behavior.
- Run only within demonstrated operational capacity; unattended operation must be justified by observed resiliency and monitoring evidence, not an aspirational “24/7” label.

## 4. Required end-to-end operating contract

A valid authorized trading lifecycle, once permission exists, follows:

`Authenticated market data → point-in-time features → explainable strategy proposal → research/qualification status → deterministic risk and capital gate → durable intent and reservation → guarded broker dispatch → authentic order/fill evidence → monitor/protect/reconcile → verified accounting and safe release → audit trail`.

At **every** transition, incomplete or contradictory evidence must contain the obligation rather than imply success or zero exposure. Protective measures must not be blocked by strategy-scoring preferences, while the same broker and integrity safety controls still apply.

## 5. Acceptance definition for the *finished* Axiomis

Axiomis is not complete merely because a program runs. A finished system must demonstrate all of the following:

1. Research data and replay are reproducible, provenance-preserving, leakage-aware and session-correct across applicable market calendars.
2. At least one strategy intended for promotion passes **predeclared** out-of-sample and sustained forward-paper economic/risk criteria net of measured and honestly modeled costs; unsuccessful strategies are rejected.
3. Broker adapter and lifecycle contracts are independently conformant, including ambiguous submit, cancel/replace, pagination, retention limits and delayed activities.
4. Account-wide capital and exposure conservation holds under retries, partial fills, crashes, multiple processes, interrupted restoration and unknown orders; reservations never release without proof.
5. Prices, quantities, fees, cash and P&L are exact or explicitly refused when unsupported, with no precision-related undercount.
6. Independent code auditors reproduce essential proofs from committed source and authentic or clearly labeled test evidence.
7. Default-deny operating modes, credentials, emergency stops, reconciliation, recovery runbooks and monitoring are independently verified.
8. Limited paper and live operating permissions have **separate recorded owner authorization** and separately satisfied gates. Successful paper testing never automatically permits live funds.
9. Live operations, if eventually approved, remain capped, supervised, auditable and revocable; profitability is never guaranteed.

## 6. Honest current-state boundary (2026-12-08)

The original 2026-12-01 handoff described deterministic historical replay, read-only Alpaca inspection, a broker-neutral port, simulator and incomplete broker/order-control evidence. Historical research supplied in that handoff showed **no verified positive net edge**, including negative cost-adjusted validation cohorts. These are historical evidence summaries, **not current trading-performance certifications**.

Subsequent development reports identify read-only G2 order-ID lookup and two remediation commits on `fix/g2-g3-financial-integrity`:

- `9820e23f00b5d87cc031c19dfc0d554687d33909` — reciprocal replacement-chain evidence correction.
- `93da2d2d68f6a022de0cf3d8163a247ea62608ba` — exact exposure diagnostic and journal quantity preservation correction.

The independent forensic review supplied by the project owner accepted G2-F02 and G3-F01 for the exact commits above. The [targeted review disposition](AXIOMIS_ENGINEERING_ROADMAP_AND_ACCEPTANCE_GATES.md#targeted-independent-forensic-acceptance) records the test evidence and scope. Broker finality, capital authority, and paper/live execution remain **NO-GO**. Re-inventory the actual working tree before using this snapshot as the basis of a new development task.

**Permanent interpretation:** This document defines *what to build*, not permission to trade, an engineering acceptance certificate, or evidence of profit. `AGENTS.md` and the companion acceptance-gate document remain binding.
