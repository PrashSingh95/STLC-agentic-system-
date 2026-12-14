# Agentic STLC - runnable local pilot v0.2

This is the next iteration of the v0.1 agent/skill registry, configured for **GitHub local checkouts**, **mixed FE/BE**, **local execution**, and **sample requirements**.

**New here?** Read [PROJECT_OVERVIEW.md](PROJECT_OVERVIEW.md) for what the system does, the testing problems it solves, and how testers use it.

## Current capabilities and status

This repository is a deterministic local STLC prototype: it has read-only inspection/planning, shared report contracts, a controlled bundled repository demo runner, and authorized Playwright URL smoke/replay. An experimental agent runtime can run individual registry agents on the Claude API (see below); there is no end-to-end agent-driven workflow, dashboard, REST API, durable run service, mobile runner, or hosted deployment.

| Mode | Status | Entry point |
|---|---|---|
| Repository/backend | Experimental; inspect and plan are read-only, bundled demo execution is approval-gated | `python3 scripts/stlc.py inspect/plan/run-demo` |
| Website URL workflow | Experimental, acceptance-tested on the local fixture: exploration → website map → designed cases with oracles → generated Playwright suite → real-browser execution → classified defects → quality gate → report | `python3 scripts/stlc_workflow.py start --url URL --allow-origin ORIGIN` |
| Website URL smoke | Experimental; bounded, read-only, same-origin discovery and objective smoke assertions | `npm run website:smoke -- --url URL --policy POLICY.json` |
| Agent runtime | Experimental; runs one registry agent per stage on the Claude API with policy-gated tools; not yet wired into the full workflow | `python3 scripts/stlc_agent.py run --agent NAME ...` |
| Mobile app | Entry mode defined; execution planned and capability-gated because no device/build adapter exists | Not available yet |
| Dashboard/API | Planned; no service exists | Not available |

### Shared run request

The first shared run-contract CLI accepts a JSON request and writes a normalized JSON report:

```sh
python3 scripts/stlc_run.py --request examples/run-request.website.example.json --output artifacts/stlc-run.json
```

Input and report contracts live in `schemas/run-request.schema.json` and `schemas/run-report.schema.json`. Website mode routes to the bounded Playwright adapter. Requests without an exact allowed origin are blocked. Mobile requests are accepted by the contract and return a structured blocked report until a device worker exists. Repository requests are path-authorization checked; shared-run execution is limited to the bundled demo and requires explicit `approved` and `allow_bundled_demo_execution` policy fields. Arbitrary repository code is not executed.

Run `npm run test:contract` to check the contract validation cases. `examples/run-request.repository.example.json` is the controlled bundled-demo request, and `examples/run-request.mobile.example.json` shows the accepted mobile request shape; it returns `blocked` until a compatible worker is configured.

### Website workflow (URL-only testing)

One command tests an authorized website from its URL alone; no repository, commit or requirements needed:

```sh
python3 scripts/stlc_workflow.py start --url http://localhost:3000/ --allow-origin http://localhost:3000
python3 scripts/stlc_workflow.py status <run_id>     # stage-by-stage progress
python3 scripts/stlc_workflow.py report <run_id>     # human-readable report
python3 scripts/stlc_workflow.py cancel <run_id>     # stops at the next stage boundary
python3 scripts/stlc_workflow.py resume <run_id>     # re-runs only unfinished stages
python3 scripts/stlc_workflow.py list
```

Stages, each checkpointed in `artifacts/workflow-runs/<run_id>/run-state.json`:

