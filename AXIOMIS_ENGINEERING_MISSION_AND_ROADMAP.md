# Axiomis — Engineering Mission, Current Evidence and Codex Roadmap

**Version:** 2026-12-01 handoff  
**Purpose:** Explain what Axiomis should become, which components exist in the supplied archives, what remains unproven, and the engineering sequence for Codex on the HP ProBook.  
**Mandatory policy:** Read and obey root `AGENTS.md` first.

## Executive mission

**Axiomis is intended to become a robust, independent, evidence-first algorithmic trading platform**, capable of processing authenticated market data, interpreting market regimes and opportunity signals, generating explainable strategy proposals, enforcing deterministic portfolio/risk/integrity controls, and — only after demonstrated broker conformance and user approval — executing and reconciling brokerage orders safely. Research must determine whether any strategy has persistent positive economic value after realistic execution costs and tail risk, not merely optimize a historical backtest.

The desired end state is a platform that can operate under supervision with resilient monitoring, independent accounting and recoverable execution. It must know **when not to trade**. AI models may eventually propose/rank opportunities or research features; they must never be the final authority over capital reservations, order dispatch, account reconciliation or emergency stops. Initially target **US equities/ETFs and Alpaca paper/read-only integration**; other brokers/assets require separate designs, contractual conformance and authorization. Do not silently treat Axiomis as TradePulse, Ecosystem or Volatility Ghost; they are different projects.

Axiomis is **not yet a production trader**. There is no validated profitable edge, no permitted paper-order submission and no live go decision in the supplied state. This handoff authorizes architecture, audits, research and protected engineering, **not actual order sending**.

## 1. Desired complete system capabilities

### A. Data and provenance
- Broker-authenticated quotes/bars/trades with feed provenance, timestamps, quality, stale/outlier handling, exchange time/calendars, rate-limit management and bounded recovery.
- Point-in-time, immutable, gap-aware research datasets and reproducible replay; clear distinction between historical, replay, deterministic simulator, sandbox, paper and live evidence.
- Exact market/venue precision, asset IDs, trading sessions including half-days, and UTC versus local-time semantics.

### B. Research and strategy intelligence
- Pluggable, explainable signal generators; existing momentum/relative-volume/reflexivity baseline remains a benchmark rather than assumed alpha.
- Offline regime/context research, signal discrimination, cost-aware evaluation, multiple untouched out-of-sample cohorts, drift monitoring and champion/challenger evidence.
- Optional future AI ranking/regime interpretation only when validated; no self-learning live changes, fabricated datasets or model authority over risk.
- Robust reporting: trade expectancy, cost decomposition, turnover, exposure, hit rate, trade duration, drawdown, tail/gap losses, attribution by strategy/symbol/regime and statistical uncertainty.

### C. Risk and capital controls
- Deterministic pre-trade final gate, exposure/concentration/drawdown limits, hard stop latch, non-overridable kill switch, position sizing and capital authority.
- Atomic durable reservation across the entire account and outstanding broker/journal obligations, including ambiguous submit and replacement chains.
- Account-wide real cash, equity, position, pending order, fee and P&L reconciliation; refuse on evidence gaps; no silent reopening after risk stops.
- Session and venue-specific eligibility, holiday/early-close clock authority, gap-risk policy and safe shutdown/restart.

### D. Broker execution, lifecycle and operations
- Broker-neutral port with Alpaca adapter and deterministic simulator, precise order state machine, authenticated read-only inspection and independently verified order semantics.
- Bounded-price execution design, client-order idempotency, partial fills, cancel/replace, delayed activities, pagination, outages, direct lookups and recovery from ambiguous acceptance.
- Durable append-only order journal and evidence-based state transitions/release; operator intervention that cannot invent terminality or clear exposure.
- Explicit separated runtime modes: research and read-only by default, then specifically authorized limited paper, eventually separately authorized capped live.
- Clear operator CLI and eventually monitoring/dashboard for starts/stops, account and risk status, alerts, reconciliation, runbooks and audit exports. UI never bypasses gates.

