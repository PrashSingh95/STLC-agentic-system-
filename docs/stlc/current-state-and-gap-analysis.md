# STLC current state and gap analysis

Assessment based on repository inspection on 2026-12-01. The roadmap is a target specification; it does not establish that a feature exists.

## Observed architecture

| Area | Evidence | Current behavior |
|---|---|---|
| Registry and agent roles | `registry.yml`; `agents/*/agent.yml`; `agents/*/AGENT.md` | Seven documented roles; deterministic prototype, no LLM runtime |
| Reusable skills | `skills/*/SKILL.md` | Seven testing methodology files |
| Workflow | `workflows/full-stlc/workflow.yml`, `workflows/local-fe-be/workflow.yml` | YAML stage descriptions; Python CLI is the executable local path |
| Repository discovery | `adapters/repositories/github_local.py` | Read-only local checkout inventory |
| CLI and execution | `scripts/stlc.py`, `tests/run_demo.py` | Inspect, plan, approved bundled HTTP demo execution |
| Browser testing | `playwright.config.mjs`, `tests/browser/demo.spec.mjs`, `scripts/website-smoke.mjs` | Real Playwright tests against bundled demo plus bounded URL smoke adapter |
| Run contracts | `schemas/run-request.schema.json`, `schemas/run-report.schema.json`, `scripts/stlc_run.py` | Shared mode request/report contracts; website mode executes, repository/mobile return structured blocked reports while adapters are unavailable |
| Policy and docs | `docs/security-policy.md`, `docs/local-execution.md`, `docs/demo-browser-e2e.md` | Explicit approval and local-only boundaries, but URL authorization/run reporting were absent |
| Mobile | Repository inventory | No Android/iOS worker, adapter, build, or execution path found |
| User interfaces | `scripts/stlc.py`, npm scripts | Local CLI only; no dashboard or REST API found |

## Baseline

Commands from the existing README were run before changes:

| Command | Result |
|---|---|
| `python3 scripts/validate_registry.py` | Passed: 7 agents, 7 skills, 2 schemas |
| `python3 scripts/stlc.py inspect --config examples/demo.project.json` | Passed; discovered bundled local FE/BE signals |
| `python3 scripts/stlc.py plan --config examples/demo.project.json` | Passed; returned proposed API and frontend suites |
| `python3 scripts/stlc.py run-demo --config examples/demo.project.json --approve --output /tmp/stlc-baseline.json` | Initially blocked by sandbox loopback policy; rerun with loopback permission passed 4 HTTP checks; optional Chromium check remained `not_run` |
| `npm run test:browser -- --reporter=line` | Initial attempt failed because configured demo server exited early; after fix and loopback permission, 5/5 Playwright tests passed |

The browser failure was traced to `examples/demo-repo/server.mjs`: comparing a file URL suffix to an absolute filesystem path fails when the path contains a space. This was fixed in the first increment. The Python smoke runner's dynamic port bind remains dependent on loopback permission; it passed when run with that permission.

## Roadmap mapping

| Capability | Classification | Evidence / decision |
|---|---|---|
| Existing STLC agent and skill roles | REUSE | Registry and definitions already establish them |
| Browser test execution | EXTEND | Playwright tests exist, but target was fixed and no standalone URL report was emitted |
| URL-only read-only exploration | EXTEND | Added bounded same-origin page discovery and evidence report through a local CLI |
| Website exploration agent | DEFER | Current runtime is deterministic, with no agent inference; avoid adding a duplicate prompt role |
| URL authorization | CREATE | Added exact-origin policy input; runner blocks origins outside it and all off-origin browser requests |
| Backend repository tests | EXTEND | Existing inspect/plan and HTTP demo are initial support; external execution remains intentionally unsupported |
| Android/iOS testing | DEFER | No device workers, builds, SDK/Xcode configuration, or capability evidence |
| Dashboard / REST / hosted CI integration | DEFER | No corresponding run service or API exists |
| Durable run state, versioned suite, regression replay | DEFER | No persistence layer or generated-suite lifecycle exists |

## First increment and remaining gaps

The first browser increment fixed local browser startup and added `npm run website:smoke -- --url ... --policy ...`. The shared-run increment adds `python3 scripts/stlc_run.py --request ... --output ...`; its bundled-demo request passed one discovered page, three objective assertions, and one screenshot through the run-report contract. Mobile input is accepted and explicitly blocked until a device worker exists. This does not satisfy the roadmap's full URL MVP acceptance gates: there is no independently labeled search fixture, seeded broken-link fixture, authenticated mode, generated stored suite, accessibility engine, redirect-denial acceptance test, or durable run history. Repository execution remains limited to existing inspect/plan and bundled-demo paths.
