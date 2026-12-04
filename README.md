# Agentic STLC - runnable local pilot v0.2

This is the next iteration of the v0.1 agent/skill registry, configured for **GitHub local checkouts**, **mixed FE/BE**, **local execution**, and **sample requirements**.

## Current capabilities and status

This repository is a deterministic local STLC prototype: it has read-only inspection/planning, shared report contracts, a controlled bundled repository demo runner, and authorized Playwright URL smoke/replay. There is no LLM execution runtime, dashboard, REST API, durable run service, mobile runner, or hosted deployment.

| Mode | Status | Entry point |
|---|---|---|
| Repository/backend | Experimental; inspect and plan are read-only, bundled demo execution is approval-gated | `python3 scripts/stlc.py inspect/plan/run-demo` |
| Website URL | Experimental; bounded, read-only, same-origin discovery and objective smoke assertions | `npm run website:smoke -- --url URL --policy POLICY.json` |
| Mobile app | Entry mode defined; execution planned and capability-gated because no device/build adapter exists | Not available yet |
| Dashboard/API | Planned; no service exists | Not available |

### Shared run request

The first shared run-contract CLI accepts a JSON request and writes a normalized JSON report:

```sh
python3 scripts/stlc_run.py --request examples/run-request.website.example.json --output artifacts/stlc-run.json
```

Input and report contracts live in `schemas/run-request.schema.json` and `schemas/run-report.schema.json`. Website mode routes to the bounded Playwright adapter. Requests without an exact allowed origin are blocked. Mobile requests are accepted by the contract and return a structured blocked report until a device worker exists. Repository requests are path-authorization checked; shared-run execution is limited to the bundled demo and requires explicit `approved` and `allow_bundled_demo_execution` policy fields. Arbitrary repository code is not executed.

Run `npm run test:contract` to check the contract validation cases. `examples/run-request.repository.example.json` is the controlled bundled-demo request, and `examples/run-request.mobile.example.json` shows the accepted mobile request shape; it returns `blocked` until a compatible worker is configured.

### Quickstart: authorized local website URL

Install dependencies and Chromium as described in [the browser E2E guide](docs/demo-browser-e2e.md), start the bundled demo with `npm run demo:start` in one terminal, then run:

```sh
npm run website:smoke -- --url http://127.0.0.1:8085/ --policy examples/website.policy.example.json
```

The exact origin must appear in the policy. The runner only navigates and inspects same-origin pages; it does not submit forms or click controls. It writes `test-report.json` and screenshots under `artifacts/website-runs/`. A blocked target or failed objective check exits nonzero and is reported as blocked/inconclusive. This smoke flow is not the complete URL MVP in the roadmap; see [the gap analysis](docs/stlc/current-state-and-gap-analysis.md) and [implementation backlog](docs/stlc/implementation-backlog.md).

The labeled local storefront fixture and URL acceptance suite run with `npm run test:url-mvp`. The suite checks known-good navigation, the seeded broken product link, blocked off-origin redirects, denied origins, page limits, bounded timeouts, and deterministic replay. Generated suites record observed behavior; replay drift is inconclusive and does not assert business correctness.

### Actual support and limitations

The full workflow accepts `repository`, `website_url`, or `mobile_app`, then gathers an optional test scope (defaulting to safe smoke checks). The shared CLI executes only the bundled repository demo and authorized website smoke path; arbitrary repository execution is not enabled. A repository can also include a deployed URL in the workflow definition. Mobile app execution is still unavailable.

- Prerequisites: Python 3, Node.js, npm, Playwright Chromium (for browser features). No Docker, database, LLM key, dashboard, or mobile SDK is required by the current local flows.
- Configuration: `examples/demo.project.json` enables the bundled local demo only. `examples/website.policy.example.json` is a secret-free exact-origin authorization example; add an origin only when authorized.
- Reports: URL smoke JSON and per-page screenshots are stored in the selected output directory under ignored `artifacts/`; Playwright reports are also written under `artifacts/`.
- CI/CD: repository workflow files run validation/browser checks where configured; hosted CI success is not implied by local runs.
- Security: never target a third-party site without authorization. URL mode blocks requests outside the approved origin and does not perform transactional actions. This is a prototype boundary, not a hardened network sandbox.
- See [current-state analysis](docs/stlc/current-state-and-gap-analysis.md), [target architecture](docs/stlc/target-architecture.md), [backlog](docs/stlc/implementation-backlog.md), and [security policy](docs/security-policy.md) for detailed status.

## Quick start
Requires Python 3.10+ for the Python CLI and Node.js 18+ for the bundled demo. Install the pinned Playwright dependency and Chromium as described in the browser guide for browser testing.

```bash
python3 scripts/validate_registry.py
python3 scripts/stlc.py inspect --config examples/demo.project.json
python3 scripts/stlc.py plan --config examples/demo.project.json
python3 scripts/stlc.py run-demo --config examples/demo.project.json --approve --output artifacts/demo-run.json
```

Inspect/plan are read-only. `run-demo` starts a localhost Node.js server and tests real HTTP endpoints and delivered frontend HTML. An explicit `--approve` gate is mandatory. No external repo is executed.

## Structure
- `agents/`: 7 agent specifications from v0.1
- `skills/`: 7 reusable skill definitions from v0.1
- `adapters/repositories/github_local.py`: GitHub/local checkout read-only framework and test discovery
- `scripts/stlc.py`: inspect/plan/approved demo workflow
- `tests/run_demo.py`: runnable HTTP backend and Chromium frontend smoke tests
- `examples/demo-repo/`: minimal example FE + BE app
- `examples/sample-requirements.md`: traceable requirement inputs
- `docs/local-execution.md`: instructions and execution boundaries

## Scope limitations
This is a **deterministic prototype**, not an LLM agent runtime. Agent definitions specify intended behavior; no AI inference is performed. Planning uses simple project signals and parsed requirement IDs, not generative test design. Frontend smoke checks HTTP HTML, not browser rendering; interactive E2E, real GitHub API, GitHub Actions, sandboxed external-repo execution, flaky-test triage, and release approval remain future work.

## GitHub repository onboarding
Prepared for [PrashSingh95/STLC-agentic-system-](https://github.com/PrashSingh95/STLC-agentic-system-).
The public repository was empty when inspected; this ZIP contains the files to commit. See [docs/github-setup.md](docs/github-setup.md) for exact `git` commands.

The GitHub Actions workflow `.github/workflows/validate.yml` runs validation, read-only inspection, preliminary planning, and the approved bundled FE/BE demo. No external repository is executed.

Inspect the platform itself with:

```sh
python3 scripts/stlc.py inspect --config examples/platform.project.json
python3 scripts/stlc.py plan --config examples/platform.project.json
```

## Phase 3 demo: real browser E2E (v0.3)

Run `npm install --no-audit --no-fund`, then `npx playwright install chromium`, followed by `npm run test:browser`.
Playwright starts the bundled localhost demo server automatically and executes five tests (three browser UI flows and two HTTP API checks). See [browser E2E guide](docs/demo-browser-e2e.md). CI also runs `.github/workflows/browser-e2e.yml`.
