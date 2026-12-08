# AXIOMIS — ENGINEERING ROADMAP AND ACCEPTANCE GATES

**Project:** Axiomis\
**Document status:** Engineering plan, dependency map and mandatory evidence gates\
**Issued:** 2026-12-08\
**Authority:** Use with root `AGENTS.md` and [System mission and end state](AXIOMIS_SYSTEM_MISSION_AND_END_STATE.md); do not relax existing policy or owner-authorization requirements.\
**Provenance:** Separates the stages and acceptance rules in `AXIOMIS_ENGINEERING_MISSION_AND_ROADMAP.md` (2026-12-01), with explicit status annotations for the later reported G2/G3 correction branch.

## 1. Governing rules

- **Safety before feature delivery:** No placeholders, stubs, fake broker responses, ungrounded accounting, weakened tests, unsupported assumptions, or hidden fallbacks in production pathways.
- **No implicit promotion:** Completing a G2 or G3 code increment, passing deterministic simulation, or pushing a branch does not permit G4 paper probes or G5 live operations.
- **One authority per boundary:** Research/model code proposes; deterministic market, risk, capital, integrity and broker controls decide. No external system may bypass these controls.
- **Financial conservation:** Cash, quantity, prices, fills, fees, liabilities and realized P&L require precise provenance and exact arithmetic or explicit failure. Unknown outcomes remain obligations.
- **No destructive integration:** Preserve the current working trees, research snapshots, immutable evidence and source fingerprints. Do not combine separate research and broker tracks without a reviewed integration plan.
- **Independent acceptance:** Test outcomes reported by the implementing agent are evidence to reproduce, not proof that a milestone is independently approved.
- **Current scope:** Offline replay, research, read-only diagnostics and deterministic simulator tests. Paper and live orders remain **NO-GO**.

## 2. Relationship between stages and gates

The original handoff's **Stages 0–6** describe development activities. Repository `AGENTS.md` independently defines gates **G0–G5**. These are related but not identical numbering systems; do not silently equate them or claim approval in one because work occurred in another.

| Policy gate | Principal engineering work | Requirement before progressing |
|---|---|---|
| **G0 — Ground truth** | Stage 0 environment/source audit; reconcile replay, research, broker and order-control branches | Reproducible checkout inventory, clean baseline, accepted provenance and open findings |
| **G1 — Strategy evidence** | Stage 1 research/session validity and subsequent strategy qualification | Independently valid data, replay, OOS study, realistic costs; no false profit claim |
| **G2 — Broker/order finality** | Stage 2 read-only lifecycle, replacement, fill and ambiguity evidence | Verified state machines, durable attribution, restart/integrity fault matrix; unresolved cases contained |
| **G3 — Capital authority** | Stage 3 reservations, bounded prices, restore fencing and independent barriers | Complete account-wide conservation and concurrency/restore proofs; dispatch still disabled until approval |
| **G4 — Paper qualification** | Stage 4 explicitly authorized Alpaca paper probes and later sustained forward paper (Stage 5) | Separate scoped permission, genuine broker conformance, clean accounting, operational risk checks |
| **G5 — Live qualification** | Stage 5 positive economic/operational paper evidence + Stage 6 controlled live decision | Demonstrated after-cost edge, final independent reviews and separate explicit live GO |

A gate is **NO-GO** whenever any mandatory condition is missing, unverified, inconsistent or blocked by an unresolved high-severity financial-integrity defect.

## 3. Reproducible baseline and current known work

### Historical baseline from the 2026-12-01 handoff

- Rev.2.5: deterministic, long-only, single-position historical CSV/SQLite replay with modeled next-observation fills, accounting and restart parity; **offline replay only**.
- Broker/order-control Rev.5.2.2.3: read-only Alpaca paper adapter, broker-neutral contract, simulated conformance and journal/replacement/exposure diagnostics; replacement evidence incomplete.
- Research R1.2 exit comparison and R2 drawdown diagnostics reported approved; R3 entry-quality studies, R4.1 regular-session matching and R5 counterfactual work have separate scopes and outstanding limitations. R5 was not approved in the handoff.
- Research results reported negative net economics over the tested cohorts. No profitable alpha or paper/live authorization established.

### Development branch observed/reported on 2026-12-08

