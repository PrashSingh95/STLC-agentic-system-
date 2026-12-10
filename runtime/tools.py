"""Policy-gated tools available to agents.

Each tool has a JSON schema (sent to Claude with strict validation) and a handler that enforces the run
policy before acting. Agents only receive the tools listed in their agent.yml `tools` field.
"""
from __future__ import annotations

import base64
import json
import subprocess
import sys
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
MAX_TEXT_BYTES = 200_000
MAX_IMAGE_BYTES = 4_500_000
IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}
SUBMIT_TOOL = "submit_result"


class ToolError(Exception):
    """Raised for denied or invalid tool calls; returned to the model as an error result."""


@dataclass
class RunContext:
    run_id: str
    run_dir: Path
    input_dir: Path | None = None
    authorization: dict[str, Any] = field(default_factory=dict)
    audit: list[dict[str, Any]] = field(default_factory=list)
    seen: set[str] = field(default_factory=set)  # virtual paths whose content the agent was actually shown
    smoke_runs: int = 0

    def resolve(self, virtual_path: str, must_exist: bool = True) -> Path:
        if not isinstance(virtual_path, str) or "/" not in virtual_path and virtual_path not in ("input", "run"):
            raise ToolError("path must start with 'input/' or 'run/'")
        prefix, _, rest = virtual_path.partition("/")
        base = {"input": self.input_dir, "run": self.run_dir}.get(prefix)
        if base is None:
            raise ToolError(f"unknown or unavailable path root '{prefix}'; use 'input/' or 'run/'")
        base = base.resolve()
        target = (base / rest).resolve()
        if target != base and base not in target.parents:
            raise ToolError("path escapes the permitted directory")
        if must_exist and not target.exists():
            raise ToolError(f"not found: {virtual_path}")
        return target

    def virtual(self, path: Path) -> str:
        path = path.resolve()
        for prefix, base in (("run", self.run_dir), ("input", self.input_dir)):
            if base is not None and (path == base.resolve() or base.resolve() in path.parents):
                return f"{prefix}/{path.relative_to(base.resolve())}".rstrip("/.")
        raise ToolError("path is outside permitted directories")


@dataclass
class Tool:
    name: str
    description: str
    input_schema: dict[str, Any]
    handler: Callable[[RunContext, dict[str, Any]], Any] | None
    strict: bool = True  # False only where the handler validates input itself (nested optional DSL fields)

    def definition(self) -> dict[str, Any]:
        d = {"name": self.name, "description": self.description, "input_schema": self.input_schema}
        if self.strict:
            d["strict"] = True
        return d


def _schema(properties: dict[str, Any]) -> dict[str, Any]:
    return {"type": "object", "properties": properties, "required": list(properties), "additionalProperties": False}


# ---------------------------------------------------------------- handlers

def list_run_files(ctx: RunContext, args: dict[str, Any]) -> str:
    roots = [r for r in ("input", "run") if getattr(ctx, f"{r}_dir") is not None]
    lines = []
    for root in roots:
        base = ctx.resolve(root + "/", must_exist=True)
        for path in sorted(base.rglob("*")):
            if path.is_file():
                lines.append(f"{ctx.virtual(path)}\t{path.stat().st_size} bytes")
            if len(lines) >= 500:
                lines.append("... truncated at 500 files")
                return "\n".join(lines)
    return "\n".join(lines) or "(no files)"


def read_artifact(ctx: RunContext, args: dict[str, Any]) -> str:
    path = ctx.resolve(args["path"])
    if not path.is_file():
        raise ToolError("not a file")
    if path.suffix.lower() in IMAGE_TYPES:
        raise ToolError("binary image; use view_screenshot")
    data = path.read_bytes()
    text = data[:MAX_TEXT_BYTES].decode("utf-8", errors="replace")
    if len(data) > MAX_TEXT_BYTES:
        text += f"\n... [truncated: showed {MAX_TEXT_BYTES} of {len(data)} bytes]"
    ctx.seen.add(ctx.virtual(path))
    return text


def view_screenshot(ctx: RunContext, args: dict[str, Any]) -> list[dict[str, Any]]:
    path = ctx.resolve(args["path"])
    media_type = IMAGE_TYPES.get(path.suffix.lower())
    if not media_type or not path.is_file():
        raise ToolError("not a supported image file (png, jpg, webp)")
    data = path.read_bytes()
    if len(data) > MAX_IMAGE_BYTES:
        raise ToolError("image too large to inspect")
    ctx.seen.add(ctx.virtual(path))
    return [
        {"type": "text", "text": f"Screenshot {args['path']} (untrusted page content):"},
        {"type": "image", "source": {"type": "base64", "media_type": media_type,
                                     "data": base64.b64encode(data).decode("ascii")}},
    ]


