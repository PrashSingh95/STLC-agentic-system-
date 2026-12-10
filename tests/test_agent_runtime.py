"""Agent runtime tests. A scripted fake client stands in for the Claude API: no network, no API spend."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from runtime import AgentRunner, RunBudget, RunContext, ToolError, build_tool_registry, load_agent  # noqa: E402
from runtime.spec import registered_agents  # noqa: E402
from runtime.tools import SUBMIT_TOOL, run_website_smoke  # noqa: E402


def tool_use(name, args, uid):
    return SimpleNamespace(type="tool_use", id=uid, name=name, input=args)


def text(t):
    return SimpleNamespace(type="text", text=t)


def response(*blocks, stop="tool_use"):
    return SimpleNamespace(content=list(blocks), stop_reason=stop, model="claude-opus-5-5",
                           usage=SimpleNamespace(input_tokens=100, output_tokens=20,
                                                 cache_read_input_tokens=0, cache_creation_input_tokens=0))


class FakeClient:
    def __init__(self, scripted):
        self.scripted = list(scripted)
        self.calls = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self._create))
        self.messages = SimpleNamespace(create=self._create)

    def _create(self, **kwargs):
        self.calls.append(json.loads(json.dumps(kwargs, default=lambda o: vars(o))))
        return self.scripted.pop(0)


def submit(status="complete", evidence=(), findings=()):
    return {"status": status, "summary": "s", "findings": list(findings), "evidence": list(evidence),
            "blockers": [], "recommended_next_step": "n"}


class AgentRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.input_dir = base / "input"
        self.input_dir.mkdir()
        (self.input_dir / "report.json").write_text('{"status": "inconclusive"}')
        self.ctx = RunContext(run_id="r1", run_dir=base / "run", input_dir=self.input_dir,
                              authorization={"allowed_origins": ["http://localhost:3000"]})
        self.spec = load_agent("test-report-agent")

    def tearDown(self):
        self.tmp.cleanup()

    def test_all_registered_agents_load_with_known_tools(self):
        tools = build_tool_registry()
        for name in registered_agents():
            spec = load_agent(name)
            self.assertTrue(set(spec.tools) <= set(tools) - {SUBMIT_TOOL}, name)
            prompt = spec.system_prompt()
            self.assertIn(f"# {name}", prompt)
            for skill in spec.skills:
                self.assertIn(f"# Skill: {skill}", prompt)

    def test_strict_tool_schemas_forbid_extra_fields(self):
        tools = build_tool_registry().values()
        self.assertEqual([t.name for t in tools if not t.strict], ["propose_test_cases"])  # validated in code instead
        for tool in (t for t in tools if t.strict):
            schema = tool.definition()["input_schema"]
            self.assertFalse(schema["additionalProperties"], tool.name)
            self.assertEqual(sorted(schema["required"]), sorted(schema["properties"]), tool.name)

    def test_paths_are_confined_to_permitted_roots(self):
        self.assertEqual(self.ctx.resolve("input/report.json"), (self.input_dir / "report.json").resolve())
        for bad in ["input/../../etc/passwd", "/etc/passwd", "etc/passwd", "home/x", "input/missing.json"]:
            with self.assertRaises(ToolError, msg=bad):
                self.ctx.resolve(bad)

    def test_smoke_tool_denies_unauthorized_origin_without_running(self):
        for url in ["http://localhost:3001/", "https://localhost:3000/", "file:///etc/passwd", "http://evil.test/"]:
            with self.assertRaises(ToolError, msg=url):
                run_website_smoke(self.ctx, {"url": url})
        self.assertEqual(self.ctx.smoke_runs, 0)

    def test_loop_runs_tools_and_records_verified_and_unverified_evidence(self):
        client = FakeClient([
            response(text("Reading."), tool_use("read_artifact", {"path": "input/report.json"}, "t1")),
            response(tool_use(SUBMIT_TOOL, submit(evidence=["input/report.json", "run/invented.png"]), "t2")),
        ])
        result = AgentRunner(client).run(self.spec, self.ctx, "analyze")
        self.assertEqual(result["status"], "complete")
        self.assertEqual(result["run_id"], "r1")
        self.assertEqual(result["agent"], "test-report-agent")
        self.assertEqual(result["runtime"]["evidence_check"]["unverified"],
                         [{"ref": "run/invented.png", "reason": "does not exist"}])
        # tool output went back to the model in the second request
        second = client.calls[1]["messages"]
        self.assertEqual(second[-1]["content"][0]["content"], '{"status": "inconclusive"}')
        # request shape: strict tools, allowlist only, adaptive thinking, refusal fallbacks
        tools = [t["name"] for t in client.calls[0]["tools"]]
        self.assertEqual(tools, [*self.spec.tools, SUBMIT_TOOL])
        self.assertNotIn("run_website_smoke", tools)
        self.assertEqual(client.calls[0]["thinking"], {"type": "adaptive"})
        self.assertEqual(client.calls[0]["fallbacks"], "default")
        self.assertTrue((self.ctx.run_dir / "test-report-agent.result.json").is_file())
        transcript = json.loads((self.ctx.run_dir / "test-report-agent.transcript.json").read_text())
        self.assertEqual(transcript["audit"][0]["outcome"], "ok")

    def test_cited_but_unopened_evidence_is_flagged(self):
        client = FakeClient([response(tool_use(SUBMIT_TOOL, submit(evidence=["input/report.json"]), "t1"))])
        result = AgentRunner(client).run(self.spec, self.ctx, "analyze")
        self.assertEqual(result["runtime"]["evidence_check"]["unverified"][0]["reason"],
                         "exists but was not opened by the agent in this run")

    def test_tool_outside_allowlist_is_denied(self):
        client = FakeClient([
            response(tool_use("run_website_smoke", {"url": "http://localhost:3000/"}, "t1")),
            response(tool_use(SUBMIT_TOOL, submit(status="blocked"), "t2")),
        ])
        result = AgentRunner(client).run(self.spec, self.ctx, "analyze")
        self.assertEqual(result["status"], "blocked")
        self.assertTrue(self.ctx.audit[0]["outcome"].startswith("denied"))
        self.assertTrue(client.calls[1]["messages"][-1]["content"][0]["is_error"])
        self.assertEqual(self.ctx.smoke_runs, 0)

    def test_missing_submit_is_nudged_then_fails(self):
        client = FakeClient([response(text("done"), stop="end_turn"), response(text("still done"), stop="end_turn")])
        result = AgentRunner(client).run(self.spec, self.ctx, "analyze")
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["runtime"]["runtime_failure"], "agent ended without calling submit_result")
        self.assertEqual(len(client.calls), 2)

    def test_refusal_fails_without_running_tools(self):
        client = FakeClient([response(tool_use("read_artifact", {"path": "input/report.json"}, "t1"), stop="refusal")])
        result = AgentRunner(client).run(self.spec, self.ctx, "analyze")
        self.assertEqual(result["status"], "failed")
        self.assertEqual(self.ctx.audit, [])

    def test_api_error_is_recorded_as_failed_result(self):
        class Unauthorized(Exception):
            pass

        client = FakeClient([])
        client.beta.messages.create = lambda **kw: (_ for _ in ()).throw(Unauthorized("401 invalid x-api-key"))
        result = AgentRunner(client).run(self.spec, self.ctx, "analyze")
        self.assertEqual(result["status"], "failed")
        self.assertIn("Unauthorized: 401", result["runtime"]["runtime_failure"])
        self.assertTrue((self.ctx.run_dir / "test-report-agent.result.json").is_file())

    def test_turn_budget_is_enforced(self):
        loop = [response(tool_use("list_run_files", {}, f"t{i}")) for i in range(3)]
        result = AgentRunner(FakeClient(loop), budget=RunBudget(max_turns=3)).run(self.spec, self.ctx, "analyze")
        self.assertEqual(result["status"], "failed")
        self.assertIn("turn budget exhausted", result["runtime"]["runtime_failure"])


if __name__ == "__main__":
    unittest.main()