| Stage | Output | What happens |
|---|---|---|
| authorize | `policy.json` | Target origin must be passed with `--allow-origin`; otherwise the run is blocked before any browser starts |
| explore | `website-map.json`, `evidence/` | Same-origin crawl; clicks only ARIA tabs/disclosures; runs approved GET searches; records element inventory with verified-unique role/name locators, axe results, console errors, failed requests, 375px overflow, broken links, auth-required (401/403) pages, exclusions |
| design | `test-cases.json` | Navigation, heading, accessibility, responsive, console, broken-link, unknown-route (negative), UI-state, search and requirement cases; each has an oracle (`requirement`, `standard_invariant`, `observed_behavior`, …) |
| agent_design | merged into `test-cases.json` | Optional (`--agents`): `frontend-testing-agent` proposes extra cases; each is validated against the map and policy before it is kept |
| generate / validate | `suite/` | Renders cases to a Playwright suite (checksummed manifest; page text embedded as escaped literals); `--list` validation before execution |
| execute | `execution-results.json` | Fresh browser context per test, one retry; the suite enforces the same origin policy |
| analyze | `defects.json` | Confirmed vs suspected vs flaky vs environment failures; repeated symptoms grouped (site-wide axe rule, route template) |
| agent_review | `agents/test-report-agent/…` | Optional (`--agents`): agent checks each defect against its screenshots; advisory only |
| report | `test-report.json`, `test-report.md` | Counts, defects with reproduction steps and evidence, coverage gaps, deterministic quality gate (`pass` / `fail` / `inconclusive`) |