def run_website_smoke(ctx: RunContext, args: dict[str, Any]) -> str:
    url = args["url"]
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ToolError("url must be http(s)")
    origin = f"{parsed.scheme}://{parsed.netloc}"
    allowed = ctx.authorization.get("allowed_origins", [])
    if origin not in allowed:
        raise ToolError(f"origin {origin} is not authorized for this run")
    max_runs = int(ctx.authorization.get("max_smoke_runs", 2))
    if ctx.smoke_runs >= max_runs:
        raise ToolError(f"smoke run budget exhausted ({max_runs})")
    ctx.smoke_runs += 1
    out_dir = ctx.run_dir / f"smoke-{ctx.smoke_runs}"
    out_dir.mkdir(parents=True, exist_ok=True)
    request = {"mode": "website_url", "target": {"url": url}, "test_scope": None,
               "authorization": {k: ctx.authorization[k] for k in ("allowed_origins", "max_pages", "max_depth", "timeout_ms")
                                 if k in ctx.authorization}}
    request_path = out_dir / "run-request.json"
    request_path.write_text(json.dumps(request, indent=2), encoding="utf-8")
    report_path = out_dir / "stlc-run.json"
    proc = subprocess.run([sys.executable, str(ROOT / "scripts" / "stlc_run.py"), "--request", str(request_path),
                           "--output", str(report_path)], cwd=ROOT, capture_output=True, text=True, timeout=900)
    if not report_path.is_file():
        raise ToolError(f"smoke adapter produced no report (exit {proc.returncode}): {proc.stderr.strip()[-400:]}")
    report = json.loads(report_path.read_text(encoding="utf-8"))
    failed = [c["case_id"] for c in report.get("cases", []) if c.get("status") != "passed"]
    ctx.seen.add(ctx.virtual(report_path))
    return json.dumps({
        "report": ctx.virtual(report_path),
        "status": report.get("status"),
        "summary": report.get("report", {}).get("summary"),
        "non_passing_cases": failed[:100],
        "evidence_dir": f"{ctx.virtual(out_dir)}/ (screenshot paths in the report are relative to this directory)",
        "coverage_limits": report.get("coverage_limits", []),
    }, indent=2)


def propose_test_cases(ctx: RunContext, args: dict[str, Any]) -> str:
    """Validate proposed DSL cases against input/website-map.json and the run policy; persist accepted ones."""
    from pipeline.dsl import MapIndex, validate_case  # local import keeps runtime usable without the pipeline

    cases = args.get("cases")
    if not isinstance(cases, list) or not cases:
        raise ToolError("cases must be a non-empty array")
    if len(cases) > 10:
        raise ToolError("at most 10 cases per call")
    website_map = json.loads(ctx.resolve("input/website-map.json").read_text(encoding="utf-8"))
    index = MapIndex(website_map, ctx.authorization.get("allowed_origins", []))
    out_path = ctx.run_dir / "proposed-cases.json"
    stored = json.loads(out_path.read_text(encoding="utf-8")) if out_path.exists() else {"cases": []}
    if len(stored["cases"]) + len(cases) > 25:
        raise ToolError("proposal budget exhausted (25 cases per run)")
    accepted, rejected = [], []
    for raw in cases:
        case = _drop_nulls(raw) if isinstance(raw, dict) else raw
        if isinstance(case, dict):
            case.setdefault("domain", "frontend")
            case.setdefault("requirement_ids", [])
            case["source"] = "agent_proposal"
            case["safety"] = {"mutating": False}
            for s in case.get("steps", []) if isinstance(case.get("steps"), list) else []:
                if isinstance(s, dict) and isinstance(s.get("locator"), dict):
                    s["locator"].setdefault("strategy", "role")
            for a in case.get("assertions", []) if isinstance(case.get("assertions"), list) else []:
                if isinstance(a, dict) and isinstance(a.get("locator"), dict):
                    a["locator"].setdefault("strategy", "role")
        errors = validate_case(case, index) if isinstance(case, dict) else ["case must be an object"]
        if errors:
            rejected.append({"id": case.get("id") if isinstance(case, dict) else None, "errors": errors})
        else:
            accepted.append(case)
    stored["cases"].extend(accepted)
    ctx.run_dir.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(stored, indent=2), encoding="utf-8")
    return json.dumps({"accepted": [c["id"] for c in accepted], "rejected": rejected,
                       "stored": ctx.virtual(out_path)}, indent=2)


def _drop_nulls(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _drop_nulls(v) for k, v in value.items() if v is not None}
    if isinstance(value, list):
        return [_drop_nulls(v) for v in value]
    return value


