# AGENTS.md — Axiomis Mandatory Engineering Contract

**Project:** Axiomis  
**Owner:** Project maintainer  
**Applies to:** Codex, Claude, all other coding agents, reviewers, scripts and contributors  
**Status:** Mandatory repository-root policy (effective when installed in the actual checkout)  
**Companions:** [System mission and end state](AXIOMIS_SYSTEM_MISSION_AND_END_STATE.md) and [Engineering roadmap and acceptance gates](AXIOMIS_ENGINEERING_ROADMAP_AND_ACCEPTANCE_GATES.md). Historical source: [December 1 mission and roadmap](AXIOMIS_ENGINEERING_MISSION_AND_ROADMAP.md).

## 1. Mission and authority

Build Axiomis into an evidence-driven, professionally engineered algorithmic trading research and execution platform. Its purpose is to discover, validate, risk-manage and eventually execute strategies only when the data and broker evidence support doing so. **Correctness and capital preservation outrank speed, feature count and apparent profitability.**

This document is the engineering contract, not permission to trade. The owner authorizes implementation only within the explicit current task. **Do not enable paper or live order submission, fund movement, margin, shorting, leverage, options, futures or new broker permissions without separately recorded, explicit approval and successful prerequisite gates.** A request to “finish Axiomis” is NOT order-sending authorization.

Treat prior review documents, manifests, archived ZIPs and agent summaries as claims/evidence to verify, not operational truth. Inspect the current checkout and working tree before each task. If a requirement conflicts with financial safety, refuse unsafe behavior and provide an evidence-backed alternative. Never silently weaken a gate to get a green result.

## 2. Non-negotiable implementation standard

- Production-grade, high-assurance engineering only: coherent designs, precise interfaces, validated inputs, observable failure states, explicit invariants and maintainable tests.
- **No placeholders, stubs, TODO-based runtime paths, dummy handlers, unconditional “success”, fake integrations, fragile workarounds, suppression of errors, or superficial symptom patches.** If a complete safe solution cannot be delivered within scope, leave the path disabled, document the blocker and supply the exact missing acceptance evidence.
- Never fabricate trades, prices, quotes, volumes, order acknowledgments, fills, order histories, fees, balances, settlement, audit results, performance, benchmarks, test counts or broker behavior. Synthetic fixtures and mocks are allowed **only when clearly labelled deterministic tests/simulations**, never represented as live/paper evidence.
- Use actual code and evidence as the source of truth. Do not mark a task complete on the strength of a plan, changelog, a successful import or one happy-path test.
- Do not overfit, tune on holdouts after seeing outcomes, retrofit hypotheses to a winning result, or imply that a backtest proves profitability.
- No automatic self-modification of live strategies or promotion of learned components. Adaptive research and training, if later approved, must remain offline with explicit promotion gates.

## 3. Existing state: verify before changing

**Known archival evidence as of 2026-12-01 (not verified state of the HP checkout):**

- Deterministic historical CSV/SQLite replay with exact `Decimal` accounting, append/resume provenance, a latched drawdown stop and next-observation simulated fills. `main.py` is `OFFLINE_REPLAY_ONLY`, not an executable real-market trader.
- Broker port, simulator and Alpaca **read-only** paper API and conformance/inspection modules exist. The latest available broker/order-control archive is Rev.5.2.2.3, explicitly an *incomplete* replacement-chain evidence increment; no paper-order sending is authorized.
- Research sequence R1.2 exit comparison (externally approved), R2 drawdown (approved), R3 entry-quality, R4.1 signal discrimination (approved for **regular-session US equities**, with documented limits) and R5 session-boundary counterfactual (**review candidate**, not independently approved in available evidence).
- Historical exploratory and validation results do **not** demonstrate a reliable net-positive trading edge. AMD June 2026 baseline had 53 completed simulated trades and approximately -$4,077 net after modeled costs; this is not a licensed production performance claim.
- The research archive and order-control archive may be **different snapshots/worktrees**. Do not assume they are merged or interchangeable. Inspect Git history, exact file trees, hashes and source fingerprints before combining them.

Discover the real checkout root, Python interpreter, environment, branches, uncommitted changes, test suite and available manifests. Record any discrepancy between the live checkout and this historical description. Never replace or overwrite user work without authorization.

## 4. Hard operational safety boundary

Current permission is **offline replay, read-only diagnostics and deterministic simulator-only tests**. No code path may reach order-producing broker methods by accident or by convenience configuration.

