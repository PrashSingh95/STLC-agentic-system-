#!/usr/bin/env python3
"""Shared STLC run-contract CLI; routes to mode-specific bounded adapters."""
import argparse
import datetime as dt
import json
import subprocess
import sys
import uuid
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
MODES = {"repository", "website_url", "mobile_app"}


def load_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def validate_request(request, schema):
    errors = validate_schema(request, schema, "request")
    properties = schema.get("properties", {})
    if not isinstance(request.get("target"), dict):
        errors.append("target must be an object")
    if not isinstance(request.get("authorization"), dict):
        errors.append("authorization must be an object")
    mode = request.get("mode")
    target = request.get("target", {})
    auth = request.get("authorization", {})
    if mode == "website_url":
        url = target.get("url")
        if not isinstance(url, str) or not url.startswith(("http://", "https://")):
            errors.append("website_url requires target.url using http(s)")
        else:
            parsed = urlparse(url)
            origin = f"{parsed.scheme}://{parsed.netloc}"
            if origin not in auth.get("allowed_origins", []):
                errors.append("website target origin must be explicitly authorized")
    elif mode == "repository":
        if not isinstance(target.get("path"), str):
            errors.append("repository requires target.path")
        elif str(Path(target["path"]).expanduser().resolve()) not in [str(Path(p).expanduser().resolve()) for p in auth.get("allowed_paths", [])]:
            errors.append("repository path must be explicitly authorized in allowed_paths")
    elif mode == "mobile_app":
        if not (target.get("build") or target.get("repository")):
            errors.append("mobile_app requires target.build or target.repository")
        if target.get("platform") not in ("android", "ios"):
            errors.append("mobile_app requires platform android or ios")
    return errors


def validate_schema(value, schema, label):
    errors = []
    expected = schema.get("type")
    types = expected if isinstance(expected, list) else ([expected] if expected else [])
    matches = {"object": lambda x: isinstance(x, dict), "array": lambda x: isinstance(x, list),
               "string": lambda x: isinstance(x, str), "null": lambda x: x is None,
               "integer": lambda x: isinstance(x, int) and not isinstance(x, bool),
               "number": lambda x: isinstance(x, (int, float)) and not isinstance(x, bool),
               "boolean": lambda x: isinstance(x, bool)}
    if types and not any(matches[t](value) for t in types if t in matches):
        return [f"{label} must have type {' or '.join(types)}"]
    if "enum" in schema and value not in schema["enum"]:
        errors.append(f"{label} must be one of {', '.join(map(str, schema['enum']))}")
    if isinstance(value, dict):
        for key in schema.get("required", []):
            if key not in value:
                errors.append(f"{label} missing required field: {key}")
        props = schema.get("properties", {})
        for key, item in value.items():
            if key in props:
                errors.extend(validate_schema(item, props[key], f"{label}.{key}"))
            elif schema.get("additionalProperties") is False:
                errors.append(f"unknown {label} field: {key}")
    return errors


def blocked(request, run_id, scope, started, reason):
    return {"schema_version": "1.0", "run_id": run_id, "mode": request.get("mode"), "status": "blocked",
            "started_at": started, "finished_at": dt.datetime.now(dt.timezone.utc).isoformat(),
            "target": request.get("target", {}), "test_scope": scope, "cases": [], "evidence": [],
            "findings": [{"type": "blocker", "message": reason}],
            "coverage_limits": ["No tests executed because the mode is unsupported or blocked."],
            "report": {"summary": reason}}


def main():
    parser = argparse.ArgumentParser(description="Run an authorized STLC request through the shared run contract")
    parser.add_argument("--request", required=True, help="Path to run-request JSON")
    parser.add_argument("--output", default="artifacts/stlc-run.json")
    args = parser.parse_args()
    started = dt.datetime.now(dt.timezone.utc).isoformat()
    run_id = str(uuid.uuid4())
    out = Path(args.output).expanduser()
    if not out.is_absolute():
        out = ROOT / out
    try:
        request = load_json(args.request)
        schema = load_json(ROOT / "schemas" / "run-request.schema.json")
        errors = validate_request(request, schema) if isinstance(request, dict) else ["request must be a JSON object"]
        if errors:
            request = request if isinstance(request, dict) else {}
            report = blocked(request, run_id, {"value": "safe_smoke", "source": "default"}, started, "; ".join(errors))
        else:
            scope = request.get("test_scope") or "safe_smoke"
            scope_info = {"value": scope, "source": "requested" if request.get("test_scope") else "default"}
            mode = request["mode"]
            if mode == "mobile_app":
                report = blocked(request, run_id, scope_info, started, "Mobile adapter unavailable: no Android/iOS worker is configured.")
            elif mode == "repository":
                report = run_repository(request, run_id, scope_info, started)
            else:
                report = run_website(request, run_id, scope_info, started, out.parent)
        validate_report(report, load_json(ROOT / "schemas" / "run-report.schema.json"))
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        print(json.dumps({"run_id": report["run_id"], "mode": report["mode"], "status": report["status"], "report": str(out)}))
        return 0 if report["status"] == "passed" else 2
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(json.dumps({"status": "blocked", "error": str(exc)}), file=sys.stderr)
        return 2


