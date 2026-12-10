# CI integration (website mode)

Run the STLC website check from your application's CI, on pull requests, pushes and a schedule. The check runs
against a deployed test environment that you are authorized to test (staging or a preview). It never targets
production unless you point it there.

**Verification status:** the `ci` command, run bundles, targeted selection, the exit codes and the workflow's shell
steps are verified locally (`npm run test:ci`, `tests/url-mvp/ci.spec.mjs`, plus a local run of the workflow script with
GitHub-style environment variables). The reusable workflow has **not yet been run on hosted GitHub Actions**; do one
manual run (`workflow_dispatch`) before relying on it.

## 1. One-time setup in your app repository

1. Deploy the app to a test environment, for example `https://staging.example.com`.
2. Run a full check locally (or in a first CI run) and keep its suite as the regression baseline:

   ```sh
   python3 scripts/stlc_workflow.py start --url https://staging.example.com/ --allow-origin https://staging.example.com
   python3 scripts/stlc_workflow.py export-run <run_id> --out ../your-app/.stlc/base-run
   ```

   Commit `.stlc/base-run/` to the app repo. It holds checksummed JSON and the generated Playwright suite; no
   screenshots or secrets. Re-export it when you intentionally change the site.
3. Optional: copy `examples/impact-map.example.json` to `.stlc/impact-map.json` and map your source folders to routes.
   PRs then run only the cases for the routes they touch. Any changed file that the map does not cover makes the run
   fall back to the full suite.

## 2. Caller workflow (in your app repository)

```yaml
# .github/workflows/stlc.yml
name: STLC
on:
  pull_request:
  push:
    branches: [main]
  schedule:
    - cron: "0 2 * * *"        # nightly regression
permissions:
  contents: read
jobs:
  website:
    uses: PrashSingh95/STLC-agentic-system-/.github/workflows/stlc-website-check.yml@main
    with:
      url: https://staging.example.com/
      allow_origin: https://staging.example.com
      allow_dependency_origins: https://api.staging.example.com   # the app's own API/CDN, if any
      browsers: chromium,firefox,webkit
      fail_on: critical,high
      base_bundle_path: .stlc/base-run           # regression mode; omit for a fresh full run each time
      impact_map_path: .stlc/impact-map.json     # targeted PR runs; omit to always run the full suite
```

Pin `@main` to a tag or commit SHA of this repository for reproducible CI.

## 3. What each event does

| Event | Behavior |
|---|---|
| `pull_request` | Records the PR head SHA on the run. With a base bundle it replays the same checksummed suite, optionally narrowed to changed routes; a newer commit on the PR cancels the older in-progress check (`concurrency`) |
| `push` | Same, recorded as trigger `commit` |
| `schedule` | Full regression against the base bundle; reports new failures, fixes and site changes (pages added/removed, status changes) |
| `workflow_dispatch` | Manual run in this repository with `url` and `allow_origin` |

The job summary shows the gate, counts, selection, regression delta and top defects. Reports, failure screenshots and
diffs are uploaded as the `stlc-website-check` artifact (traces excluded to keep it small).

## 4. Exit codes and the job result

| `ci` exit | Meaning | Job |
|---|---|---|
| 0 | Gate pass | success |
| 1 | Gate fail: a confirmed defect at a `fail_on` severity | failure |
| 2 | Inconclusive or blocked: target unreachable or denied, partial exploration, mandatory case blocked | failure, unless `fail_on_inconclusive: false` |
| 3 | Workflow error or invalid input, such as a missing bundle or a bundle recorded on a different origin | failure |

## 5. Deduplication and supersession

- `ci` derives an event key from event, repo, PR, SHA, URL, base bundle, selection inputs, browsers and gate settings.
  A repeated key reuses the existing run and its result without re-executing. A run that crashed or was cancelled is
  re-executed. This index lives in `artifacts/workflow-runs/ci-events.json`, so it applies on a persistent or
  self-hosted runner. Hosted runners start clean, so there each job is new, and GitHub's own re-run button is the
  explicit way to repeat.
- On a PR, a new head SHA cancels the older in-progress run: GitHub `concurrency` on hosted runners, and the event
  index (cancel marker) on persistent runners.

## 6. Limits

- A regression bundle replays the origin it was recorded on. Per-PR preview URLs on different domains need a full run
  (omit `base_bundle_path`).
- Repository-mode CI (checking out and testing the app's source at the pinned SHA) needs isolated execution
  (backlog STLC-13), which is not implemented yet.
- Visual checks are not exposed by the reusable workflow yet. Locally, `STLC_BASELINES_DIR` can point at a baseline
  folder committed in the app repo. Approving baselines is always an explicit local step (`approve-baseline`).
