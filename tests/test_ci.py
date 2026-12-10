"""Phase 7 unit tests: bundles, targeted selection, event deduplication and PR supersession (no browser)."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from pipeline import ci  # noqa: E402
from pipeline.workflow import STAGES, Workflow, _write_json  # noqa: E402

O = "http://127.0.0.1:8086"
CASES = {"cases": [
    {"id": "NAV-001", "kind": "navigation", "target_url": f"{O}/store"},
    {"id": "NAV-002", "kind": "navigation", "target_url": f"{O}/help"},
    {"id": "NAV-003", "kind": "navigation", "target_url": f"{O}/category/pens"},
    {"id": "NAV-004", "kind": "navigation", "target_url": f"{O}/categories"},
    {"id": "NEG-005", "kind": "negative", "target_url": f"{O}/__missing"},
    {"id": "NAV-006", "kind": "navigation", "target_url": f"{O}/"},
]}
IMPACT = {"rules": [{"files": ["src/category/**"], "routes": ["/category"]}, {"files": ["src/help/*"], "routes": ["/help"]}],
          "always_routes": ["/"], "always_kinds": ["negative"]}


class SelectionTests(unittest.TestCase):
    def test_targeted_selection_by_route_prefix(self):
        s = ci.select_cases(CASES, ["src/category/List.tsx"], IMPACT)
        self.assertEqual(s["mode"], "targeted")
        # /category/pens matches the /category prefix; /categories does not; "/" is exact; negative always runs
        self.assertEqual(s["selected"], ["NAV-003", "NEG-005", "NAV-006"])

    def test_unmapped_files_fall_back_to_full_suite(self):
        s = ci.select_cases(CASES, ["src/help/a.ts", "package.json"], IMPACT)
        self.assertEqual((s["mode"], len(s["selected"])), ("full", 6))
        self.assertEqual(s["unmatched_files"], ["package.json"])

    def test_missing_inputs_run_everything(self):
        self.assertEqual(ci.select_cases(CASES, None, IMPACT)["mode"], "full")
        self.assertEqual(ci.select_cases(CASES, ["src/help/a.ts"], None)["mode"], "full")

    def test_unmatched_can_be_ignored_when_configured(self):
        s = ci.select_cases(CASES, ["src/help/a.ts", "docs/x.md"], {**IMPACT, "unmatched_files": "ignore"})
        self.assertEqual((s["mode"], s["selected"]), ("targeted", ["NAV-002", "NEG-005", "NAV-006"]))


class BundleTests(unittest.TestCase):
    def _run(self, runs: Path) -> Path:
        run = runs / "base"
        (run / "suite").mkdir(parents=True)
        for rel in ci.BUNDLE_FILES:
            (run / rel).write_text("{}" if rel.endswith(".json") else "// x")
        _write_json(run / "request.json", {"url": f"{O}/store", "allowed_origins": [O]})
        _write_json(run / "run-state.json", {"run_id": "base", "status": "completed", "quality_gate": "pass",
                                             "stages": {s: {"status": "completed"} for s in STAGES}})
        return run

    def test_round_trip_and_tamper_detection(self):
        with tempfile.TemporaryDirectory() as tmp:
            runs = Path(tmp) / "runs"
            bundle = Path(tmp) / "bundle"
            ci.export_run(self._run(runs), bundle)
            run_id = ci.import_run(bundle, runs)
            self.assertEqual(run_id, ci.import_run(bundle, runs))  # idempotent
            state = json.loads((runs / run_id / "run-state.json").read_text())
            self.assertEqual((state["status"], state["imported_from"]), ("completed", "base"))
            (bundle / "suite" / "stlc.spec.mjs").write_text("// tampered")
            with self.assertRaises(ValueError):
                ci.import_run(bundle, Path(tmp) / "other-runs")


class FakeWorkflow(Workflow):
    """Records creations; run() marks the run completed without a browser (or leaves it running)."""
    created: list = []
    leave_running = False

    @classmethod
    def create(cls, request, runs_dir=None, **kw):
        wf = super().create(request, runs_dir=runs_dir, **kw)
        FakeWorkflow.created.append(request)
        return FakeWorkflow(wf.dir)

    def run(self):
        if FakeWorkflow.leave_running:
            return self._update(lambda s: s.update(status="running"))
        return self._update(lambda s: s.update(status="completed", quality_gate="pass"))


class EventTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.runs = Path(self.tmp.name)
        FakeWorkflow.created, FakeWorkflow.leave_running = [], False
        self.patch = mock.patch.object(ci, "Workflow", FakeWorkflow)
        self.patch.start()
        self.request = {"url": f"{O}/store", "allowed_origins": [O]}

    def tearDown(self):
        self.patch.stop()
        self.tmp.cleanup()

    def ev(self, **kw):
        return {"event": "pull_request", "repo": "acme/shop", "pr": "42", "sha": "a1", "url": f"{O}/store", **kw}

    def test_repeated_event_is_deduplicated(self):
        first = ci.handle_event(self.ev(), self.request, self.runs)
        second = ci.handle_event(self.ev(), self.request, self.runs)
        self.assertFalse(first["deduplicated"])
        self.assertTrue(second["deduplicated"])
        self.assertEqual(first["run_id"], second["run_id"])
        self.assertEqual(len(FakeWorkflow.created), 1)
        self.assertEqual(FakeWorkflow.created[0]["commit"], "a1")
        self.assertEqual(FakeWorkflow.created[0]["trigger"], "pull_request")

    def test_failed_run_is_retried_not_reused(self):
        first = ci.handle_event(self.ev(), self.request, self.runs)
        wf = Workflow(self.runs / first["run_id"])
        wf._update(lambda s: s.update(status="failed"))
        again = ci.handle_event(self.ev(), self.request, self.runs)
        self.assertFalse(again["deduplicated"])
        self.assertEqual(len(FakeWorkflow.created), 2)

    def test_new_commit_supersedes_running_run_on_same_pr(self):
        FakeWorkflow.leave_running = True
        old = ci.handle_event(self.ev(sha="a1"), self.request, self.runs)
        FakeWorkflow.leave_running = False
        new = ci.handle_event(self.ev(sha="b2"), self.request, self.runs)
        self.assertEqual(new["superseded"], [old["run_id"]])
        self.assertTrue((self.runs / old["run_id"] / "CANCEL").exists())
        other_pr = ci.handle_event(self.ev(sha="c3", pr="43"), self.request, self.runs)
        self.assertEqual(other_pr["superseded"], [])

    def test_different_inputs_are_different_events(self):
        a = ci.event_key(self.ev())
        self.assertNotEqual(a, ci.event_key(self.ev(sha="zz")))
        self.assertNotEqual(a, ci.event_key(self.ev(browsers=["firefox"])))
        self.assertEqual(a, ci.event_key(dict(reversed(list(self.ev().items())))))


if __name__ == "__main__":
    unittest.main()