### E. Financial and security evidence
- Exact `Decimal` accounting and conservation invariants end-to-end; no fabricated broker balances/fills or unknown fees.
- Protected audit trail: independent provenance, external checkpoint/restore fencing, monotonic identity, idempotency, secrets hygiene, signed or protected checkpoints where justified.
- Adversarial tests, full-regression runs, independent code audits, reproducible artifacts, safety cases and staged deployment controls.

## 2. Grounded baseline: as seen in supplied archives

The following is **archive-based**, not an assertion about today's HP checkout. Codex must inventory the local repository before touching code.

| Workstream | Last supplied artifact | Established scope and constraints |
|---|---|---|
| Offline replay | Rev.2.5 runtime carried forward | Deterministic long-only, single-position historical CSV replay; SQLite exact accounting/provenance, conservative drawdown stop, next-observation modeled fills; `OFFLINE_REPLAY_ONLY` |
| Broker/order control | `axiomis-rev5.2.2.3-chain-evidence-review.zip` | Broker port, read-only Alpaca paper adapter, simulator and order-control evidence/report modules; replacement-chain assessment is deliberately incomplete; paper submission NOT authorized |
| Exit comparison | Research R1.2 | Independently reviewed parity and exit policy comparisons; no positive strategy edge proven |
| Drawdown diagnostics | Research R2 | Independently approved per-observation exact Decimal maximum drawdown comparisons |
| Entry diagnostics | Research R3 | Fixed-horizon net returns from actual replay BUY fills; cost-adjusted entry outcomes largely negative |
| Matched controls | Research R4.1 | New York local-time matching fix independently reviewed for regular-session US equities; extended-hours and DST elapsed-time edge still scoped |
| Session counterfactual | `axiomis-session-boundary-research-R5-review.zip` | Complete re-simulation of late-entry suppression (15:30 NY) and forced same-session flatting (15:50 NY); **independent review pending**; full-day sessions only |

### Important outcomes already observed (not extrapolated)

- Exploratory five-dataset R2 exit research: alternatives often beat the existing losing exit baseline, but **none demonstrated positive aggregate final-equity change after costs**, and neither satisfied the strict per-dataset drawdown requirement.
- Subsequent validation on IWM July, XLF June, DIA July and AMD June 2026 also gave negative baseline returns; all four offline runs ended `ACTIVE` and flat in supplied terminal logs.
- **AMD June 2026:** 53 closed simulated trades / 106 fills, net realized P&L `-4076.997146101466867475`. Independent replay-parity-backed forensic diagnostic attributed `-174.67915288495` to gross close-to-close price movement, `1300.772635292313475` to modeled slippage and `2601.545357924203392475` to recorded fees. These sum exactly to the net loss, but the forensic script was not presented as independently approved code.
- AMD exit count: 49 trend-exhaustion, 2 stop-loss and 2 take-profit. Late/overnight risk analysis counted 5 overnight trades with aggregate net loss `-361.389885344350816800`; one overnight gap-related stop trade lost approximately $1,678.53. No production session policy has been qualified from this sample.
- R3/R4.1 returned some positive **relative matched-control** differences in select horizons, but negative cost-adjusted entry means across the tested validation datasets. DIA matching had insufficient eligible cases at 20/30 bars; `null` means no estimate, not zero.
- The strategy's assumed round-trip friction is about 30 basis points (default 10 bps fees + 5 bps slippage each side). This is a **model assumption**, not independently proven executable costs.

## 3. Known unfinished broker-safety work — highest authority blockers

The Rev.5.2.2.3 source review expressly identifies the following incomplete capabilities:

1. **Order lifecycle finality.** Implement broker-neutral direct order-ID lookup and narrow successor evidence; demonstrate Alpaca status/replace semantics with actual response fixtures and authorized conformance. Whole-account list scans do not prove retention, atomicity or a missing order's nonexistence.
2. **Durable replacement chains and unique fill attribution.** Journal the full successor chain, validate history across restarts, handle activity lag and ensure no duplicate or invisible fills across account orders.
3. **Ambiguous acceptance handling.** `OUTCOME_UNKNOWN` and `REPLACED_REVIEW_REQUIRED` must remain non-releasable until explicit proof-backed operator resolution. A lookup `404` or absent history does not prove NOT_SENT.
4. **Capital reservation.** Complete atomic account-wide reservations including positions, working broker orders, pending journal intents, replacements, fees and worst-case prices. Read-only exposure summaries are not authority to dispatch.
5. **Order price bounding.** Design broker-conformant limit prices and real dollar caps; market orders with unbounded execution price cannot be used as a finite guaranteed reservation.
6. **Tamper/rollback resistance.** External rollback anchor, protected evidence, single-writer/concurrency correctness and crash/restore fencing.
7. **Live-paper qualification.** Venue-specific retention, lag, status mapping, filters, precision, fee and quote-size units, calendars and rate limits verified on the allowed broker endpoint.