PROPOSAL_SCHEMA = {
    "type": "object",
    "properties": {"cases": {"type": "array", "maxItems": 10, "items": {
        "type": "object",
        "properties": {
            "id": {"type": "string", "description": "e.g. AGT-001"},
            "title": {"type": "string"},
            "kind": {"type": "string", "enum": ["navigation", "search", "ui_state", "requirement", "exploratory", "accessibility", "responsive"]},
            "priority": {"type": "string", "enum": ["P0", "P1", "P2", "P3"]},
            "severity_if_failed": {"type": "string", "enum": ["critical", "high", "medium", "low", "info"]},
            "target_url": {"type": "string"},
            "steps": {"type": "array", "description": "First step must be goto. ops: goto{url}, click{locator}, fill{locator,value}, press{locator,key}. "
                      "Locators are {role, name} exactly as listed in website-map elements with locator_status 'unique'.",
                      "items": {"type": "object"}},
            "assertions": {"type": "array", "description": "types: status_below{value}, status_between{min,max}, title_nonempty, title_equals{value}, "
                           "h1_present, h1_equals{value}, text_visible{value}, locator_visible{locator}, attribute_equals{locator,attribute,value}, "
                           "url_contains{value}, axe_no_violations{impacts}, no_horizontal_overflow{width}, no_console_errors",
                           "items": {"type": "object"}},
            "oracle": {"type": "object", "description": "{type: requirement|approved_baseline|standard_invariant|observed_behavior|hypothesis, ref, confidence: high|medium|low}"},
            "requirement_ids": {"type": "array", "items": {"type": "string"}},
        },
        "required": ["id", "title", "kind", "priority", "severity_if_failed", "target_url", "steps", "assertions", "oracle"],
    }}},
    "required": ["cases"],
}


# ---------------------------------------------------------------- registry

FINDING_SCHEMA = _schema({
    "title": {"type": "string"},
    "classification": {"type": "string", "enum": ["confirmed_defect", "suspected_defect", "observation", "test_or_environment_issue"]},
    "severity": {"type": "string", "enum": ["critical", "high", "medium", "low", "info"]},
    "oracle_type": {"type": "string", "enum": ["requirement", "approved_baseline", "standard_invariant", "observed_behavior", "hypothesis"]},
    "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
    "affected": {"type": "array", "items": {"type": "string"}, "description": "URLs, case IDs or components affected"},
    "evidence": {"type": "array", "items": {"type": "string"}, "description": "Virtual paths you inspected"},
    "detail": {"type": "string", "description": "Expected vs actual, reproduction steps, and reasoning"},
})

RESULT_SCHEMA = _schema({
    "status": {"type": "string", "enum": ["ready", "blocked", "failed", "complete"]},
    "summary": {"type": "string"},
    "findings": {"type": "array", "items": FINDING_SCHEMA},
    "evidence": {"type": "array", "items": {"type": "string"}},
    "blockers": {"type": "array", "items": {"type": "string"}},
    "recommended_next_step": {"type": "string"},
})


def build_tool_registry() -> dict[str, Tool]:
    path_arg = {"path": {"type": "string", "description": "Virtual path starting with input/ or run/"}}
    tools = [
        Tool("list_run_files", "List files available to this stage under input/ and run/ with sizes.",
             _schema({}), list_run_files),
        Tool("read_artifact", "Read a text/JSON artifact (reports, plans, logs) by virtual path. Large files are truncated.",
             _schema(path_arg), read_artifact),
        Tool("view_screenshot", "View a screenshot image (png/jpg/webp) by virtual path to verify visual evidence.",
             _schema(path_arg), view_screenshot),
        Tool("run_website_smoke",
             "Run the bounded, read-only website smoke adapter (same-origin crawl; page load, title and h1 checks; "
             "screenshots) against an authorized URL. Returns the report path and non-passing cases.",
             _schema({"url": {"type": "string", "description": "Absolute http(s) URL on an authorized origin"}}),
             run_website_smoke),
        Tool("propose_test_cases",
             "Propose read-only web test cases in the STLC DSL. Each case is validated against input/website-map.json and the "
             "run policy (authorized origins, observed unique locators, click only navigate/toggle elements, fill/press only GET "
             "search inputs, explicit oracle). Returns accepted IDs and per-case errors so you can fix and resubmit.",
             PROPOSAL_SCHEMA, propose_test_cases, strict=False),
        Tool(SUBMIT_TOOL, "Submit this stage's final structured result. Call exactly once, at the end.",
             RESULT_SCHEMA, None),
    ]
    return {t.name: t for t in tools}