def run_website(request, run_id, scope, started, output_dir):
    import tempfile
    url = request["target"]["url"]
    origin = f"{urlparse(url).scheme}://{urlparse(url).netloc}"
    auth = request["authorization"]
    policy = {"allowed_origins": [origin], "max_pages": int(auth.get("max_pages", 10)),
              "max_depth": int(auth.get("max_depth", 3)), "timeout_ms": int(auth.get("timeout_ms", 10000))}
    output_dir.mkdir(parents=True, exist_ok=True)
    adapter_report = output_dir / f"{run_id}-website-report.json"
    with tempfile.TemporaryDirectory(prefix="stlc-url-run-") as temp:
        policy_path = Path(temp) / "policy.json"
        policy_path.write_text(json.dumps(policy), encoding="utf-8")
        proc = subprocess.run(["node", str(ROOT / "scripts" / "website-smoke.mjs"), "--url", url,
                               "--policy", str(policy_path), "--output", str(adapter_report)],
                              cwd=ROOT, capture_output=True, text=True, timeout=600)
        raw = load_json(adapter_report) if adapter_report.is_file() else {}
    cases = []
    evidence = []
    findings = raw.get("defects", [])
    for page in raw.get("pages", []):
        for assertion in page.get("assertions", []):
            cases.append({"case_id": f"{page['url']}#{assertion['name']}", "status": assertion["status"], "url": page["url"]})
        if page.get("evidence"):
            evidence.append({"type": "screenshot", "path": page["evidence"], "url": page["url"]})
    status = raw.get("status", "blocked")
    if proc.returncode != 0 and status == "passed":
        status = "inconclusive"
    adapter_error = raw.get("error") or (proc.stderr.strip()[-500:] if not raw else None)
    return {"schema_version": "1.0", "run_id": run_id, "mode": "website_url", "status": status,
            "started_at": started, "finished_at": dt.datetime.now(dt.timezone.utc).isoformat(),
            "target": {"url": url}, "test_scope": scope, "cases": cases, "evidence": evidence,
            "findings": findings + ([{"type": "adapter_error", "message": adapter_error}] if adapter_error else []),
            "coverage_limits": raw.get("limitations", ["Website adapter did not return a report."]),
            "report": {"summary": f"Inspected {len(raw.get('pages', []))} page(s); {len(cases)} assertion(s).",
                       "adapter_status": status, "page_count": len(raw.get("pages", [])), "exit_code": proc.returncode,
                       "test_suite": raw.get("test_suite")}}


def run_repository(request, run_id, scope, started):
    target = request["target"]
    repo = Path(target["path"]).expanduser().resolve()
    bundled_demo = (ROOT / "examples" / "demo-repo").resolve()
    auth = request["authorization"]
    if repo != bundled_demo:
        return blocked(request, run_id, scope, started, "Only the bundled demo repository has an execution adapter. Other authorized repositories remain read-only inspect/plan targets.")
    if auth.get("approved") is not True or auth.get("allow_bundled_demo_execution") is not True:
        return blocked(request, run_id, scope, started, "Bundled repository execution requires authorization.approved and authorization.allow_bundled_demo_execution to be true.")
    try:
        proc = subprocess.run([sys.executable, str(ROOT / "tests" / "run_demo.py")], cwd=ROOT,
                              capture_output=True, text=True, timeout=90, check=False)
        details = json.loads(proc.stdout) if proc.stdout.strip() else {}
        checks = details.get("checks", [])
        cases = [{"case_id": check["name"], "status": "skipped" if check["status"] == "not_run" else check["status"],
                  "details": check.get("reason") or check.get("error")} for check in checks]
        findings = [{"type": "test_failure", "message": c.get("details"), "case_id": c["case_id"]}
                    for c in cases if c["status"] == "failed"]
        limits = ["Bundled demo only; arbitrary repository code is never executed by this adapter."]
        if any(c["status"] == "skipped" for c in cases):
            limits.append("Some optional checks were skipped; see case results.")
        status = "failed" if findings or proc.returncode else "passed"
        return {"schema_version": "1.0", "run_id": run_id, "mode": "repository", "status": status,
                "started_at": started, "finished_at": dt.datetime.now(dt.timezone.utc).isoformat(),
                "target": {"path": str(repo)}, "test_scope": scope, "cases": cases,
                "evidence": [{"type": "runner_output", "runner": details.get("runner"), "checks": checks}],
                "findings": findings, "coverage_limits": limits,
                "report": {"summary": f"Bundled demo: {details.get('passed', 0)} checks passed, {details.get('failed', 0)} failed.",
                           "exit_code": proc.returncode}}
    except subprocess.TimeoutExpired:
        return blocked(request, run_id, scope, started, "Bundled demo runner exceeded its 90 second execution budget.")


def validate_report(report, schema):
    errors = validate_schema(report, schema, "report")
    if errors:
        raise ValueError("internal run report failed schema validation: " + "; ".join(errors))


if __name__ == "__main__":
    raise SystemExit(main())
