"""Unit tests for the deterministic website pipeline (no browser, no network, no model)."""
import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from pipeline import baselines  # noqa: E402
from pipeline.analyze import analyze, compare_runs, site_changes  # noqa: E402
from pipeline.design import design, merge_proposals, snapshot_name  # noqa: E402
from pipeline.dsl import SNAPSHOT_RE, MapIndex, validate_case  # noqa: E402
from pipeline.generate import projects_for, render_suite  # noqa: E402
from pipeline.workflow import Workflow  # noqa: E402
from runtime.tools import RunContext, ToolError, propose_test_cases  # noqa: E402

O = "http://127.0.0.1:8086"
SEARCH = {"strategy": "role", "role": "searchbox", "name": "Search products"}
TAB = {"strategy": "role", "role": "tab", "name": "Returns"}
SUBSCRIBE = {"strategy": "role", "role": "button", "name": "Subscribe"}
NAV = {"strategy": "role", "role": "link", "name": "Catalog"}


def site_map(status="completed"):
    el = lambda loc, safety: {"role": loc["role"], "name": loc["name"], "locator": loc, "safety": safety}
    return {
        "run_id": "r", "status": status, "target": {"url": f"{O}/store", "origin": O},
        "browser": {"name": "chromium", "version": "x", "viewport": "1280x720", "mobile_viewport": "375x812"},
        "states": [
            {"id": "S001", "kind": "page", "status": "explored", "url": f"{O}/store", "http_status": 200,
             "elements": [el(SEARCH, "search_input"), el(SUBSCRIBE, "unsafe"), el(NAV, "navigate")]},
            {"id": "S002", "kind": "page", "status": "explored", "url": f"{O}/help", "http_status": 200, "elements": [el(TAB, "toggle")]},
            {"id": "S003", "kind": "page", "status": "explored", "url": f"{O}/missing", "http_status": 404, "elements": []},
        ],
        "transitions": [{"from": "S002", "to": "S004", "action": {"type": "toggle", "locator": TAB},
                         "observed": {"attribute": "aria-selected", "before": "false", "after": "true"}}],
        "broken_links": [{"from": f"{O}/store", "to": f"{O}/missing", "text": "Old", "status": 404}],
        "search": {"exercised": [{"from_state": "S001", "input": SEARCH, "query": "pen", "h1": ["Results"]}]},
        "coverage": {"limitations": []}, "exclusions": [],
    }


def case(**kw):
    base = {"id": "AGT-001", "title": "t", "kind": "exploratory", "priority": "P2", "severity_if_failed": "medium",
            "target_url": f"{O}/store", "steps": [{"op": "goto", "url": f"{O}/store"}],
            "assertions": [{"type": "title_nonempty"}], "oracle": {"type": "standard_invariant", "ref": "x", "confidence": "high"}}
    base.update(kw)
    return base


class DslTests(unittest.TestCase):
    def setUp(self):
        self.index = MapIndex(site_map(), [O])

    def test_valid_case_passes(self):
        self.assertEqual(validate_case(case(), self.index), [])

    def test_policy_violations_are_rejected(self):
        bad = {
            "unauthorized origin": case(steps=[{"op": "goto", "url": "https://evil.test/"}]),
            "click unsafe control": case(steps=[{"op": "goto", "url": f"{O}/store"}, {"op": "click", "locator": SUBSCRIBE}]),
            "fill non-search": case(steps=[{"op": "goto", "url": f"{O}/store"}, {"op": "fill", "locator": NAV, "value": "x"}]),
            "unobserved locator": case(steps=[{"op": "goto", "url": f"{O}/store"}, {"op": "click", "locator": {"role": "link", "name": "Nope"}}]),
            "locator on wrong page": case(steps=[{"op": "goto", "url": f"{O}/store"}, {"op": "click", "locator": TAB}]),
            "missing oracle": case(oracle=None),
            "no goto first": case(steps=[{"op": "click", "locator": NAV}]),
            "non-aria attribute": case(assertions=[{"type": "attribute_equals", "locator": NAV, "attribute": "onclick", "value": "x"}]),
            "unknown field": case(script="alert(1)"),
        }
        for label, c in bad.items():
            self.assertNotEqual(validate_case(c, self.index), [], label)

    def test_rendering_escapes_untrusted_strings(self):
        evil = "x\"); require('child_process').exec('rm -rf /'); (\""
        tc = {"cases": [case(title=evil, assertions=[{"type": "title_equals", "value": evil}])]}
        spec, _ = render_suite(tc, [O], [], 5000)
        self.assertIn(json.dumps(evil), spec)
        code_outside_strings = re.sub(r'"(?:[^"\\]|\\.)*"', '""', spec)  # drop every double-quoted literal
        self.assertNotIn("child_process", code_outside_strings)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "s.mjs"
            path.write_text(spec)
            check = subprocess.run(["node", "--check", str(path)], capture_output=True, text=True)
            self.assertEqual(check.returncode, 0, check.stderr)