- `feat/g2-1-order-id-lookup` baseline `05313b31c8798922ec5b28641e1a313ff227ccc1`: broker-neutral GET-only order-ID inspection with shared validation.
- `fix/g2-g3-financial-integrity`, commit `9820e23f00b5d87cc031c19dfc0d554687d33909`: replacement history retains `replaces`/`replaced_by`, reciprocal checks, direct-lookups and durable observed predecessor assertions.
- Same branch, commit `93da2d2d68f6a022de0cf3d8163a247ea62608ba`: bounded exact Decimal exposure assessment across both trees, and improved root journal quantity serialization/reconciliation.
- Codex reported full root and nested suite passes on HP and Lenovo for both commits. The independent disposition below applies to the exact packaged revisions.
- Neither branch is proof of account-wide order finality, real Alpaca conformance, financially authorized capital reservations, paper dispatch or profitable strategy edge.

**Required action:** Discover the exact target checkout, status and HEAD before beginning any new task. Do not presume the research worktrees and current order-control branch are merged.

### Targeted independent forensic acceptance

The project owner supplied the independent forensic review summary on 2026-12-08. The reviewer reported verifying the source manifests, inspecting the corrected code, and running the suites against the extracted review ZIPs. The acceptance applies to these two corrections at these exact revisions.

| Finding and reviewed commit | Decision | Root passed | Nested passed | Review ZIP SHA-256 |
|---|---|---:|---:|---|
| G2-F02, `9820e23f00b5d87cc031c19dfc0d554687d33909` | **ACCEPTED** | 276 | 323 | `1d84655f2f1a06d2faa913c2a3bd9c00ece3521cad224db515acff0b27d7ac9b` |
| G3-F01, `93da2d2d68f6a022de0cf3d8163a247ea62608ba` | **ACCEPTED** | 283 | 329 | `cacf1db0b47444a5dac76090274c8f2a6f80a57f129d92f52a49b924dba65648` |

The reviewer used Python 3.13. Each full suite returned exit code 0. The focused replacement, direct order-ID lookup, and exposure regressions also passed. The reviewer reported SQLite connection `ResourceWarning` messages and found no additional confirmed blocker within the scope of these two fixes.

Broker finality, real Alpaca conformance, account-wide capital reservations, dispatch authority, and paper/live execution remain **NO-GO**. This decision qualifies the two corrections for preservation as accepted development increments. Any later read-only G2 work requires its own approved scope.

## 4. Dependency-ordered milestones and evidence

### Stage 0 / G0 — Ground truth and isolated development environments

**Deliver:** Inventory HP and Lenovo paths, branches, remote refs, worktree ownership, dirty files, interpreter/toolchains, tests, manifest checks, secrets boundaries, source fingerprints and dependency graph. Reconcile each research snapshot with the active order-control source rather than replacing either tree.

**Prove:** Reproducible test commands and outputs, exact SHA/manifest integrity, branch provenance, protected user changes, realistic coverage summary, documented external-account evidence gaps and source-level defect register. Remote SSH availability does not grant shared write ownership.

**Gate:** No uncontrolled merges, overwrites, broker writes or evidence resets. Any uncertain source lineage blocks promotion.

### Stage 1 / G1 — Research validity, market time and strategy evidence

**Deliver:** Independent R5 forensic review, genuine exchange calendar including early closes, correct UTC elapsed-gap handling across DST folds, source/feed quality and missing-bar policy, tagged immutable datasets and constrained, reproducible counterfactuals. Expand strategy validation with predeclared untouched OOS cohorts and realistic execution-cost sensitivity.

**Prove:** Replay/interrupt/resume parity; unaltered historical baselines; exact input/config/code hashes; negative controls, leakage checks, sample coverage, cost/tail-risk sensitivity and evidence-class labeling. Evaluate session thresholds (15:30/15:50 New York in historical R5) as **research hypotheses**, not automatic production settings.

**Gate:** No strategy promotion based solely on relative improvement against a losing comparator, overfit validation or past negative cohorts.

### Stage 2 / G2 — Order lifecycle, finality and recovery (READ-ONLY)

**Deliver:** Direct broker order-ID queries with independently validated identity, complete broker-visible order/fill discovery subject to documented retention limits, authenticated successor/predecessor links, unique fill attribution, stable idempotent intent journal and evidence-bound operator recovery. Treat `OUTCOME_UNKNOWN` and replacement-review states as nonreleasable.

**Prove:** Malformed/unknown statuses, 401/403/404, duplicate activities, contradictory order identities and links, missing reverse links, competing chains, cycles, partial fills, delayed activity, incomplete pagination, crash/restart and restored-backup gaps. Never derive `NOT_SENT` from 404 or release capacity from a terminal-looking label. Demonstrate all refused paths preserve journal and liabilities.