- Clearly separate **REPLAY**, **RESEARCH**, **SIMULATOR**, **READ_ONLY_PAPER**, **AUTHORIZED_PAPER**, and eventually **AUTHORIZED_LIVE** operating modes; all modes must fail closed if an assumed capability is unavailable.
- Paper and live order submission must be opt-in through independent, explicit, default-deny capability gates; never infer permission from credentials, an environment variable alone, a green test, a previous agent's approval or a broker account reporting ACTIVE.
- Refuse when account state, order status, fill attribution, market clock, stale quote, venue precision, balance, reservations, fee liability or risk state is unknown.
- Shutdown, restart, connectivity failure, ambiguous acceptance, cancel/replace and partial-fill scenarios must preserve liabilities and exposure rather than clear them.
- Do not send an order merely to test connectivity or “probe” a venue unless the owner has separately authorized that specific conformance operation, its scope and loss/risk cap. Default conformance is read-only.
- Never reveal or log credentials. Use the paper endpoint only for paper tests. Protect API permissions and avoid secrets in ZIPs, logs, exception traces or checked-in artifacts.

## 5. Financial and accounting invariants

Implement and verify these with `Decimal` (never binary float as an authoritative financial quantity):

1. Exact cash, position, fees and realized P&L conservation per fill, trade, journal transition, recovery and reconciliation.
2. Explicit trade/event identity: stable order IDs, client IDs, fill IDs, side, symbol, venue, timestamps and fee assets where applicable; uniqueness and idempotency under retries.
3. Deterministic ordering and replay: same inputs/config/source must produce identical results, including interrupt/resume.
4. No double-count, omitted fill, free release, invisible successor, silent fee estimation or phantom balance.
5. Long-only, quantity-step/lot-size/precision and venue-specific constraints enforced where applicable. Do not assume the replay's `1e-8` step is an Alpaca equity constraint.
6. Pretrade **worst-case** exposure/capital commitments cover existing positions, open broker orders, pending intents, ambiguous submissions, replacements and outstanding obligations **across the account**. A quote alone is not a guaranteed order price or capital ceiling.
7. Reservations are durable, concurrent-safe and not released by timeouts, missing 404 lookups or single inconsistent snapshots. Durable evidence and complete attribution are required.
8. The risk gate, integrity gate, stop latch and kill switch are authoritative. Model scores, operator convenience flags and UI cannot bypass them.
9. Terminality and finality follow demonstrated venue behavior and complete reconciliation; a single `filled`/`canceled` or missing lookup is not enough when lag or replacement chains may exist.
10. Protect journals/ledger against crash, partial writes, restore rollback, concurrent writers and divergent broker/account history; require external rollback/evidence anchors before authorizing real orders.

## 6. Broker, data and time integrity

- Keep venue-specific HTTP/API behavior inside broker adapters behind a strict broker-neutral port. Verify vendor response semantics with real fixtures, documentation and authorized read-only queries; no guessing or silently coercing unknown statuses.
- Validate pagination completeness, delayed activities, retention, order replacement links, status transition semantics, rate limits, idempotency and clock/calendar behavior for each venue.
- Use New York exchange-local time for US equity session eligibility; UTC instants for ordering, elapsed-time and gap arithmetic. `zoneinfo` wall-clock subtraction across DST folds is unsafe for elapsed seconds.
- Use an authoritative exchange calendar/clock for holidays and half-days; do not assume every weekday has a full session. Missing closing bars are not permission to fabricate fills.
- Label market-data provenance and feed (e.g. Alpaca IEX vs consolidated SIP). Prove timestamp ordering, uniqueness, session coverage and data freshness. Never fill gaps with invented observations.
- Backtesting must distinguish close-based simulated fills from quotes/executable prices; costs include verified venue fees, spread, liquidity, slippage, latency and market impact when reliable evidence exists. Uncertain parameters are explicitly scenario assumptions.
- Keep research and performance reporting reproducible with config, source and input hashes, immutable artifacts and clearly identified sample splits.

## 7. Research and model validation

The current momentum / relative-volume / “reflexivity” strategy is a **heuristic baseline**, not a verified AI alpha engine or profitable production model. Explicitly distinguish planned intelligence from working code.

- Separate exploration, training, validation, and final untouched out-of-sample tests. Freeze hypotheses, horizons, cost models, risk limits and acceptance thresholds **before** opening holdout results.
- Include negative controls, matched-comparator limitations, sample coverage, leakage checks, sensitivity across regimes, trading-frequency effects, drawdown and tail-risk analysis.
- Record whether results are simulated, replay, sandbox, paper or real live evidence; never conflate them.
- Support champion/challenger promotion only after predeclared statistical and economic criteria, complete risk tests and independent review; a policy beating a losing baseline is not sufficient.
- Keep R5 session-boundary research strictly counterfactual and review-gated. Its 15:30/15:50 NY thresholds are exploratory, **not** a production policy or market-close guarantee.
- Avoid introducing new strategies merely to increase the feature count; prioritize reproducible improvement net of costs and risk.

