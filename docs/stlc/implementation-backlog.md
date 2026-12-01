# STLC implementation backlog

Statuses describe evidence in this repository as of 2026-12-01. `verified` requires command or artifact evidence.

| ID | Status | Work | Dependencies | Acceptance evidence |
|---|---|---|---|---|
| STLC-00 | implemented | Inventory actual agents, skills, workflows, runners, interfaces, policy, baseline and gaps | None | `current-state-and-gap-analysis.md`; baseline commands and results recorded |
| STLC-01 | implemented | Define shared run request/report contracts and route website URL mode through CLI; return structured blocked results for unavailable mobile/repository execution | Existing Playwright installation | `schemas/run-request.schema.json`, `schemas/run-report.schema.json`, `scripts/stlc_run.py`, and `npm run test:contract` |
| STLC-02 | in_progress | Add labeled website fixture and seeded broken-link control | STLC-01 | Known-good passes; seeded defect is reproducibly reported with direct evidence |
| STLC-03 | not_started | Version website map/cases/manifest and deterministic replay | STLC-02 | Fresh context replays stored cases with assertion integrity |
| STLC-04 | not_started | Add automated policy, budget, redirect, cleanup, and report contract tests | STLC-01 | Positive and negative cases cover URL MVP safety gates |
| STLC-05 | not_started | Connect standalone URL runs to existing SDLC entry points without duplicate coordinator | STLC-03 | Run result and evidence are traceable from SDLC workflow |
| STLC-06 | not_started | Expand repository/backend adapters and CI gates | STLC-05 | Real controlled demo API tests, reproducible CI evidence |
| STLC-07 | blocked | Android/iOS execution workers and platform adapters | Device/SDK/Xcode worker availability | Capability probes and actual platform execution on compatible workers |
| STLC-08 | deferred | Dashboard/API, durable service, multi-project operations | Stable shared run/report contracts and deployment requirements | Authenticated run lifecycle, isolation, recovery, retention and documented operational validation |

## Current first-increment validation plan

1. Run registry validation and Python inspect/plan baselines.
2. Run the existing Playwright browser suite after the server invocation fix.
3. Run the URL smoke CLI against the exact-origin local demo policy; verify report and screenshot outputs.
4. Run a denied-origin case and verify it cannot reach the target.
5. Review worktree diff and README claims; keep unimplemented roadmap capabilities labeled planned or deferred.

The baseline Python `run-demo` currently depends on sandbox permission to bind an ephemeral loopback port. Record that result separately from browser runner results.