class DesignAnalyzeTests(unittest.TestCase):
    def setUp(self):
        self.map = site_map()
        self.cases = design(self.map, {"search": {"query": "pen", "expected_heading": "Results for pen"},
                                       "independent_expectations": {"/store": {"title": "Store"}}})
        self.by_kind = {}
        for c in self.cases["cases"]:
            self.by_kind.setdefault(c["kind"], []).append(c)

    def test_design_covers_kinds_with_oracles(self):
        for kind in ("navigation", "heading", "accessibility", "responsive", "console", "broken_link", "negative", "ui_state", "search", "requirement"):
            self.assertIn(kind, self.by_kind, kind)
        self.assertEqual(len(self.by_kind["navigation"]), 2)  # 404 page is not a navigation target
        self.assertEqual(self.by_kind["search"][0]["oracle"]["type"], "requirement")
        self.assertEqual(self.by_kind["requirement"][0]["oracle"]["type"], "requirement")
        index = MapIndex(self.map, [O])
        for c in self.cases["cases"]:
            self.assertEqual(validate_case(c, index), [], c["id"])

    def _execution(self, statuses):
        out = []
        for c in self.cases["cases"]:
            s = statuses.get(c["id"], "passed")
            attempts = [{"status": "failed", "duration_ms": 1, "error": "Expected: < 400\nReceived:   404"}] * 2 if s == "failed" else \
                       [{"status": "failed", "duration_ms": 1, "error": "x"}, {"status": "passed", "duration_ms": 1, "error": ""}] if s == "flaky" else \
                       [{"status": "timedOut", "duration_ms": 1, "error": "page.goto: net::ERR_CONNECTION_REFUSED"}] * 2 if s == "blocked" else \
                       [{"status": "passed", "duration_ms": 1, "error": ""}]
            out.append({"case_id": c["id"], "status": s, "attempts": attempts, "evidence": []})
        return {"cases": out}

    def _analyze(self, statuses, website_map=None):
        return analyze(self.cases, self._execution(statuses), website_map or self.map, {"run_id": "r"})

    def test_all_pass_gate_passes(self):
        _, report = self._analyze({})
        self.assertEqual(report["quality_gate"]["decision"], "pass")

    def test_confirmed_high_defect_fails_gate(self):
        link = self.by_kind["broken_link"][0]["id"]
        defects, report = self._analyze({link: "failed"})
        self.assertEqual(report["quality_gate"]["decision"], "fail")
        self.assertEqual(defects["defects"][0]["classification"], "confirmed_defect")
        self.assertIn("404", defects["defects"][0]["actual_summary"])

    def test_console_failure_is_only_suspected_and_low(self):
        cons = self.by_kind["console"][0]["id"]
        defects, report = self._analyze({cons: "failed"})
        self.assertEqual(defects["defects"][0]["classification"], "suspected_defect")
        self.assertEqual(report["quality_gate"]["decision"], "pass")
        self.assertTrue(report["quality_gate"]["warnings"])

    def test_flaky_and_blocked_are_not_defects_and_blocked_mandatory_is_inconclusive(self):
        nav = self.by_kind["navigation"][0]["id"]
        resp = self.by_kind["responsive"][0]["id"]
        defects, report = self._analyze({nav: "blocked", resp: "flaky"})
        self.assertEqual(defects["defects"], [])
        self.assertEqual({o["classification"] for o in defects["non_defect_failures"]}, {"environment_failure", "flaky_test"})
        self.assertEqual(report["quality_gate"]["decision"], "inconclusive")

    def test_partial_exploration_never_passes(self):
        _, report = self._analyze({}, site_map(status="partial"))
        self.assertEqual(report["quality_gate"]["decision"], "inconclusive")

    def test_duplicate_failures_are_fingerprinted_once(self):
        nav = self.by_kind["navigation"][0]
        dup = dict(nav, id="NAV-999")
        self.cases["cases"].append(dup)
        defects, _ = self._analyze({nav["id"]: "failed", "NAV-999": "failed"})
        self.assertEqual(len(defects["defects"]), 1)
        self.assertEqual(len(defects["defects"][0]["occurrences"]), 2)

    def test_merge_proposals_keeps_valid_rejects_invalid(self):
        good = case(id="AGT-010", kind="search", steps=[{"op": "goto", "url": f"{O}/store"}, {"op": "fill", "locator": SEARCH, "value": "pen"}])
        bad = case(id="AGT-011", steps=[{"op": "goto", "url": f"{O}/store"}, {"op": "click", "locator": SUBSCRIBE}])
        merged = merge_proposals(self.cases, [good, bad], MapIndex(self.map, [O]), "frontend-testing-agent")
        self.assertIn("AGT-010", [c["id"] for c in merged["cases"]])
        self.assertEqual(merged["exclusions"][0]["case"], "AGT-011")