**Current default remains zero permission to submit paper or live orders**. Even a fully green simulated conformance suite is not permission.

## 4. Phased engineering plan for Codex

### Stage 0 — HP checkout discovery and integrity baseline

**Deliverables:** worktree/branch inventory, exact source versions, dependency/security inventory, module map, data flow and command map, clean test baseline, manifest verification, financial invariant matrix, open-risk register and detailed list of missing code. Identify whether R5 research and Rev.5.2.2.3 order-control code are present in a single checkout or only separate archives. Do not combine snapshots without a reviewed integration plan.

**Acceptance:** Test results and repository facts reproducible, no unapproved writes or broker calls. Exact file/line proof for defects; discrepancies between archives and local code enumerated. Freeze known-good baseline and preserve existing user changes.

### Stage 1 — Research validity and session-risk evidence

**Deliverables:** Independent forensic review of R5, verify no fictitious close fills, incorporate an authoritative exchange calendar (including early closes) before any broader session-policy conclusion; add UTC-based elapsed-gap logic before 24-hour/DST-fold datasets. Document data feeds, missing-minute handling and matched-control selection effects. Research realistic cost scenarios using actual paper quote/fee evidence when allowed, with no recalibration of past holdouts.

**Acceptance:** Full replay parity, all previous tests and new adversarial regressions; predeclared untouched validation; no hidden changes to source/fill model; research remains non-order-sending. No strategy promotion from the already inspected AMD/IWM/XLF/DIA data.

### Stage 2 — Order lifecycle, finality and recovery (READ-ONLY)

**Deliverables:** Direct ID lookup in broker port and all conformant implementations, narrow status/activity retrieval, complete replacement-chain persistence, unique order/fill identity and robust account-wide discovery. Exact state transitions for ambiguous submissions, replacement, outages, delayed activities, paging and restart. Evidence-backed operator actions that refuse unjustified release.

**Acceptance:** Deterministic fault matrix, saved/reopened journal parity, reconciliation and idempotency proofs, broker-fixture conformance and independent review. Every `UNKNOWN` path remains blocked absent demonstrated resolution.

### Stage 3 — Capital and dispatch authority (still disabled)

**Deliverables:** Atomic durable account-wide exposure/capital reservation; worst-case priced limit orders; fee liability accounting; concurrency fencing; protected rollback anchor; independent risk/integrity/market-clock barriers; hard default-deny dispatcher. Assemble operational risk runbooks.

**Acceptance:** Complete financial conservation across crash and retry; zero over-commit in concurrency tests, no bypass on missing feeds/broker outages, no duplicate orders after ambiguous outcomes, no unproven reservation release. Independent reviewer sign-off; dispatch code must remain disabled until further authorization.

### Stage 4 — Permissioned Alpaca paper qualification

**Prerequisites:** stages 0–3 independently approved, specific owner permission for paper writes, isolated paper credentials and account, explicit position/cash/order limits, no concurrent trader on account, configured stop/rollback runbook.

**Deliverables:** Authenticated endpoint conformance and limited real-paper experiments covering submit/cancel/replace, partial fills, activity delay, terminal-state proof, order/position reconciliation, session behavior, rate limits, fee attribution, drift monitoring and recovery. Every experiment must state its scope and genuine origin.

**Acceptance:** Broker-account proof, no unresolved unknowns, no mismatched cash/fills, safe repeated restarts and exact reconciliation. Paper order testing is **not** evidence of a positive trading strategy.

### Stage 5 — Demonstrate risk-adjusted strategy edge in sustained paper

