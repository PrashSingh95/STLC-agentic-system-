#!/usr/bin/env python3
"""STLC website workflow CLI: URL -> policy -> exploration -> website map -> test design -> generated Playwright
suite -> validation -> real-browser execution -> defects -> deterministic quality gate -> report.

  python3 scripts/stlc_workflow.py start --url http://localhost:3000/ --allow-origin http://localhost:3000
  python3 scripts/stlc_workflow.py status RUN_ID
  python3 scripts/stlc_workflow.py report RUN_ID
  python3 scripts/stlc_workflow.py cancel RUN_ID      (takes effect at the next stage boundary)
  python3 scripts/stlc_workflow.py resume RUN_ID      (re-runs only stages that are not completed)
  python3 scripts/stlc_workflow.py list

Exit codes (start/resume): 0 quality gate pass, 1 gate fail, 2 inconclusive/blocked/cancelled, 3 workflow error.
"""
import argparse
import json
import sys
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from pipeline.workflow import RUNS_DIR, Workflow  # noqa: E402


def _client_factory(enabled: bool):
    if not enabled:
        return None

    def make():
        import anthropic
        return anthropic.Anthropic()
    return make


def _exit_code(state):
    if state["status"] == "failed":
        return 3
    if state["status"] != "completed":
        return 2
    return {"pass": 0, "fail": 1}.get(state.get("quality_gate"), 2)


def _summary(wf):
    st = wf.state
    out = {"run_id": st["run_id"], "status": st["status"], "quality_gate": st.get("quality_gate"),
           "stages": {k: v["status"] + (f" ({v['error'][:120]})" if v.get("error") else "") for k, v in st["stages"].items()},
           "run_dir": str(wf.dir)}
    report = wf.dir / "test-report.json"
    if report.exists():
        r = json.loads(report.read_text())
        out["tests"] = {k: r.get("tests", {}).get(k) for k in ("designed", "executed", "passed", "failed", "flaky", "blocked")}
        out["defects"] = r.get("defects")
        out["report"] = str(wf.dir / "test-report.md")
    return out


def _open(run_id, agents=False):
    path = RUNS_DIR / run_id
    if not (path / "run-state.json").exists():
        sys.exit(f"unknown run: {run_id}")
    return Workflow(path, agent_client_factory=_client_factory(agents))


def cmd_start(a):
    origins = []
    for o in a.allow_origin:
        p = urlparse(o)
        if p.scheme not in ("http", "https") or not p.netloc or p.path not in ("", "/"):
            sys.exit(f"--allow-origin must be scheme://host[:port], got {o}")
        origins.append(f"{p.scheme}://{p.netloc}")
    request = {"url": a.url, "allowed_origins": origins, "allowed_dependency_origins": a.allow_dependency_origin or [],
               "max_pages": a.max_pages, "max_depth": a.max_depth, "max_actions": a.max_actions, "timeout_ms": a.timeout_ms,
               "budget_ms": a.budget_minutes * 60_000, "search_queries": a.search_query or [], "agents": a.agents,
               "trigger": a.trigger}
    if a.expectations:
        request["expectations"] = str(Path(a.expectations).resolve())
    for key in ("commit", "build", "app_version", "parent_sdlc_run_id", "run_id"):
        if getattr(a, key):
            request[key] = getattr(a, key)
    wf = Workflow.create(request, agent_client_factory=_client_factory(a.agents))
    print(json.dumps({"run_id": wf.state["run_id"], "run_dir": str(wf.dir)}), flush=True)
    wf.run()
    print(json.dumps(_summary(wf), indent=2))
    return _exit_code(wf.state)


def cmd_resume(a):
    wf = _open(a.run_id, agents=json.loads((RUNS_DIR / a.run_id / "request.json").read_text()).get("agents", False))
    (wf.dir / "CANCEL").unlink(missing_ok=True)
    if a.from_stage:
        wf.reset_from(a.from_stage)
    wf.run()
    print(json.dumps(_summary(wf), indent=2))
    return _exit_code(wf.state)


def cmd_status(a):
    print(json.dumps(_summary(_open(a.run_id)), indent=2))
    return 0


def cmd_report(a):
    wf = _open(a.run_id)
    md = wf.dir / "test-report.md"
    if md.exists():
        print(md.read_text())
    elif (wf.dir / "test-report.json").exists():
        print((wf.dir / "test-report.json").read_text())
    else:
        print(f"no report yet; status: {wf.state['status']}")
        return 2
    return 0


def cmd_cancel(a):
    wf = _open(a.run_id)
    wf.cancel()
    print(json.dumps({"run_id": a.run_id, "cancel_requested": True, "status": wf.state["status"]}))
    return 0


def cmd_list(_a):
    for d in sorted(RUNS_DIR.glob("*/run-state.json"), key=lambda p: p.stat().st_mtime, reverse=True)[:30]:
        st = json.loads(d.read_text())
        req = json.loads((d.parent / "request.json").read_text())
        print(f"{st['run_id']}  {st['status']:<10} gate={st.get('quality_gate') or '-':<12} {req.get('url')}  {st['updated_at'][:19]}")
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("start", help="Start a website run")
    s.add_argument("--url", required=True)
    s.add_argument("--allow-origin", action="append", required=True, help="Authorized origin (repeatable)")
    s.add_argument("--allow-dependency-origin", action="append", help="Third-party origin allowed for GET subresources (CDN, fonts)")
    s.add_argument("--expectations", help="Independent expectations JSON (requirement oracle)")
    s.add_argument("--search-query", action="append", help="Approved read-only search query (repeatable, max 3)")
    s.add_argument("--max-pages", type=int, default=30)
    s.add_argument("--max-depth", type=int, default=4)
    s.add_argument("--max-actions", type=int, default=150)
    s.add_argument("--timeout-ms", type=int, default=10000)
    s.add_argument("--budget-minutes", type=int, default=10)
    s.add_argument("--agents", action="store_true", help="Enable agent stages (Claude API; billed)")
    s.add_argument("--trigger", default="manual", choices=["manual", "pull_request", "commit", "schedule", "release", "defect_fix"])
    for key in ("commit", "build", "app-version", "parent-sdlc-run-id", "run-id"):
        s.add_argument(f"--{key}")
    for name in ("status", "report", "cancel", "resume"):
        p = sub.add_parser(name)
        p.add_argument("run_id")
        if name == "resume":
            p.add_argument("--from", dest="from_stage", help="Recompute this stage and all later ones (e.g. analyze)")
    sub.add_parser("list")
    a = parser.parse_args()
    return {"start": cmd_start, "resume": cmd_resume, "status": cmd_status, "report": cmd_report,
            "cancel": cmd_cancel, "list": cmd_list}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
