#!/usr/bin/env python3
"""Run a registry agent through the STLC agent runtime.

  python3 scripts/stlc_agent.py list
  python3 scripts/stlc_agent.py prompt --agent test-report-agent
  python3 scripts/stlc_agent.py run --agent test-report-agent --input-dir artifacts/localhost-3000 \
      --input stlc-run-100.json --task "Analyze this website run"

`list` and `prompt` make no API calls. `run` calls the Claude API (requires ANTHROPIC_API_KEY or an
`ant auth login` profile and `pip install -r requirements.txt`).
"""
import argparse
import json
import sys
import uuid
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from runtime import AgentRunner, RunBudget, RunContext, load_agent  # noqa: E402
from runtime.runner import DEFAULT_MODEL  # noqa: E402
from runtime.spec import registered_agents  # noqa: E402

INLINE_LIMIT = 60_000
EXIT = {"complete": 0, "ready": 0, "blocked": 2, "failed": 1}


def cmd_list(_args):
    for name in registered_agents():
        spec = load_agent(name)
        print(f"{spec.name} v{spec.version}\n  tools:  {', '.join(spec.tools) or '(none: submit_result only)'}"
              f"\n  skills: {', '.join(spec.skills) or '-'}"
              + (f"\n  unresolved skill refs: {', '.join(spec.unresolved_skills)}" if spec.unresolved_skills else ""))
    return 0


def cmd_prompt(args):
    print(load_agent(args.agent).system_prompt())
    return 0


def cmd_run(args):
    spec = load_agent(args.agent)
    run_id = args.run_id or str(uuid.uuid4())
    run_dir = Path(args.output_dir or ROOT / "artifacts" / "agent-runs" / run_id).resolve()
    input_dir = Path(args.input_dir).resolve() if args.input_dir else None
    if input_dir and not input_dir.is_dir():
        print(f"input dir not found: {input_dir}", file=sys.stderr)
        return 2
    origins = []
    for origin in args.allow_origin or []:
        p = urlparse(origin)
        if p.scheme not in ("http", "https") or not p.netloc or p.path not in ("", "/"):
            print(f"--allow-origin must be scheme://host[:port], got {origin}", file=sys.stderr)
            return 2
        origins.append(f"{p.scheme}://{p.netloc}")
    authorization = {"allowed_origins": origins, "max_pages": args.max_pages, "max_depth": args.max_depth,
                     "timeout_ms": args.timeout_ms, "max_smoke_runs": args.max_smoke_runs,
                     "actions": "read_only"}
    ctx = RunContext(run_id=run_id, run_dir=run_dir, input_dir=input_dir, authorization=authorization)

    inputs = {}
    if args.input:
        if not input_dir:
            print("--input requires --input-dir", file=sys.stderr)
            return 2
        primary = ctx.resolve(f"input/{args.input}")
        text = primary.read_text(encoding="utf-8")
        ref = ctx.virtual(primary)
        if len(text) <= INLINE_LIMIT:
            inputs["primary_input"] = {"path": ref, "content": text}
            ctx.seen.add(ref)
        else:
            inputs["primary_input"] = {"path": ref, "note": f"{len(text)} bytes; read it with read_artifact"}

    try:
        import anthropic
    except ImportError:
        print("The anthropic SDK is not installed: pip install -r requirements.txt", file=sys.stderr)
        return 2
    runner = AgentRunner(anthropic.Anthropic(), model=args.model, effort=args.effort,
                         budget=RunBudget(max_turns=args.max_turns, max_tool_calls=args.max_tool_calls),
                         use_fallbacks=not args.no_fallbacks)
    result = runner.run(spec, ctx, args.task or spec.description, inputs)
    rt = result["runtime"]
    print(json.dumps({"run_id": run_id, "agent": spec.name, "status": result["status"],
                      "findings": len(result.get("findings", [])),
                      "unverified_evidence": len(rt["evidence_check"]["unverified"]),
                      "runtime_failure": rt["runtime_failure"], "usage": rt["usage"],
                      "result": str(run_dir / f"{spec.name}.result.json")}, indent=2))
    return EXIT.get(result["status"], 1)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("list", help="List registry agents, their tools and skills")
    p = sub.add_parser("prompt", help="Print an agent's assembled system prompt")
    p.add_argument("--agent", required=True)
    r = sub.add_parser("run", help="Run one agent stage against the Claude API")
    r.add_argument("--agent", required=True)
    r.add_argument("--task", help="Stage instruction (defaults to the agent description)")
    r.add_argument("--input-dir", help="Directory exposed read-only to the agent as input/")
    r.add_argument("--input", help="Primary input file, relative to --input-dir")
    r.add_argument("--allow-origin", action="append", help="Authorized website origin (repeatable)")
    r.add_argument("--max-pages", type=int, default=30)
    r.add_argument("--max-depth", type=int, default=3)
    r.add_argument("--timeout-ms", type=int, default=10000)
    r.add_argument("--max-smoke-runs", type=int, default=2)
    r.add_argument("--model", default=DEFAULT_MODEL)
    r.add_argument("--effort", default="high", choices=["low", "medium", "high", "xhigh", "max"])
    r.add_argument("--max-turns", type=int, default=16)
    r.add_argument("--max-tool-calls", type=int, default=40)
    r.add_argument("--no-fallbacks", action="store_true", help="Disable server-side refusal fallbacks")
    r.add_argument("--run-id")
    r.add_argument("--output-dir", help="Defaults to artifacts/agent-runs/<run_id>")
    args = parser.parse_args()
    return {"list": cmd_list, "prompt": cmd_prompt, "run": cmd_run}[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