**Deliverables:** pre-registered research/forward-paper trials, independent holdout sets, realistic spread/slippage/costs, trade-level and portfolio-level performance with confidence uncertainty and risk budgets, performance drift alarms, operational availability evidence. Strategy candidates accepted only if net performance and tail risk meet documented thresholds.

**Acceptance:** Independent statistical/economic and security audit; sustained stability. If edge is absent, system remains research/paper only, regardless of engineering completion.

### Stage 6 — Separate controlled live decision

**Only by explicit owner authorization.** Require formal go/no-go, trading permissions, capital caps, final independent audits, emergency kill/reconciliation, immutable operational logs, security review, staged rollout and rollback plan. No claim that the system can autonomously run 24/7 until both trading and operational evidence establish that capability.

## 5. Coding and system architecture guidance

Preserve the existing domain separation where it fits: `data/` ingestion/features, `intelligence/` market state/reflexivity, `agents/` strategy proposals, `risk/` limits/exits, `execution/` replay execution, `core/` configuration/ledger and provenance, `broker/` external venue boundary, `order_control/` intents/recovery/exposure/replacements, `research/` audited offline experiments, `tests/` deterministic and conformance checks.

Keep the **final decision boundary deterministic**: strategy -> validated signal -> pre-trade risk/capital/integrity checks -> dispatch authorization -> broker response/evidence journal -> partial-fill/order monitoring -> settlement/reconciliation -> account/portfolio state. Any missing evidence must block advancement rather than synthesize terminality.

Do not introduce a generic framework at the expense of proven semantics, and do not change the replay source fingerprint while silently reusing old baselines. New experiments require immutable input/config/source hashes, labeled provenance and new output/DB identities.

## 6. Acceptance evidence packet for every revision

Supply: scope/non-goals; source control commit/branch; changed-file list; code paths and exact line numbers; defect reproduction; tests run (including skipped/fail counts); invariant trace; deterministic scenario/restart evidence; data/fixture origin; SHA-256 manifest; external-dependency and permission inventory; current NO-GO items; independent reviewer decisions. Financial assertions must trace to real source data or explicitly identified deterministic simulator fixtures.

Independent reviewer should verify code and behavior rather than accepting documentation claims. A passing suite does not erase uncovered edge cases or authorize broker writes.

## 7. Paste this prompt into Codex on the HP

> You are engineering **Axiomis**. Read the repository-root `AGENTS.md` and `AXIOMIS_ENGINEERING_MISSION_AND_ROADMAP.md` as mandatory constraints. Start with **Stage 0 only**: inspect my actual HP checkout, identify Git branches/worktrees and dirty files, verify test commands and artifacts, reconcile the replay/research and broker/order-control tracks, and produce a forensic state inventory with exact code-path evidence and a dependency-ordered engineering plan. Do **not** assume archived review claims equal the current checkout. Do **not** enable or send Alpaca paper/live orders, modify credentials, delete data, reset ledgers, or weaken risk gates. No placeholders, stubs, superficial patches, invented market data or invented evidence. Propose the smallest complete, testable Stage 1 or Stage 2 increment only after documenting Stage 0, and give me an explicit GO/NO-GO assessment. Preserve current work and source fingerprints.

## 8. Installing these files on the HP

Copy both files to **the actual Axiomis repository root**, not every archived research copy. If an `AGENTS.md` already exists, compare and merge intentionally rather than overwriting it.

```bash
# From the directory containing both downloaded .md files:
cp AGENTS.md AXIOMIS_ENGINEERING_MISSION_AND_ROADMAP.md ~/axiomis/
cd ~/axiomis
ls -lh AGENTS.md AXIOMIS_ENGINEERING_MISSION_AND_ROADMAP.md
```

If the HP working repository is named or located differently, substitute that actual root. If using a research-only worktree for a task, put a reviewed copy of the policy at that root too. Run Codex **inside the real project root**, with no broker-order permission.

**End-state statement:** Axiomis succeeds when its research shows a reproducible after-cost advantage and its independent broker/accounting/risk controls are verified across failures, and the owner explicitly approves the relevant paper/live stage. Until then, its value is its verifiable research and safe engineering, not claims of automated profit.