**Focused remediation review gates:**

- **G2-F02 (`9820e23`):** independently reproduce historical contradictory-link defect on the prior commit; prove new reciprocal-link checks on the committed revision, including genuine parser field mapping, journal restart, direct/history disagreement and nonrelease behavior.
- **G3-F01 (`93da2d2`):** see G3 precision boundary below; correction must pass an independent exact-quantity audit before financial totals become authoritative.

**Gate:** An approved G2 requires source-level forensic acceptance plus realistic read-only Alpaca conformance evidence for scope being claimed. A good simulated chain assessment does **not** itself prove venue retention, terminality or absence of late executions.

### Stage 3 / G3 — Capital reservations, execution safety and tamper resistance (DISPATCH DISABLED)

**Deliver:** Atomic, durable, account-wide capital and exposure reservations covering all existing positions, fills, pending intents, open broker orders, replacements, fees, and ambiguous submissions. Implement bounded-price order contracts, per-account limits, deterministic risk and market-clock barriers, hard kill switch, single-writer/lease fencing, rollback anchors, secure restores and explicit operator recovery.

**Prove:** Exhaustive conservation and worst-case exposure under concurrent writers, restarted processes, partial fills, uncertainty, delayed settlement, shared account activity and remote host operations. Demonstrate idempotent submit intent, no duplicate order from timeout, proof-bound release, fee liability retention and no capital overcommit. Fail closed on missing data, unknown precision or invalid price bounds.

**Focused exact-arithmetic acceptance:**

- Reproduce old exposure undercount under small caller precision and huge quantity-plus-fraction fixtures.
- Verify full-precision serialization, exact residual subtraction and aggregation within the documented supported numeric range across both source trees and process restarts.
- Demonstrate refusal **without side effects** for unrepresentable quantities, exponent overflow and inexact fill sums. Inspect calculations outside the diagnostic wrapper as separate risks.
- Treat historical rounded journals as unverifiable without external source evidence; never invent the original digits.
- The reported fixed 38-digit exposure context is a *diagnostic budget*, not proof that all possible order quantities, fees, notional or broker constraints are supported.

**Gate:** G3 approval is **not** paper/live dispatch authorization; dispatch remains default-deny until a separate permissioned stage.

### Stage 4 / G4 — Separately authorized Alpaca paper qualification

**Preconditions:** G0–G3 independently accepted; explicit owner permission for bounded paper writes; isolated paper account and credentials; verified broker permissions; no concurrent trader; position/notional/order-count/loss caps; tested halt and incident runbook.

**Deliver:** Narrow authenticated paper probes testing order submit/cancel/replace, activity delay, status finality, fee reconciliation, market time, precision, retention, pagination, idempotency and reboot recovery. Record genuine broker evidence and clean state after every probe.

**Prove:** Zero unresolved unknown outcomes after the accepted procedure, independently reconcilable positions/orders/cash/fills, risk limits honored, external evidence archived, safe repeated restart. A paper fill does not itself validate a strategy's positive edge.

**Gate:** No autonomous paper-trading expansion until separately approved. No permission carries forward to live.

### Stage 5 / G1 + G4 economic qualification — Sustained prove-edge paper

**Deliver:** Pre-registered strategy/portfolio trials across representative conditions with independent holdouts, friction-aware and tail-risk-aware performance reporting, uptime and incident history, model drift and risk budget monitoring. Establish quantitative thresholds **before** inspecting trial results; do not invent a universal return/Sharpe requirement after seeing data.

**Prove:** Reproducible trade attribution, realistic costs, statistically/economically defensible net improvement over an appropriate baseline, downside-risk controls, stability and independent review. If evidence is negative or insufficient, remain research/paper-only.

**Gate:** Economic edge remains NO-GO until accepted; good engineering cannot substitute for profitability evidence.

### Stage 6 / G5 — Independent controlled-live go/no-go

**Preconditions:** Accepted evidence from previous gates, explicit and separately recorded owner authorization for live; broker/market permissions, independent financial/security audits, bounded capital and loss budgets, tested kill/recovery, monitoring and safe rollback.

**Deliver:** If authorized, a capped rollout with broker-derived reconciliation, audit evidence and operator intervention capability. Increase scope only following new evidence and review.

**Gate:** No default live activation, no uncapped trading and no unsupported claim of unattended 24/7 resilience or assured returns.

