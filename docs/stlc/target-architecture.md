# STLC target architecture (incremental)

## Current integration boundary

Keep the existing Python CLI, YAML registry, agent/skill definitions, and Node/Playwright browser tooling. The URL path is a standalone deterministic CLI workflow; repository analysis remains optional and is not invoked for URL runs. The first slice shares Playwright, the existing report-artifact convention, and repository policy documentation. It does not introduce a service, database, queue, dashboard, or mobile runtime.

The workflow entry now accepts three modes: `repository`, `website_url`, and `mobile_app`. Each has its own intake requirements; optional requirements and a test-scope request are gathered after routing. With no explicit scope, the workflow selects a safe smoke scope and reports that default. A repository may include a deployed URL for combined source-aware and browser testing. Mobile input is routed through a capability check and remains blocked until a compatible worker/adapter exists.

The first executable contract is `schemas/run-request.schema.json` → `scripts/stlc_run.py` → `schemas/run-report.schema.json`. Website mode invokes the Playwright adapter. Mobile mode validates then returns a blocked report until a worker is configured. Repository mode checks the requested local path against `authorization.allowed_paths` and can execute only the bundled demo with explicit dual authorization; other repositories remain read-only inspect/plan targets in the legacy CLI. Scope defaults to `safe_smoke` and the report records whether it was requested or defaulted.

```mermaid
flowchart LR
  CLI[website:smoke CLI] --> P[Exact-origin policy]
  P --> B[Isolated Playwright context]
  B --> D[Bounded same-origin discovery]
  D --> E[Page assertions and screenshots]
  E --> R[JSON closure report]
```

## Run boundary

- Input: HTTP(S) target URL and a policy JSON with exact `allowed_origins`, bounded `max_pages`, `max_depth`, and `timeout_ms`.
- Network: only requests whose origin exactly matches the authorized origin are allowed. Off-origin redirects, frames, scripts, images, and links are blocked by browser routing.
- Actions: navigate/read rendered document only; do not submit forms or click action controls.
- Output: run ID, time, target, policy bounds, inspected page details, objective assertions, suspected/inconclusive findings, screenshot references, and limitations.
- Oracle discipline: title, heading, and successful HTTP response are objective invariants. The runner does not infer business correctness from observed behavior.
- Failure state: denied policy is rejected before browser startup; inaccessible pages and failed objective checks produce blocked/inconclusive results, never a pass.

## Next architecture increments

1. Add an independently specified website fixture with known-good and seeded broken-navigation behavior; verify route/state discovery and evidence.
2. Add a versioned website map, test cases, manifest, and deterministic replay contract.
3. Add tests for authorization denial, cross-origin redirects, read-only behavior, time/page limits, report redaction, and cleanup.
4. Connect the run/report contract to existing SDLC workflows only after boundary schemas and policy semantics are stable.
5. Add repository/backend and mobile adapters when compatible isolated workers are available; report unsupported capabilities explicitly.

The broader target keeps deterministic workflow state and authorization outside language-model decisions. Agents may analyze bounded evidence, while typed tools and workers perform scoped actions. Release approval remains owned by existing SDLC policy.