class ProposalToolTests(unittest.TestCase):
    def test_tool_validates_against_map_and_persists_accepted(self):
        with tempfile.TemporaryDirectory() as tmp:
            inp = Path(tmp) / "in"
            inp.mkdir()
            (inp / "website-map.json").write_text(json.dumps(site_map()))
            ctx = RunContext(run_id="r", run_dir=Path(tmp) / "out", input_dir=inp, authorization={"allowed_origins": [O]})
            out = json.loads(propose_test_cases(ctx, {"cases": [
                case(id="AGT-001", steps=[{"op": "goto", "url": f"{O}/help"}, {"op": "click", "locator": {"role": "tab", "name": "Returns"}}],
                     assertions=[{"type": "attribute_equals", "locator": {"role": "tab", "name": "Returns"}, "attribute": "aria-selected", "value": "true"}]),
                case(id="AGT-002", steps=[{"op": "goto", "url": "https://evil.test/"}]),
            ]}))
            self.assertEqual(out["accepted"], ["AGT-001"])
            self.assertEqual(out["rejected"][0]["id"], "AGT-002")
            stored = json.loads((ctx.run_dir / "proposed-cases.json").read_text())
            self.assertEqual([c["id"] for c in stored["cases"]], ["AGT-001"])
            with self.assertRaises(ToolError):
                propose_test_cases(ctx, {"cases": [case(id=f"AGT-1{i:02d}") for i in range(11)]})


