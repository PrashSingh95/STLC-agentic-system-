# Local browser E2E with Playwright

## Scope
Target only the intentionally bundled demo server listening at `127.0.0.1:8085`. No external repository code or production target is executed by this workflow.

## First-time setup

```bash
npm install --no-audit --no-fund
npx playwright install chromium
```

## Run

```bash
npm run test:browser
```

The Playwright webServer config automatically starts the demo server and stops it after tests. Run `npm run test:browser:headed` to watch the browser locally.

## Evidence
JUnit XML, HTML report, traces/screenshots/videos on failures are under `artifacts/` or Playwright test-output. Paths are ignored by git. Checks map to sample requirement IDs, and CI uploads artifacts for failures.

## Boundaries
This is deterministic test automation, not LLM-driven generation. A new application should have a dedicated test configuration, explicit localhost/staging allowlist and reviewed execution permission before scripts are run.
