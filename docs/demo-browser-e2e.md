# Local browser E2E with Playwright

## Scope
Target only the intentionally bundled demo server listening at `127.0.0.1:8085`. No external repository code or production target is executed by this workflow.

## CI runner compatibility

The GitHub Actions workflow pins `runs-on: ubuntu-24.04`. The repository uses Playwright 1.58.2, whose Chromium dependency installer fails on the Ubuntu 26.04 image currently selected by `ubuntu-latest`. Keep the runner pinned until Playwright and its browser dependencies are upgraded and verified on a newer Ubuntu image.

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

Run `npm run test:url-mvp` for the separate local storefront fixture. It validates URL authorization, route discovery, seeded defect evidence, redirect blocking, page/time budgets, cleanup, and suite replay. CI runs both browser suites.

## Evidence
JUnit XML, HTML report, traces/screenshots/videos on failures are under `artifacts/` or Playwright test-output. Paths are ignored by git. Checks map to sample requirement IDs, and CI uploads artifacts for failures.

## Boundaries
This is deterministic test automation, not LLM-driven generation. A new application should have a dedicated test configuration, explicit localhost/staging allowlist and reviewed execution permission before scripts are run.