## 8. Required development protocol

For every milestone:

1. **Inspect:** inspect repository, relevant code, schema, adapters, tests, current branch, working-tree changes, source fingerprints and previous audit defects. State existing behavior versus proposed behavior.
2. **Specify:** write explicit invariants, failure classifications, interfaces, acceptance criteria, non-goals, dependencies and evidence classes. Map each requirement to production code and tests.
3. **Implement root cause:** smallest coherent complete change that solves the actual deficiency, not an output-only fix. No feature work that bypasses unresolved integrity defects.
4. **Adversarially test:** unit, integration, deterministic simulation, crash/restart, cancellation, replacement, ambiguous submit, delayed activity, pagination, concurrency, rate limiting, malformed payloads, precision extremes and historic regression as applicable. Test refusal paths and financial conservation.
5. **Verify:** run the full discovered suite and targeted modules; report **actual** interpreter, commands, passed/failed counts, skipped/xfail tests, hashes and differences. A successful mock is not real broker conformance.
6. **Review:** produce a reviewer-grade change report with files/line ranges, observed behavior, root-cause rationale, reproduced regressions, artifact provenance and unqualified gates. Obtain independent review before accepting a milestone.
7. **Preserve:** do not amend or overwrite immutable evidence, baseline databases or historical data; use versioned reports and new DBs when source/config changes invalidate a fingerprint. Do not force-push or destroy branches.

Any incomplete gate must remain visibly **NO-GO**, even if tests pass. The user must be able to reproduce claimed evidence independently.

## 9. Immediate priority sequence (not a claim of completion)

**G0 — Ground truth:** On the HP checkout, inventory branches/worktrees/archives; reconcile replay, research, broker and order-control revisions; assess tests and open findings. Do not merge blindly.

**G1 — Strategy evidence:** Finish forensic review of R5 and approved read-only counterfactuals; close time/session/data-provenance limitations; conduct out-of-sample, cost-adjusted strategy research. Existing results show negative economics; do not promote strategies yet.

**G2 — Broker/order finality:** Implement direct order-ID lookup, authoritative replacement-chain evidence, unique durable fill attribution, account-wide reconciliation, UNKNOWN outcome handling, operator recovery and proof-based reservation release. Missing order history/404 is not proof of non-submission.

**G3 — Capital authority:** Broker-conformant bounded-price orders, atomic account-wide capital/exposure reservations, cross-process concurrency and restore/rollback fencing, fee liabilities, market status and strict order dispatch barriers. No market order may rely on an unbounded price estimate for finite cash authority.

**G4 — Paper-order qualification:** Only after G0–G3 pass independent review and the owner specifically authorizes bounded paper-order probes: venue conformance, resilient monitoring/reconciliation, real account evidence, rollback-safe recovery, operator runbooks and a documented limited rollout. Do not assume paper is authorized by reaching this item.

**G5 — Live qualification:** Requires a separate explicit go/no-go, demonstrated after-cost edge, extended paper evidence, independent security/financial audit, capped capital and proven emergency recovery. Default remains NO-GO.

See companion mission/roadmap for deliverables and success criteria. This ordering may be refined only through written review without weakening prerequisite financial controls.

## 10. Instruction to Codex: first response and first task

**First task is a read-only repository audit, not implementation or order execution.**

- Identify the actual repo root and worktree status on the HP. Check for existing `AGENTS.md`, reconcile policies and do not overwrite user-created instructions.
- Enumerate implemented modules and development branches, map the latest source to the archive claims, run the baseline/available tests, and inspect the top financial and broker risks in code.
- Produce: a factual system-state inventory, architecture/data-flow map, exact blocking defects with path/line and reproducible proof, milestone dependency plan, and first safe code increment proposal.
- State explicitly what cannot be checked without credentials, live paper evidence or missing repository state. Never invent access or results.
- Seek explicit authorization before any write-capable broker activation or operations outside the agreed milestone.

**Default posture: research-only, read-only broker, fail-closed; no paper/live orders.**

## 11. Mandatory Git synchronization, revision archives, and clean-tree handoff

This section applies to **every Codex code or documentation change**, including fixes, tests, new modules, policy edits and review-only revisions. It supplements, and never weakens, the evidence, safety and independent-review requirements above.

### 11.1 Before editing: identify authority and protect existing work

