# STLC implementation backlog

Statuses describe evidence in this repository as of 2026-12-01. `verified` requires command or artifact evidence.

| ID | Status | Work | Dependencies | Acceptance evidence |
|---|---|---|---|---|
| STLC-00 | implemented | Inventory actual agents, skills, workflows, runners, interfaces, policy, baseline and gaps | None | `current-state-and-gap-analysis.md`; baseline commands and results recorded |
| STLC-01 | implemented | Define shared run request/report contracts and route website, controlled repository, and mobile-blocked requests through CLI | Existing runners | `schemas/run-request.schema.json`, `schemas/run-report.schema.json`; website/mobile contract tests; bundled repo mode returns real runner evidence |
| STLC-02 | verified | Add labeled website fixture and seeded broken-link control | STLC-01 | `npm run test:url-mvp`: independent route expectations and 404 defect evidence pass |
| STLC-03 | verified | Write observed-behavior suite and deterministic replay in fresh browser context | STLC-02 | URL MVP acceptance run replays all generated known-good cases successfully |
| STLC-04 | implemented | Cover policy denial, off-origin redirects, page/time budgets, browser cleanup, and report schema | STLC-01 | `npm run test:url-mvp` covers these local acceptance paths; DNS rebinding/private-network isolation remains unverified |
| STLC-05 | not_started | Connect standalone URL runs to existing SDLC entry points without duplicate coordinator | STLC-03 | Run result and evidence are traceable from SDLC workflow |
| STLC-06 | in_progress | Expand repository/backend adapters and CI gates | STLC-05 | Shared repository mode runs controlled demo; arbitrary checkout isolation and targeted CI regression remain |
| STLC-07 | blocked | Android/iOS execution workers and platform adapters | Device/SDK/Xcode worker availability | Capability probes and actual platform execution on compatible workers |
| STLC-08 | deferred | Dashboard/API, durable service, multi-project operations | Stable shared run/report contracts and deployment requirements | Authenticated run lifecycle, isolation, recovery, retention and documented operational validation |
| STLC-09 | implemented | Agent runtime: load registry agent specs and skills, run them on the Claude Messages API with per-agent tool allowlists, path/origin policy, budgets, structured `submit_result` contract, evidence cross-check and audit transcripts (`runtime/`, `scripts/stlc_agent.py`) | STLC-01 | `npm run test:agents` passes with a scripted client; a live run against a real report is still required before `verified` |
| STLC-10 | implemented | Wire runtime agents into the website workflow as optional stages (`--agents`): `frontend-testing-agent` proposes cases through the validated `propose_test_cases` tool; `test-report-agent` reviews defects against evidence (advisory) | STLC-09, STLC-11 | Unit-tested with scripted clients; a live run needs a valid API key before `verified` |
| STLC-11 | verified | Phase 1 foundation for website mode: persisted state machine with stage checkpoints, resume of unfinished stages, cancellation, blocked/failed states, workflow status separate from quality gate (`pipeline/workflow.py`) | STLC-01 | `npm run test:pipeline` (resume skips completed stages; cancel; denied target blocks before exploration) |
| STLC-12 | verified | Phase 2 URL MVP (roadmap §7A.7): bounded explorer with ARIA toggles and approved GET search, website map, DSL test design with oracles, generated and validated Playwright suite, fresh-context execution with retry, failure classification, defect fingerprinting, deterministic quality gate, JSON and Markdown report; one CLI with start/status/report/cancel/resume | STLC-11 | `npm run test:url-mvp`: 15/15 pass, covering 7A.7 items 1–7 on the labeled fixture (seeded broken link, image-alt, overflow and console error detected; known-good controls pass; zero POSTs; auth-required page reported as gap; replay matches); existing browser suite 5/5 |
| STLC-13 | not_started | Phase 3: arbitrary repository execution in an isolated worker (container), native test-runner adapters, requirement/RTM traceability, API contract tests | STLC-06, Docker daemon | Real demo backend tested in an isolated container; environment failures reported |
| STLC-14 | not_started | Phase 4: cross-browser/device matrix (Firefox, WebKit, mobile emulation), approved visual baselines, source-aware component tests | STLC-12 | Matrix runs with per-browser results; baseline diff requires approval |
| STLC-15 | not_started | Phase 5: issue-tracker export under authorization, defect history across runs, flaky-test history | STLC-12 | Repeated defect across runs links to one record; export dry-run by default |
| STLC-16 | blocked | Phase 6A/6B mobile: Android (SDK, emulator, Maestro) and iOS (Xcode, simulator) workers | Android SDK and Xcode not installed on this machine | Capability probe reports availability; actual APK/simulator execution |
| STLC-17 | not_started | Phase 7: CI/PR triggers with pinned SHA, scheduled URL regression, gate exit codes in CI | STLC-12 | PR run reproducible at pinned SHA; repeated event deduplicated |

## Current first-increment validation plan

1. Run registry validation and Python inspect/plan baselines.
2. Run the existing Playwright browser suite after the server invocation fix.
3. Run the URL smoke CLI against the exact-origin local demo policy; verify report and screenshot outputs.
4. Run a denied-origin case and verify it cannot reach the target.
5. Review worktree diff and README claims; keep unimplemented roadmap capabilities labeled planned or deferred.

The baseline Python `run-demo` and the shared repository adapter require loopback binding permission. Mobile remains blocked until a device worker is configured; arbitrary repository execution remains unsupported.
