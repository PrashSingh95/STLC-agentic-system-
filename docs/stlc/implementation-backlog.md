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
| STLC-10 | not_started | Wire runtime agents into `workflows/full-stlc` stages (deterministic orchestrator calls agent stages, joins artifacts) | STLC-09 | URL run executes smoke → agent analysis → report end to end from one command |

## Current first-increment validation plan

1. Run registry validation and Python inspect/plan baselines.
2. Run the existing Playwright browser suite after the server invocation fix.
3. Run the URL smoke CLI against the exact-origin local demo policy; verify report and screenshot outputs.
4. Run a denied-origin case and verify it cannot reach the target.
5. Review worktree diff and README claims; keep unimplemented roadmap capabilities labeled planned or deferred.

The baseline Python `run-demo` and the shared repository adapter require loopback binding permission. Mobile remains blocked until a device worker is configured; arbitrary repository execution remains unsupported.