class Phase4Tests(unittest.TestCase):
    def test_projects_primary_first_and_devices_named(self):
        self.assertEqual(projects_for(None), [{"name": "chromium", "device": "Desktop Chrome"}])
        ps = projects_for({"browsers": ["webkit", "firefox"], "devices": ["iPhone 13"]})
        self.assertEqual([p["name"] for p in ps], ["webkit", "firefox", "device-iphone-13"])

    def test_config_renders_projects_and_baseline_template(self):
        tc = {"cases": [case(scope="primary")]}
        spec, config = render_suite(tc, [O], [], 5000, {"browsers": ["chromium", "firefox"]}, "http_127_0_0_1_8086")
        self.assertIn('{ name: "firefox", use: { ...devices["Desktop Firefox"] } }', config)
        self.assertIn("process.env.STLC_BASELINE_ROOT", config)
        # portable: no machine-specific paths, packages imported by name
        for text in (spec, config):
            self.assertNotIn(str(ROOT), text)
            self.assertNotIn("file://", text)
        self.assertIn("from '@playwright/test'", spec)
        self.assertIn("updateSnapshots: 'none'", config)
        self.assertIn("'primary-project-only'", spec)

    def test_snapshot_names_are_stable_and_safe(self):
        for url in [f"{O}/", f"{O}/products/notebook", f"{O}/search?q=a b&x=<script>"]:
            name = snapshot_name(url)
            self.assertRegex(name, SNAPSHOT_RE)
            self.assertNotIn("_", name)
            self.assertEqual(name, snapshot_name(url))
        self.assertNotEqual(snapshot_name(f"{O}/search?q=a"), snapshot_name(f"{O}/search?q=b"))

    def test_visual_cases_use_approved_baseline_oracle(self):
        cases = design(site_map(), None, {"max_diff_ratio": 0.001})["cases"]
        vis = [c for c in cases if c["kind"] == "visual"]
        self.assertEqual(len(vis), 2)
        self.assertTrue(all(c["oracle"]["type"] == "approved_baseline" for c in vis))
        self.assertFalse([c for c in design(site_map())["cases"] if c["kind"] == "visual"])

    def test_compare_runs_and_site_changes(self):
        base = {"cases": [{"case_id": "A", "project": "chromium", "status": "passed"}, {"case_id": "B", "project": "chromium", "status": "failed"},
                          {"case_id": "C", "project": "chromium", "status": "failed"}, {"case_id": "X", "project": "webkit", "status": "skipped", "skip_reason": "primary-project-only"}]}
        cur = {"cases": [{"case_id": "A", "project": "chromium", "status": "failed"}, {"case_id": "B", "project": "chromium", "status": "passed"},
                         {"case_id": "C", "project": "chromium", "status": "failed"}]}
        diff = compare_runs(base, cur)
        self.assertEqual((diff["new_failures"], diff["fixed"], diff["still_failing"], diff["not_comparable"]),
                         (["A [chromium]"], ["B [chromium]"], ["C [chromium]"], []))
        m2 = site_map()
        m2["states"][0]["http_status"] = 500
        m2["states"].pop(1)
        sc = site_changes(site_map(), m2)
        self.assertEqual(sc["removed_pages"], [f"{O}/help"])
        self.assertEqual(sc["status_changed"], [f"{O}/store: 200 -> 500"])

    def test_baseline_approval_copies_and_logs(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp) / "run"
            (run / "visual" / "proposed" / "chromium").mkdir(parents=True)
            (run / "visual" / "proposed" / "chromium" / "store.png").write_bytes(b"png")
            (run / "visual" / "proposed" / "chromium" / "help.png").write_bytes(b"png2")
            store = Path(tmp) / "store"
            self.assertEqual(baselines.available(O, store), {})
            approved = baselines.approve(run, O, names=["store.png"], approver="qa", root=store)
            self.assertEqual([a["name"] for a in approved], ["store.png"])
            self.assertEqual(baselines.available(O, store), {"chromium": ["store.png"]})
            log = json.loads((baselines.store_dir(O, store) / "approvals.json").read_text())
            self.assertEqual(log[0]["approver"], "qa")

    def test_browser_specific_failure_is_labeled(self):
        cases = design(site_map())
        nav = next(c for c in cases["cases"] if c["kind"] == "navigation")
        execution = {"cases": [{"case_id": c["id"], "project": p, "status": "passed", "attempts": [], "evidence": []}
                               for c in cases["cases"] for p in ("chromium", "webkit") if c["id"] != nav["id"]]}
        fail = [{"status": "failed", "duration_ms": 1, "error": "expect(x) Received: 500"}] * 2
        execution["cases"] += [{"case_id": nav["id"], "project": "chromium", "status": "passed", "attempts": [], "evidence": []},
                               {"case_id": nav["id"], "project": "webkit", "status": "failed", "attempts": fail, "evidence": []}]
        defects, report = analyze(cases, execution, site_map(), {"run_id": "r"})
        d = defects["defects"][0]
        self.assertEqual((d["projects"], d["browser_scope"]), (["webkit"], "browser-specific"))
        self.assertIn("[webkit only]", d["title"])
        self.assertEqual(report["matrix"]["per_project"]["webkit"]["failed"], 1)


class WorkflowStateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.runs = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_unauthorized_target_blocks_with_inconclusive_report(self):
        wf = Workflow.create({"url": "https://example.com/", "allowed_origins": [O]}, runs_dir=self.runs)
        st = wf.run()
        self.assertEqual(st["status"], "blocked")
        self.assertEqual(st["stages"]["authorize"]["status"], "blocked")
        self.assertEqual(st["stages"]["explore"]["status"], "pending")
        self.assertEqual(json.loads((wf.dir / "test-report.json").read_text())["quality_gate"]["decision"], "inconclusive")

    def test_resume_skips_completed_stages_and_cancel_stops(self):
        calls = []

        class Fake(Workflow):
            fail_once = True

            def __getattribute__(self, name):
                if name.startswith("stage_"):
                    stage = name[6:]

                    def run():
                        calls.append(stage)
                        if stage == "execute" and Fake.fail_once:
                            Fake.fail_once = False
                            raise RuntimeError("runner crashed")
                        (self.dir / f"{stage}.out").write_text("ok")
                        return [f"{stage}.out"]
                    return run
                return super().__getattribute__(name)

        wf = Fake.create({"url": f"{O}/", "allowed_origins": [O]}, runs_dir=self.runs)
        self.assertEqual(wf.run()["status"], "failed")
        self.assertEqual(calls, ["authorize", "explore", "design", "generate", "validate", "execute"])
        calls.clear()
        self.assertEqual(wf.run()["status"], "completed")
        self.assertEqual(calls, ["execute", "analyze", "report"])  # completed stages not re-run; agent stages skipped

        wf2 = Fake.create({"url": f"{O}/", "allowed_origins": [O]}, runs_dir=self.runs)
        wf2.cancel()
        self.assertEqual(wf2.run()["status"], "cancelled")


if __name__ == "__main__":
    unittest.main()
