# STLC current state and gap analysis

Assessment based on repository inspection on 2026-12-01. The roadmap is a target specification; it does not establish that a feature exists.

## Observed architecture

| Area | Evidence | Current behavior |
|---|---|---|
| Registry and agent roles | `registry.yml`; `agents/*/agent.yml`; `agents/*/AGENT.md` | Seven documented roles; deterministic prototype, no LLM runtime |
| Reusable skills | `skills/*/SKILL.md` | Seven testing methodology files |
| Workflow | `workflows/full-stlc/workflow.yml`, `workflows/local-fe-be/workflow.yml` | YAML stage descriptions; Python CLI is the executable local path |
| Repository discovery | `adapters/repositories/github_local.py` | Read-only local checkout inventory |
| CLI and execution | `scripts/stlc.py`, `scripts/stlc_run.py`, `tests/run_demo.py` | Inspect/plan; shared CLI executes only the explicitly approved bundled demo repo |
| Browser testing | `playwright.config.mjs`, `tests/browser/demo.spec.mjs`, `scripts/website-smoke.mjs`, `scripts/website-replay.mjs` | Login E2E plus local website discovery, seeded-404 detection, redirect blocking, observed-suite replay |
| Run contracts | `schemas/run-request.schema.json`, `schemas/run-report.schema.json`, `scripts/stlc_run.py` | Shared mode request/report contracts; website and controlled bundled repository execute, mobile returns blocked until a worker exists |
| Policy and docs | `docs/security-policy.md`, `docs/local-execution.md`, `docs/demo-browser-e2e.md` | Explicit approval and local-only boundaries, but URL authorization/run reporting were absent |
| Mobile | `examples/run-request.mobile.example.json`, `scripts/stlc_run.py` | Request/report path returns blocked; no Android/iOS worker, adapter, build, or execution path found |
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

The shared-run CLI executes authorized URL requests and the approved bundled repository demo. The URL acceptance fixture independently specifies known-good store/catalog/search/product routes and a seeded missing product; browser acceptance checks verify the seeded finding, off-origin redirect denial, run budgets, denied-target reporting, and fresh-context replay. This is a testable local prototype, not the complete platform: arbitrary repository execution, mobile execution, authenticated flows, an accessibility engine, durable run history, DNS rebinding/private-network isolation, and full executable workflow orchestration remain absent.