Useful options: `--fail-on critical,high` (gate severities), `--expectations FILE` (independent expected titles/headings/search results; turns checks into requirement-backed cases), `--search-query TEXT`, `--allow-dependency-origin ORIGIN` (the app's own API or CDN on another origin; blocked requests are listed in the report), `--max-pages`, `--budget-minutes`, `--agents`. Exit codes: 0 gate pass, 1 gate fail, 2 inconclusive/blocked/cancelled, 3 workflow error.

**Browsers, visual baselines and regression**

```sh
# Run on several engines and an emulated phone; checks that do not depend on the engine (axe) run once on the first browser
python3 scripts/stlc_workflow.py start --url URL --allow-origin ORIGIN --browsers chromium,firefox,webkit --device "iPhone 13"

# Visual checks: the first run only proposes screenshots; approving them is an explicit, logged human step
python3 scripts/stlc_workflow.py start --url URL --allow-origin ORIGIN --visual
python3 scripts/stlc_workflow.py approve-baseline <run_id> --approver you --note "release 1.4 look"
python3 scripts/stlc_workflow.py baselines --origin ORIGIN

# Regression: replay the base run's exact suite against today's site; reports new failures, fixes and site changes
python3 scripts/stlc_workflow.py regress <base_run_id>
```

Approved baselines live in `artifacts/baselines/<origin>/<browser>/` with an `approvals.json` audit log; set `STLC_BASELINES_DIR` to keep them elsewhere. A screenshot that differs from its approved baseline by more than `--visual-threshold` (default 0.1% of pixels) is reported as a visual defect with expected, actual and diff images; if the change is intended, approve the new screenshots. Defects list the browsers they occur in and are marked browser-specific when they do not occur everywhere.

**CI and continuous testing** — see [docs/ci-integration.md](docs/ci-integration.md)

```sh
python3 scripts/stlc_workflow.py export-run <run_id> --out .stlc/base-run      # portable, checksummed baseline suite
python3 scripts/stlc_workflow.py ci --event pull_request --pr 42 --sha <sha> \
  --url https://staging.example.com/ --allow-origin https://staging.example.com \
  --base-bundle .stlc/base-run --changed-files changed.txt --impact-map .stlc/impact-map.json --fail-on critical,high
```

`ci` records the commit, reuses the earlier result for a repeated event, cancels an older unfinished run when a PR gets a new commit, replays the bundle's exact suite (narrowed to routes affected by the changed files when an impact map is given; anything unmapped runs everything), and writes a job summary (`$GITHUB_STEP_SUMMARY`). The reusable GitHub Actions workflow `.github/workflows/stlc-website-check.yml` wraps it for application repositories; it has been verified by running its steps locally, not yet on hosted GitHub Actions.

Safety: GET/HEAD only, no form submission except approved GET search, no clicks on controls that could change state, off-origin redirects blocked, auth-required pages reported as gaps. Not covered: logged-in areas, transactional journeys, source-aware component tests.

`npm run test:url-mvp` runs the acceptance suite (roadmap §7A.7) against the labeled fixture in `examples/website-fixture/`, which has seeded defects and a must-never-submit POST form. `npm run test:pipeline` runs the pipeline unit tests.

### Agent runtime (experimental)

`runtime/` turns the specs in `agents/` into runnable agents. For each run it builds the system prompt from `AGENT.md` and the agent's referenced `SKILL.md` files, gives Claude only the tools listed in that agent's `agent.yml` `tools` field, and loops until the agent calls `submit_result`. Every tool call is policy-checked: file tools read only the stage input (`input/`) and the run's own artifacts (`run/`), and `run_website_smoke` targets only origins passed with `--allow-origin`. Turns, tool calls and smoke runs are budgeted. The runtime then cross-checks every evidence path the agent cited: a path that doesn't exist, or that the agent never opened, is listed under `runtime.evidence_check.unverified`.

Setup (the runtime needs the `anthropic` SDK; other CLIs do not):

```sh
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
export ANTHROPIC_API_KEY=...   # or an `ant auth login` profile
.venv/bin/python scripts/stlc_agent.py list                               # agents, tools, skills (no API call)
.venv/bin/python scripts/stlc_agent.py prompt --agent test-report-agent   # assembled system prompt (no API call)
```

Analyze an existing website run report (read-only, no browsing):

```sh
.venv/bin/python scripts/stlc_agent.py run --agent test-report-agent \
  --input-dir artifacts/localhost-3000 --input stlc-run-100.json \
  --task "Analyze this website smoke run: classify each non-passing case and verify it against the screenshots."
```

Let the execution agent run the smoke adapter itself against an authorized origin:

```sh
.venv/bin/python scripts/stlc_agent.py run --agent test-execution-agent \
  --allow-origin http://localhost:3000 --task "Run a smoke test of http://localhost:3000/ and report results."
```

Each run writes `<agent>.result.json` (the agent's structured result plus model, token usage and the evidence check) and `<agent>.transcript.json` (full message history and a tool-call audit log) to `artifacts/agent-runs/<run_id>/`. Exit codes: 0 for `complete` or `ready`, 2 for `blocked`, 1 for `failed`. The default model is `claude-opus-5-5` at `--effort high`, with server-side refusal fallbacks enabled (`--no-fallbacks` turns them off). Live runs are billed to your API account. `npm run test:agents` runs the runtime's unit tests against a scripted client and makes no API calls.

Agents also run as optional stages of the website workflow (`--agents`). `stlc-orchestrator` has no tools, because orchestration stays deterministic code. Agents do not drive the browser directly; they propose cases that the validator and generator turn into executable tests.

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
- `pipeline/`: website workflow (DSL, designer, generator, analyzer, state machine); CLI in `scripts/stlc_workflow.py`; explorer in `scripts/website-explore.mjs`
- `runtime/`: agent runtime (spec loader, policy-gated tools, Claude agent loop); CLI in `scripts/stlc_agent.py`
- `tests/run_demo.py`: runnable HTTP backend and Chromium frontend smoke tests
- `examples/demo-repo/`: minimal example FE + BE app
- `examples/sample-requirements.md`: traceable requirement inputs
- `docs/local-execution.md`: instructions and execution boundaries

## Scope limitations
This is a **deterministic prototype** with an experimental agent runtime. The existing workflows (inspect, plan, smoke, replay) perform no AI inference; only `scripts/stlc_agent.py run` calls a model. Planning uses simple project signals and parsed requirement IDs, not generative test design. Frontend smoke checks HTTP HTML, not browser rendering; interactive E2E, real GitHub API, GitHub Actions, sandboxed external-repo execution, flaky-test triage, and release approval remain future work.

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
