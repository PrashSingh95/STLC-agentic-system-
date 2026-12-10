"""Persisted STLC website workflow: a deterministic state machine with stage checkpoints, resume, cancellation
and optional agent stages. Workflow completion is tracked separately from test outcome (the quality gate)."""
from __future__ import annotations

import datetime as dt
import json
import os
import shutil
import subprocess
import uuid
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

from .analyze import analyze, compare_runs, render_markdown, site_changes
from .baselines import origin_key
from .generate import DESKTOP
from .design import design, merge_proposals
from .dsl import MapIndex
from .generate import execute_suite, validate_suite, write_suite

ROOT = Path(__file__).resolve().parents[1]
RUNS_DIR = ROOT / "artifacts" / "workflow-runs"
STAGES = ["authorize", "explore", "design", "agent_design", "generate", "validate", "execute", "analyze", "agent_review", "report"]
AGENT_STAGES = {"agent_design", "agent_review"}
TERMINAL = {"completed", "blocked", "failed", "cancelled"}


def now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat()


def _write_json(path: Path, data: Any) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, default=str), encoding="utf-8")
    os.replace(tmp, path)


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


class StageBlocked(Exception):
    pass


class Workflow:
    def __init__(self, run_dir: Path, agent_client_factory: Callable[[], Any] | None = None):
        self.dir = run_dir.resolve()
        self.state_path = self.dir / "run-state.json"
        self.agent_client_factory = agent_client_factory

    # ------------------------------------------------------------------ lifecycle
    @classmethod
    def create(cls, request: dict[str, Any], runs_dir: Path = RUNS_DIR, **kw) -> "Workflow":
        run_id = request.get("run_id") or str(uuid.uuid4())
        wf = cls(runs_dir / run_id, **kw)
        wf.dir.mkdir(parents=True, exist_ok=True)
        request = {**request, "run_id": run_id}
        _write_json(wf.dir / "request.json", request)
        stages = {s: {"status": "pending"} for s in STAGES}
        if not request.get("agents"):
            for s in AGENT_STAGES:
                stages[s] = {"status": "skipped", "reason": "agent stages not requested (--agents)"}
        _write_json(wf.state_path, {"schema_version": "1.0", "run_id": run_id, "mode": "website_url", "status": "pending",
                                    "created_at": now(), "updated_at": now(), "stages": stages, "quality_gate": None,
                                    "parent_sdlc_run_id": request.get("parent_sdlc_run_id"), "trigger": request.get("trigger", "manual")})
        return wf

    @property
    def state(self) -> dict[str, Any]:
        return _read_json(self.state_path)

    @property
    def request(self) -> dict[str, Any]:
        return _read_json(self.dir / "request.json")

    def _update(self, fn: Callable[[dict[str, Any]], None]) -> dict[str, Any]:
        st = self.state
        fn(st)
        st["updated_at"] = now()
        _write_json(self.state_path, st)
        return st

    def reset_from(self, stage: str) -> None:
        """Mark `stage` and every later stage pending so the next run() recomputes them (e.g. re-analyze only)."""
        if stage not in STAGES:
            raise ValueError(f"unknown stage {stage}; one of {STAGES}")
        skipped = AGENT_STAGES if not self.request.get("agents") else set()
        def fn(s):
            for name in STAGES[STAGES.index(stage):]:
                if name not in skipped:
                    s["stages"][name] = {"status": "pending"}
            s["status"], s["quality_gate"] = "pending", None
        self._update(fn)

    def cancel(self) -> None:
        (self.dir / "CANCEL").write_text(now(), encoding="utf-8")

    def run(self) -> dict[str, Any]:
        if self.state["status"] == "completed":
            return self.state
        self._update(lambda s: s.update(status="running"))
        for stage in STAGES:
            st = self.state["stages"][stage]
            if st["status"] in ("completed", "skipped") and all((self.dir / o).exists() for o in st.get("outputs", [])):
                continue
            if (self.dir / "CANCEL").exists():
                self._update(lambda s: s.update(status="cancelled"))
                return self.state
            self._update(lambda s: s["stages"][stage].update(status="running", started_at=now(), error=None))
            try:
                outputs = getattr(self, f"stage_{stage}")() or []
                self._update(lambda s: s["stages"][stage].update(status="completed", finished_at=now(), outputs=outputs))
            except StageBlocked as exc:
                self._update(lambda s: (s["stages"][stage].update(status="blocked", finished_at=now(), error=str(exc)),
                                        s.update(status="blocked")))
                self._write_blocked_report(stage, str(exc))
                return self.state
            except Exception as exc:  # unexpected failure: record and stop, resumable later
                self._update(lambda s: (s["stages"][stage].update(status="failed", finished_at=now(), error=f"{type(exc).__name__}: {exc}"[:800]),
                                        s.update(status="failed")))
                return self.state
        return self._update(lambda s: s.update(status="completed"))

    # ------------------------------------------------------------------ stages
    def stage_authorize(self):
        req = self.request
        url = req.get("url", "")
        p = urlparse(url)
        if p.scheme not in ("http", "https") or not p.netloc or p.username or p.password:
            raise StageBlocked("target must be an http(s) URL without embedded credentials")
        origin = f"{p.scheme}://{p.netloc}"
        allowed = req.get("allowed_origins", [])
        if origin not in allowed:
            raise StageBlocked(f"target origin {origin} is not explicitly authorized")
        policy = {"allowed_origins": allowed, "allowed_dependency_origins": req.get("allowed_dependency_origins", []),
                  **{k: req[k] for k in ("max_pages", "max_depth", "max_actions", "timeout_ms", "budget_ms", "search_queries", "allow_search") if k in req}}
        if req.get("expectations"):
            exp = _read_json(Path(req["expectations"]))
            _write_json(self.dir / "expectations.json", exp)
            query = (exp.get("search") or {}).get("query")
            if query and query not in policy.setdefault("search_queries", []):
                policy["search_queries"].append(query)
        browsers = req.get("browsers") or ["chromium"]
        unknown = [b for b in browsers if b not in DESKTOP]
        if unknown:
            raise StageBlocked(f"unsupported browsers {unknown}; choose from {sorted(DESKTOP)}")
        devices = req.get("devices") or []
        if devices:
            known = json.loads(subprocess.run(["node", "-e", "console.log(JSON.stringify(Object.keys(require('@playwright/test').devices)))"],
                                              cwd=ROOT, capture_output=True, text=True, timeout=60).stdout or "[]")
            missing = [d for d in devices if d not in known]
            if missing:
                raise StageBlocked(f"unknown device profiles {missing}; see Playwright device names (e.g. 'iPhone 13', 'Pixel 7')")
        policy["matrix"] = {"browsers": browsers, "devices": devices}
        if req.get("visual"):
            policy["baseline_key"] = origin_key(origin)
            policy["visual"] = {"max_diff_ratio": float(req.get("visual_threshold", 0.001))}
        _write_json(self.dir / "policy.json", policy)
        return ["policy.json"] + (["expectations.json"] if req.get("expectations") else [])

    def stage_explore(self):
        req = self.request
        proc = subprocess.run(["node", str(ROOT / "scripts" / "website-explore.mjs"), "--url", req["url"], "--policy",
                               str(self.dir / "policy.json"), "--output-dir", str(self.dir), "--run-id", req["run_id"]],
                              cwd=ROOT, capture_output=True, text=True, timeout=int(req.get("budget_ms", 600000)) // 1000 + 120)
        map_path = self.dir / "website-map.json"
        if not map_path.is_file():
            raise RuntimeError(f"explorer produced no map (exit {proc.returncode}): {proc.stderr[-500:]}")
        website_map = _read_json(map_path)
        if website_map["status"] == "blocked":
            raise StageBlocked(f"exploration blocked: {website_map.get('error') or 'no reachable pages'}")
        return ["website-map.json"]

    def _base(self) -> Path | None:
        base = self.request.get("regression_of")
        return self.dir.parent / base if base else None

    def stage_design(self):
        if self._base():  # regression: reuse the base run's exact cases, optionally narrowed by changed files
            shutil.copy2(self._base() / "test-cases.json", self.dir / "test-cases.json")
            from .ci import select_cases
            sel_in = self.request.get("selection_input")
            selection = select_cases(_read_json(self.dir / "test-cases.json"), sel_in["changed_files"] if sel_in else None,
                                     sel_in["impact_map"] if sel_in else None)
            _write_json(self.dir / "selection.json", selection)
            return ["test-cases.json", "selection.json"]
        exp_path = self.dir / "expectations.json"
        cases = design(_read_json(self.dir / "website-map.json"), _read_json(exp_path) if exp_path.exists() else None,
                       _read_json(self.dir / "policy.json").get("visual"))
        _write_json(self.dir / "test-cases.json", cases)
        return ["test-cases.json"]

    def stage_agent_design(self):
        if self._base():
            return ["test-cases.json"]  # regression reuses the base suite unchanged
        result = self._run_agent("frontend-testing-agent",
                                 "Review website-map.json and the deterministic test-cases.json. Propose up to 10 additional "
                                 "read-only test cases for user journeys or UI states they miss, using propose_test_cases. "
                                 "Use only locators and URLs present in the map; every case needs an oracle. Then submit_result.",
                                 primary="test-cases.json")
        proposals_path = self.dir / "agents" / "frontend-testing-agent" / "proposed-cases.json"
        proposals = _read_json(proposals_path)["cases"] if proposals_path.exists() else []
        policy = _read_json(self.dir / "policy.json")
        merged = merge_proposals(_read_json(self.dir / "test-cases.json"), proposals,
                                 MapIndex(_read_json(self.dir / "website-map.json"), policy["allowed_origins"]), "frontend-testing-agent")
        _write_json(self.dir / "test-cases.json", merged)
        return ["test-cases.json", f"agents/frontend-testing-agent/frontend-testing-agent.result.json"] if result else ["test-cases.json"]

    def stage_generate(self):
        if self._base():  # regression: reuse the base run's exact, checksummed suite
            (self.dir / "suite").mkdir(exist_ok=True)
            for name in ("stlc.spec.mjs", "playwright.config.mjs", "test-manifest.json"):
                shutil.copy2(self._base() / "suite" / name, self.dir / "suite" / name)
            return ["suite/stlc.spec.mjs", "suite/test-manifest.json"]
        write_suite(self.dir / "suite", _read_json(self.dir / "test-cases.json"), _read_json(self.dir / "policy.json"))
        return ["suite/stlc.spec.mjs", "suite/test-manifest.json"]

    def stage_validate(self):
        cases = _read_json(self.dir / "test-cases.json")["cases"]
        result = validate_suite(self.dir / "suite", [c["id"] for c in cases])
        _write_json(self.dir / "suite-validation.json", result)
        if not result["valid"]:
            raise StageBlocked("generated suite failed validation: " + "; ".join(result["errors"])[:500])
        return ["suite-validation.json"]

    def stage_execute(self):
        selection = _read_json(self.dir / "selection.json") if (self.dir / "selection.json").exists() else None
        results = execute_suite(self.dir / "suite", self.request["run_id"],
                                select=selection["selected"] if selection and selection["mode"] == "targeted" else None)
        _write_json(self.dir / "execution-results.json", results)
        if results["status"] == "blocked":
            raise StageBlocked(results.get("error", "execution blocked"))
        return ["execution-results.json"]

    def _run_meta(self):
        website_map = _read_json(self.dir / "website-map.json")
        b = website_map.get("browser", {})
        return {"run_id": self.request["run_id"], "started_at": self.state["created_at"],
                "browser": f"{b.get('name')} {b.get('version')}", "viewport": f"{b.get('viewport')} (+{b.get('mobile_viewport')} responsive checks)",
                "commit": self.request.get("commit", "not_applicable"), "build": self.request.get("build", "not_applicable"),
                "app_version": self.request.get("app_version", "unknown"),
                "requirements_source": "expectations.json" if (self.dir / "expectations.json").exists() else None,
                "artifacts": {"website_map": "website-map.json", "test_cases": "test-cases.json", "suite": "suite/",
                              "execution_results": "execution-results.json", "defects": "defects.json", "evidence": "evidence/"}}

    def stage_analyze(self):
        cases = _read_json(self.dir / "test-cases.json")
        selection = _read_json(self.dir / "selection.json") if (self.dir / "selection.json").exists() else None
        base_exec = _read_json(self._base() / "execution-results.json") if self._base() else None
        if selection and selection["mode"] == "targeted":  # judge only what was selected; the rest was intentionally not run
            chosen = set(selection["selected"])
            cases = {**cases, "cases": [c for c in cases["cases"] if c["id"] in chosen]}
            base_exec = {**base_exec, "cases": [r for r in base_exec["cases"] if r["case_id"] in chosen]}
        defects, report = analyze(cases, _read_json(self.dir / "execution-results.json"),
                                  _read_json(self.dir / "website-map.json"), self._run_meta(), self.request.get("gate"))
        if selection:
            report["selection"] = selection
        if self._base():
            report["regression"] = {"base_run": self.request["regression_of"],
                                    **compare_runs(base_exec, _read_json(self.dir / "execution-results.json")),
                                    "site_changes": site_changes(_read_json(self._base() / "website-map.json"), _read_json(self.dir / "website-map.json"))}
        _write_json(self.dir / "defects.json", defects)
        _write_json(self.dir / "analysis.json", report)
        return ["defects.json", "analysis.json"]

    def stage_agent_review(self):
        self._run_agent("test-report-agent",
                        "Review analysis.json and defects.json for this website run. For each defect, open its evidence "
                        "(failure screenshots under suite/test-output and page screenshots under evidence/) and state whether "
                        "the evidence supports the classification. Flag any misclassification. Do not change test outcomes.",
                        primary="defects.json")
        return [f"agents/test-report-agent/test-report-agent.result.json"]

    def stage_report(self):
        report = _read_json(self.dir / "analysis.json")
        review_path = self.dir / "agents" / "test-report-agent" / "test-report-agent.result.json"
        if review_path.exists():
            review = _read_json(review_path)
            report["agent_review"] = {"advisory": True, "note": "Agent review does not change the deterministic quality gate.",
                                      "status": review.get("status"), "summary": review.get("summary"),
                                      "findings": review.get("findings", []), "evidence_check": review.get("runtime", {}).get("evidence_check"),
                                      "result": "agents/test-report-agent/test-report-agent.result.json"}
        _write_json(self.dir / "test-report.json", report)
        defects = _read_json(self.dir / "defects.json")
        (self.dir / "test-report.md").write_text(render_markdown(report, defects), encoding="utf-8")
        self._update(lambda s: s.update(quality_gate=report["quality_gate"]["decision"]))
        return ["test-report.json", "test-report.md"]

    # ------------------------------------------------------------------ helpers
    def _run_agent(self, agent: str, task: str, primary: str) -> dict[str, Any] | None:
        from runtime import AgentRunner, RunContext, load_agent  # local import: agent stages are optional
        if self.agent_client_factory is None:
            raise StageBlocked("agent stages requested but no model client is configured")
        policy = _read_json(self.dir / "policy.json")
        ctx = RunContext(run_id=self.request["run_id"], run_dir=self.dir / "agents" / agent, input_dir=self.dir,
                         authorization={"allowed_origins": policy["allowed_origins"], "actions": "read_only"})
        content = (self.dir / primary).read_text(encoding="utf-8")
        inputs = {"primary_input": {"path": f"input/{primary}", "content": content}} if len(content) < 60_000 else \
                 {"primary_input": {"path": f"input/{primary}", "note": "read with read_artifact"}}
        if "content" in inputs["primary_input"]:
            ctx.seen.add(f"input/{primary}")
        result = AgentRunner(self.agent_client_factory()).run(load_agent(agent), ctx, task, inputs)
        if result["runtime"]["runtime_failure"]:
            raise StageBlocked(f"{agent}: {result['runtime']['runtime_failure']}")
        return result

    def _write_blocked_report(self, stage: str, reason: str) -> None:
        report = {"schema_version": "1.0", "run_id": self.request["run_id"], "mode": "website_url", "generated_at": now(),
                  "target": {"url": self.request.get("url")}, "quality_gate": {"decision": "inconclusive",
                  "reasons": [f"workflow blocked at stage '{stage}': {reason}"]}, "tests": {"executed": 0}}
        _write_json(self.dir / "test-report.json", report)
        self._update(lambda s: s.update(quality_gate="inconclusive"))