## 5. Mandatory acceptance package for *every* increment

Each increment must have a reviewer-grade, reproducible packet:

1. **Authority and scope:** Task approval, affected stage/gate, exact in/out of scope, owner of worktree and evidence class.
2. **Repository provenance:** Verified Git origin `Redchief-sudo/axiomis`, source root, task branch, starting SHA, final SHA, upstream parity and clean/dirty observations.
3. **Actual code:** Full relevant production diff, line-numbered traces, invariants, threat/failure analysis and any migration or compatibility effect. Existing code is not considered reviewed because the agent said it was.
4. **Defect proof:** Failing pre-fix regression for claimed defect; passing post-fix behavior, negative/boundary cases, interrupted/restarted cases and proofs of fail-closed consequence.
5. **Tests:** Exact local commands, Python environment, root and nested suites, precise pass/fail/skip counts; separate simulated evidence from authenticated broker observations.
6. **Financial proof:** Conservation of cash/position/quantity/fees/P&L, unresolved liabilities, order identity and nonrelease; exact precision/units and error handling, where relevant.
7. **Release integrity:** Staged diff check, secrets inspection, non-force push to intended branch, complete versioned source-review ZIP with both source trees unless explicitly scoped otherwise, SHA-256 manifest, ZIP checksum and archive integrity verification. ZIP is stored outside repo in `~/Downloads` on the actual producing machine.
8. **Independent decision:** Reviewer reproduces critical checks and gives explicit `ACCEPTED` / `REMEDIATION REQUIRED` / `NO-GO`, recording residual blockers and whether next gate may begin.

No claim of completion if package verification, upstream parity, clean worktree or mandatory tests fail. Never delete, reset, silently stash, force-push or overwrite another agent's work to manufacture a clean tree.

## 6. Agent coordination: HP, Lenovo, branches and evidence

- HP and Lenovo can execute different development and verification workloads, but **one writable owner per worktree** and no shared mutable test database or financial journal.
- The HP's Axiomis development worktree and Lenovo's older Axiomis `main` are **not interchangeable**. A reviewer must use a clean isolated export of the *exact* reviewed commit, not an older baseline.
- Claude-owned TradePulse worktrees and unrelated projects are out of scope. Do not change network/SSH security, credentials or broker accounts as a side effect of documentation or tests.
- A task is delivered only after reviewed commit, non-force push, verified ZIP in Downloads and verified clean upstream-matched worktree, as specified in `AGENTS.md` §11.
- Independent audit must be conducted against the final committed source and its manifested contents, not only summaries or implementer-written tests.

## 7. Documentation maintenance without changing safety policy

- Keep `AGENTS.md` as the binding engineering contract. **Do not replace, truncate or weaken it** with this roadmap.
- Keep `AXIOMIS_ENGINEERING_MISSION_AND_ROADMAP.md` as the historical source document unless a separately reviewed migration expressly retires it. Do not silently delete or rename it.
- [System mission and end state](AXIOMIS_SYSTEM_MISSION_AND_END_STATE.md) owns the *what and why*; this file owns the *work sequence and proof*. `AGENTS.md` owns mandatory conduct and permissions.
- If documents disagree, record the conflict and apply the stricter trading/evidence restriction until the owner resolves it. Record any stage/gate status updates with precise source SHA and independent review disposition.
- A new documentation file or updated cross-reference is **not** authorization to modify trading code, perform network account actions or start the next development phase.

## 8. Immediate Codex handoff for these two new documents

1. In an isolated **documentation-only** worktree from the intended reviewed branch, compare these two files to the existing root `AGENTS.md` and historical combined mission/roadmap.
2. Preserve all binding instructions, scope restrictions and historical evidence. Flag any discrepancy; do not overwrite unrelated edits.
3. Add the two Markdown files at the repository root, adjust only appropriate documentation cross-references if needed, run relevant repository documentation/integrity checks and report exact results.
4. Commit on a dedicated branch, push without force, package a reviewed documentation revision according to `AGENTS.md` §11, and report clean-tree/upstream parity.
5. Do not modify broker, journal, strategy, risk or execution source; do not mark the G2-F02/G3-F01 financial-integrity branch independently approved, merge it to `main`, or send paper/live orders.

**Final rule:** No milestone advances on declarations of intent or self-reported green tests. Progress is grounded in independently verifiable source behavior and the project's explicit owner-approved acceptance gates.
