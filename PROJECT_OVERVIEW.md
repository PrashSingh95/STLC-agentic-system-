# STLC Agentic System: Project Overview

> **Last updated:** 2026-12-14
> **Branch note:** the browser matrix, visual baselines, URL regression and CI features (Phase 4 and Phase 7) are on
> the `changes` branch and not yet merged into `main`. They are marked **(pending merge)** below.
> **Keep this file current:** see [How to keep this file up to date](#how-to-keep-this-file-up-to-date) at the end.

This file explains what the system does, which testing problems it addresses, and how a tester uses it day to day.
For exact commands and options, see the [README](README.md). For CI setup, see [docs/ci-integration.md](docs/ci-integration.md).

---

## 1. What we have built

### Status labels used here

| Label | Meaning |
|---|---|
| ✅ Verified | Built and proven by automated tests that run in a real browser |
| 🟡 Implemented | Built and unit-tested, but not yet proven in its real environment |
| ⛔ Blocked | Designed, but needs something this machine does not have yet |
| ⬜ Planned | Not started |

### Website testing from a URL ✅ Verified

You give it the address of a site you're allowed to test. In one command it:

1. **Checks permission.** It only tests origins you list with `--allow-origin`. Anything else is refused before a browser opens.
2. **Explores the site** like a careful user. It follows links, opens tabs and show/hide sections, runs approved searches, and records every page, button and form it finds.
3. **Never changes data.** It does not submit forms (except approved searches), click buttons such as "Buy" or "Delete", or follow redirects to other sites.
4. **Designs test cases.** Each check says what "correct" is based on: a requirement you supplied, a universal rule (such as "links must not be broken"), or just what the site did before.
5. **Writes real Playwright tests** and runs each one in a fresh browser, retrying once to separate real failures from flaky ones.
6. **Checks for common problems on every page:**
   - pages that fail to load
   - missing titles or main headings
   - broken internal links
   - accessibility violations (axe)
   - layout overflowing on phone-width screens
   - console errors
   - unknown routes that wrongly return "OK"
7. **Sorts the failures** into confirmed defects, suspected defects, flaky tests and environment problems, and groups repeats (one site-wide issue is one defect, not 40).
8. **Gives a verdict** (quality gate): **pass**, **fail** or **inconclusive**, with a readable report, screenshots and traces.

Progress is saved after every step, so a run can be checked (`status`), stopped (`cancel`) or continued (`resume`).

### Requirement checks ✅ Verified

Give it an expectations file (expected titles, headings, search results) and those checks become requirement-backed.
A failure then counts as a confirmed defect rather than an observation.

### Several browsers and phones (pending merge) ✅ Verified

The same tests run on Chromium, Firefox, WebKit (Safari's engine) and emulated phones such as iPhone 13. The report
shows results per browser and labels defects that occur in only some browsers.

### Visual checks against approved screenshots (pending merge) ✅ Verified

The first run only *proposes* screenshots. A person approves them (`approve-baseline`), and that approval is logged.
Later runs flag any page that looks different, with expected, actual and difference images.

### Regression runs (pending merge) ✅ Verified

`regress` re-runs the exact same tests from an earlier run against today's site. It reports what newly broke, what
got fixed, and which pages appeared, disappeared or changed status.

### CI integration (pending merge) 🟡 Implemented

- The `ci` command runs checks from pull requests, pushes and nightly schedules.
- It records the commit on each run and doesn't repeat work for a repeated event.
- A newer commit on a pull request cancels the older unfinished check.
- A pull request can run only the tests for the parts of the site its code changes touch.
- A reusable GitHub Actions workflow wraps all of this.
- **Not yet run on GitHub's own runners;** verified locally only.

### AI agents 🟡 Implemented

Seven agent definitions (`agents/`) can now run on Claude through the agent runtime. Each agent:
- gets only the tools listed for it
- can only read its own run's files
- has a limited number of steps
- has every piece of evidence it cites checked to confirm it exists and was actually opened

Inside a website run (`--agents`), agents can:
- propose extra test cases, which are checked against the site map before they're used
- review defects against their screenshots (advisory only; they can't change the verdict)

**Needs a valid Anthropic API key, and hasn't been run live yet.**

### Not available yet

| Capability | Status | What it needs |
|---|---|---|
| Testing a code repository (other than the bundled demo) in isolation | ⛔ Blocked | Docker running |
| Component tests from source code | ⛔ Blocked | The repository testing above |
| Android app testing | ⛔ Blocked | Android SDK, emulator, Maestro |
| iOS app testing | ⛔ Blocked | Xcode and simulators |
| Logged-in areas, checkout and other transactional journeys | ⬜ Planned | Approved test accounts and test-environment rules |
| Defect history across runs; issue-tracker export | ⬜ Planned | — |
| Dashboard or REST API | ⬜ Planned | — |

---

## 2. What problems this solves

| Problem testers face | How the system handles it |
|---|---|
| Writing smoke tests for every page by hand takes days and goes stale | Exploration finds the pages and generates the tests automatically; a re-run picks up new pages |
| "Did anything break since the last release?" takes a full manual pass | `regress` replays the same tests and lists only what changed: new failures, fixes, added or removed pages |
| Automated tools report things that aren't really bugs | Every check states what it's judged against; console errors and "differs from last time" stay **suspected** until confirmed |
| One site-wide problem shows up as 40 separate failures | Repeats are grouped: one accessibility rule failing on 40 pages is one defect with 40 occurrences |
| Flaky tests waste triage time | Each failure is retried; a check that passes on retry is labeled **flaky**, not a defect |
| A test tool might break the site it tests (orders, emails, deleted records) | Read-only by design: only GET requests, no form submission, risky buttons never clicked, every blocked action logged |
| Testing the wrong or a production site by mistake | Only explicitly allowed origins are reached; anything else is blocked and reported |
| "Works in Chrome" bugs reach Safari or Firefox users | The browser matrix runs the same tests everywhere and labels browser-specific failures |
| Visual changes slip through because nobody compares screenshots | Approved screenshots plus automatic comparison with diff images |
| Pages that need a login get wrongly reported as broken | 401 and 403 pages are listed as "needs credentials", not as defects |
| Long CI runs on every small PR | Targeted runs cover only the routes a change touches, and fall back to everything when unsure |
| A green report that silently skipped half the site | Coverage gaps are always listed. A partial run, blocked page or skipped required check can never produce **pass**; it's **inconclusive** |
| Reports nobody can reproduce | Every defect has numbered reproduction steps, expected vs actual, screenshots and a Playwright trace |

---

## 3. How it helps testers

### Your first run on a site

```sh
python3 scripts/stlc_workflow.py start --url https://staging.example.com/ --allow-origin https://staging.example.com
python3 scripts/stlc_workflow.py report <run_id>
```

If the site calls its own API on another address, add `--allow-dependency-origin https://api.staging.example.com`.
Otherwise pages may load without their data; the report warns you when this happens.

### Reading the report: what to act on first

1. **Quality gate:** **FAIL** means at least one confirmed defect at a blocking severity (critical or high by default).
2. **Confirmed defects:** a universal rule or one of your requirements was broken. These are real. Each has steps, expected vs actual, and a screenshot.
3. **Suspected defects:** worth a look, but judge them yourself. Example: a console error that may be intended behavior.
4. **Flaky and environment failures:** not product bugs. Check them if they keep happening.
5. **Coverage gaps:** what wasn't tested (logged-in pages, forms not submitted, blocked origins). This is where your manual testing is still needed.

### Real example: the local app at localhost:3000 (2026-12-08)

One run explored 40 pages and ran 201 checks. It found 4 grouped defects:
- a site-wide color-contrast problem (40 pages)
- a missing `<h1>` on `/categories`
- a missing `<h1>` on all 8 `/category/*` pages (one shared template)
- one suspected item: a `401` from the logged-in-status API, which is expected for visitors

Triaging this took minutes, not a manual pass over 40 pages.

### Turning observations into requirements

Write the expected titles, headings and search results in an expectations file (see
`examples/website-fixture/expected-behavior.json`) and pass `--expectations FILE`. Those checks then confirm or
reject behavior against *your* specification instead of "what the site did last time".

### Before and after a release (pending merge)

```sh
python3 scripts/stlc_workflow.py regress <last_good_run_id>
```

The report shows only the differences, so you know exactly what to retest by hand.

### Cross-browser and visual checks (pending merge)

```sh
python3 scripts/stlc_workflow.py start --url URL --allow-origin ORIGIN --browsers chromium,firefox,webkit --device "iPhone 13" --visual
python3 scripts/stlc_workflow.py approve-baseline <run_id> --approver <your-name> --note "approved look for release X"
```

Approving screenshots is your decision. The system never approves them for you.

### On every pull request (pending merge)

Once the CI workflow is set up (see [docs/ci-integration.md](docs/ci-integration.md)), each PR gets a check with a
summary on the PR page. You review the summary instead of re-running smoke tests by hand.

### What still needs a human tester

- Logged-in journeys, payments and anything that changes data
- Judging business rules and content the system has no specification for
- Deciding whether a suspected defect or a visual change is intended
- Exploratory testing beyond what the automated exploration reaches. The report's coverage gaps point you there.

---

## How to keep this file up to date

Update this file in the same change whenever a feature is added, changed or removed, or its status changes (for example, from blocked to implemented):

1. Change the **Last updated** date at the top.
2. Update section 1 (the feature and its status label), section 2 if it solves a new problem, and section 3 if testers use it differently.
3. Remove the **(pending merge)** markers once the `changes` branch is merged into `main`.
4. Add a line to the update log below.

The detailed source of truth for each item's status remains [docs/stlc/implementation-backlog.md](docs/stlc/implementation-backlog.md).

### Update log

| Date | Change |
|---|---|
| 2026-12-14 | File created. Covers URL website workflow, requirement checks, agent runtime, browser matrix, visual baselines, regression and CI integration (the last four pending merge into `main`) |