1. Locate the **actual source checkout** using `git rev-parse --show-toplevel`; do not treat a documents-only handoff folder as the application repository. Record the absolute root, current branch, HEAD SHA, `git status --porcelain=v1`, remote URL and upstream. Confirm the remote is the intended `Redchief-sudo/axiomis` repository before any push.
2. If tracked or untracked changes already exist, **do not discard, reset, clean, overwrite, amend, stash or commit them without identifying their ownership and obtaining authorization**. An initially dirty tree is an explicit blocker to a claimed clean handoff.
3. Work on a task-specific branch from a verified baseline, not directly on protected `main`. Preserve both existing Axiomis source trees until an approved consolidation; document precisely which tree was changed.
4. Record the Git SHA and the baseline test suite before modifying code. Preserve all review and acceptance gates; never turn on broker order submission as part of packaging.

### 11.2 Every delivered increment: test, commit, push, archive

After finishing an authorized increment, in this exact order:

1. Run the relevant regression tests and **full applicable test suites**. Capture exact commands, interpreter versions, results, failures/skips and the final tree/commit identity. If tests fail, report failures; do not fabricate a passing run.
2. Inspect the diff and staged content for credentials, `.env` files, account details, secrets, private market/broker records, runtime databases, large datasets, caches, binary artifacts and symlinks to sensitive paths. Maintain a defensible `.gitignore` and verify tracked files explicitly; ignored files are not proof of safe staging. Refuse to publish if secrets or forbidden evidence are present.
3. Stage only intentionally reviewed source, tests, documents and approved evidence. Run `git diff --cached --check`, review `git diff --cached --stat` and the actual staged diff; create a **new, descriptive commit**. Never claim a commit when nothing was committed.
4. Push the named task branch to the verified GitHub `origin` using an ordinary non-force push, e.g. `git push -u origin HEAD`. **Never force-push**, rewrite published history, bypass branch protections or merge into `main` without independent approval.
5. After push, verify that the intended upstream exists and the remote-tracking ref matches the local HEAD. Report the branch, full commit SHA, remote URL and push result. If authentication, conflicts, policy or connectivity block pushing, report **PUSH BLOCKED** and stop; never label an unpushed commit delivered.
6. Create one **versioned source-review ZIP for every delivered increment** from the committed, reviewed Git tree (not from an unknown working directory). Name it `axiomis-<revision-or-task>-<shortsha>-review.zip`. Include both source trees unless the milestone explicitly approves a narrower, clearly described archive. Include a manifest of SHA-256 hashes for archived files and a plain-text release report describing the commit, branch, test evidence, changed files, exclusions, safety status and unresolved blockers. ZIP output, hash manifest and any generated build artifacts must live **outside the source repository**, under the user's `~/Downloads/` directory.
7. Verify ZIP integrity (`unzip -t` or equivalent), verify its recorded source SHA/manifest, and compute a SHA-256 digest for the finished ZIP. Report the **absolute path** to the archive under `~/Downloads`, archive size and SHA-256. Never claim the file was copied to Downloads without verifying its existence there.
8. Confirm `git status --porcelain=v1` is empty **after** pushing and packaging, and the local branch matches its upstream. A clean worktree must be **observed**, not achieved with `git reset --hard`, `git clean -fd`, silent stashing or deletion of user files. If any intentional files remain untracked or modified, report **DIRTY WORKTREE**, list them and explain why; do not conceal them.
9. Deliver the SHA, branch, GitHub commit link, ZIP name/path, ZIP SHA-256, actual test results, precise changed paths/lines and remaining NO-GO gates in the reviewer handoff. The reviewer must be able to reproduce the archive from the commit.

### 11.3 Failure, permission and environment rules

- **Never trade off data preservation for a clean status.** Unexpected files, pre-existing edits, failures, missing test dependencies, non-fast-forward rejections and permissions problems require explicit disclosure and an actionable resolution—not a destructive shortcut.
- If access to GitHub or `~/Downloads` is unavailable, report precisely which deliverable cannot be completed. Do not imply that a push, archive copy, or remote check occurred.
- Use unique revision/commit-based ZIP names; do not overwrite previously delivered archives or immutable review evidence. Avoid ZIPs that contain `.git`, virtual environments, credentials, broker secrets, runtime journals/databases, local logs, personal data or unapproved raw datasets. Never delete those excluded originals.
- Prefer archives built from `git archive` at the delivered commit, with verified supplemental report and checksum manifest; do not package uncommitted files as if they belonged to a commit.
- If a hotfix needs immediate delivery, apply the same steps. No exception is allowed for “small” or “documentation-only” edits.
- **Completion definition:** an increment is not fully delivered until its code/tests are committed, pushed to the appropriate nonprotected branch, the immutable reviewed ZIP is verified in `~/Downloads`, and a clean worktree plus upstream parity are verified. Otherwise use an explicit **PARTIAL / BLOCKED** status, never “done.”
- A Git push is **not** an independent acceptance review or permission to merge, operate the broker, or move past a phase gate. **Paper and live orders remain NO-GO** absent explicit separate authorization.
