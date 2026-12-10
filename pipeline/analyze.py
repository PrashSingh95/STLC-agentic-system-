"""Failure classification, defect fingerprinting/deduplication, deterministic quality gate and closure report."""
from __future__ import annotations

import datetime as dt
import hashlib
import re
from typing import Any
from urllib.parse import urlparse

from .dsl import describe_assertion, describe_steps

DEFAULT_GATE = {
    "fail_on_confirmed_severities": ["critical", "high"],
    "mandatory_kinds": ["navigation", "requirement"],
    "inconclusive_on_partial_exploration": True,
}
AXE_IMPACT_SEVERITY = {"critical": "high", "serious": "medium", "moderate": "low", "minor": "low"}


def _path_template(path: str) -> str:
    parts = [p for p in path.split("/") if p]
    return "/" + "/".join(parts[:1] + ["*"] * (len(parts) - 1)) if parts else "/"


def _fingerprint(case: dict[str, Any], detail: str) -> str:
    """Group repeated symptoms: the same axe rule or the same console message is one site-wide defect; heading and
    responsive failures group by route template (/category/*); links and requirements stay per URL."""
    path = urlparse(case.get("target_url") or "").path
    if case["kind"] in ("accessibility", "console"):
        scope = "site"
    elif case["kind"] in ("heading", "responsive"):
        scope = _path_template(path)
    else:
        scope = path
    return hashlib.sha256(f"{case['kind']}|{scope}|{detail}".encode()).hexdigest()[:16]


def _classify(case: dict[str, Any], result: dict[str, Any]) -> tuple[str, str]:
    """-> (classification, reproducibility)"""
    attempts = result.get("attempts", [])
    failed = sum(1 for a in attempts if a["status"] not in ("passed", "skipped"))
    repro = f"failed {failed}/{len(attempts)} attempts"
    if result["status"] == "blocked":
        return "environment_failure", repro
    if result["status"] == "flaky":
        return "flaky_test", repro
    oracle = case["oracle"]["type"]
    if oracle == "observed_behavior":
        return "inconclusive_drift", repro
    if oracle == "hypothesis" or case["kind"] in ("console",) or case["oracle"].get("confidence") == "low":
        return "suspected_defect", repro
    return "confirmed_defect", repro


def _severity(case: dict[str, Any], error: str) -> str:
    if case["kind"] == "accessibility":
        impacts = re.findall(r"\((critical|serious|moderate|minor)\)", error)
        order = ["critical", "serious", "moderate", "minor"]
        worst = min(impacts, key=order.index) if impacts else "serious"
        return AXE_IMPACT_SEVERITY[worst]
    return case.get("severity_if_failed", "medium")


def _detail(case: dict[str, Any], error: str) -> str:
    if case["kind"] == "accessibility":
        return ",".join(sorted(set(re.findall(r'"([a-z0-9-]+) \((?:critical|serious|moderate|minor)\)', error)))) or "axe"
    if case["kind"] == "console":
        messages = re.findall(r'^\+\s+"(.*)",?$', error, re.M)
        return "|".join(sorted({re.sub(r"https?://\S+|\d{4,}", "", m) for m in messages})) or "console"
    return ",".join(a["type"] for a in case["assertions"])


def analyze(test_cases: dict[str, Any], execution: dict[str, Any], website_map: dict[str, Any], run_meta: dict[str, Any],
            gate_policy: dict[str, Any] | None = None) -> tuple[dict[str, Any], dict[str, Any]]:
    gate_policy = {**DEFAULT_GATE, **(gate_policy or {})}
    cases = {c["id"]: c for c in test_cases["cases"]}
    # Results are per (case, browser project). Cases skipped because they run only on the primary project are not executions.
    results = [r for r in execution.get("cases", []) if r.get("skip_reason") != "primary-project-only"]
    projects = sorted({r.get("project", "default") for r in results})
    defects: dict[str, dict[str, Any]] = {}
    other: list[dict[str, Any]] = []
    for result in results:
        case_id, project = result["case_id"], result.get("project", "default")
        if result["status"] in ("passed", "skipped") or case_id not in cases:
            continue
        case = cases[case_id]
        error = next((a["error"] for a in reversed(result.get("attempts", [])) if a.get("error")), "")
        classification, repro = _classify(case, result)
        entry_common = {"case_id": case_id, "project": project, "classification": classification, "reproducibility": repro, "error": error[:1500]}
        if classification not in ("confirmed_defect", "suspected_defect"):
            other.append({**entry_common, "title": case["title"], "kind": case["kind"], "evidence": result.get("evidence", [])})
            continue
        fp = _fingerprint(case, _detail(case, error))
        if fp in defects:
            d = defects[fp]
            if case.get("target_url") not in {o["url"] for o in d["occurrences"]} and " (and other pages)" not in d["title"]:
                d["title"] += " (and other pages)"
            d["occurrences"].append({"case_id": case_id, "url": case.get("target_url"), "project": project})
            if project not in d["projects"]:
                d["projects"].append(project)
                d["evidence"] += result.get("evidence", [])[:4]
            continue
        defects[fp] = {
            "defect_id": f"DEF-{fp[:8]}",
            "fingerprint": fp,
            "title": f"Failed check: {case['title']}",
            "actual_summary": _actual_summary(error),
            "classification": classification,
            "severity": _severity(case, error),
            "kind": case["kind"],
            "test_id": case_id,
            "requirement_ids": case.get("requirement_ids", []),
            "oracle": case["oracle"],
            "target": {"url": case.get("target_url"), "run_timestamp": run_meta.get("started_at"),
                       "browser": project if len(projects) > 1 else run_meta.get("browser"), "viewport": run_meta.get("viewport"),
                       "commit": run_meta.get("commit", "not_applicable"), "build": run_meta.get("build", "not_applicable")},
            "preconditions": ["Fresh browser context, unauthenticated", "Requests restricted to the authorized origin(s)"],
            "reproduction_steps": describe_steps(case),
            "expected": [describe_assertion(a) for a in case["assertions"]],
            "actual": error[:1500],
            "reproducibility": repro,
            "evidence": result.get("evidence", []),
            "root_cause": {"hypothesis": None, "confidence": "not_analyzed"},
            "occurrences": [{"case_id": case_id, "url": case.get("target_url"), "project": project}],
            "projects": [project],
        }

    for d in defects.values():
        if len(projects) > 1:
            applicable = sorted({r.get("project") for r in results if r["case_id"] in {o["case_id"] for o in d["occurrences"]}})
            d["browser_scope"] = "all tested browsers" if set(d["projects"]) >= set(applicable) else "browser-specific"
            if d["browser_scope"] == "browser-specific":
                d["title"] += f" [{', '.join(sorted(d['projects']))} only]"
    defect_list = sorted(defects.values(), key=lambda d: (["critical", "high", "medium", "low", "info"].index(d["severity"]), d["defect_id"]))
    counts = {s: sum(1 for r in results if r["status"] == s) for s in ("passed", "failed", "flaky", "blocked", "skipped")}
    counts["inconclusive"] = sum(1 for o in other if o["classification"] == "inconclusive_drift")
    counts["visual_pending_approval"] = sum(1 for r in results if r.get("skip_reason") == "visual-baseline-proposed")
    per_project = {p: {s: sum(1 for r in results if r.get("project", "default") == p and r["status"] == s)
                       for s in ("passed", "failed", "flaky", "blocked", "skipped")} for p in projects}

    reasons, decision = [], "pass"
    blocking = [d for d in defect_list if d["classification"] == "confirmed_defect" and d["severity"] in gate_policy["fail_on_confirmed_severities"]]
    if blocking:
        decision = "fail"
        reasons.append(f"{len(blocking)} confirmed defect(s) at severity {'/'.join(gate_policy['fail_on_confirmed_severities'])}")
    mandatory = [c for c in test_cases["cases"] if c["kind"] in gate_policy["mandatory_kinds"]]
    status_by_case: dict[str, list[str]] = {}
    for r in results:
        status_by_case.setdefault(r["case_id"], []).append(r["status"])
    blocked_mandatory = [c["id"] for c in mandatory if not status_by_case.get(c["id"]) or "blocked" in status_by_case[c["id"]]]
    if not results:
        decision, reasons = "inconclusive", reasons + ["no test cases executed"]
    if blocked_mandatory and decision != "fail":
        decision = "inconclusive"
        reasons.append(f"mandatory case(s) blocked or not executed: {blocked_mandatory[:10]}")
    if gate_policy["inconclusive_on_partial_exploration"] and website_map.get("status") != "completed" and decision == "pass":
        decision = "inconclusive"
        reasons.append(f"exploration status is {website_map.get('status')}")
    if decision == "pass":
        reasons.append("no blocking confirmed defects; mandatory cases executed")
    warnings = [f"{d['defect_id']} {d['severity']} {d['classification']}: {d['title']}" for d in defect_list if d not in blocking]

    defects_doc = {"schema_version": "1.0", "run_id": run_meta["run_id"], "defects": defect_list, "non_defect_failures": other}
    report = {
        "schema_version": "1.0",
        "run_id": run_meta["run_id"],
        "mode": "website_url",
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "target": website_map["target"],
        "run": {k: run_meta.get(k) for k in ("started_at", "browser", "viewport", "commit", "build", "app_version")}
        | {"authentication_state": "unauthenticated", "requirements_source": run_meta.get("requirements_source") or "none supplied"},
        "policy": website_map.get("policy", {}),
        "exploration": {"status": website_map.get("status"), **{k: v for k, v in website_map.get("coverage", {}).items() if k != "limitations"},
                        "states_total": len(website_map.get("states", [])), "broken_links": len(website_map.get("broken_links", [])),
                        "blocked_requests": len(website_map.get("blocked_requests", []))},
        "matrix": {"projects": projects, "per_project": per_project},
        "tests": {"designed": len(test_cases["cases"]), "executed": len(results), **counts,
                  "by_oracle": _count_by(test_cases["cases"], lambda c: c["oracle"]["type"]),
                  "by_kind": _count_by(test_cases["cases"], lambda c: c["kind"]),
                  "rejected_proposals": len(test_cases.get("exclusions", []))},
        "defects": {"total": len(defect_list), "confirmed": sum(d["classification"] == "confirmed_defect" for d in defect_list),
                    "suspected": sum(d["classification"] == "suspected_defect" for d in defect_list),
                    "by_severity": _count_by(defect_list, lambda d: d["severity"])},
        "quality_gate": {"decision": decision, "reasons": reasons, "warnings": warnings, "policy": gate_policy},
        "blocked_origins": _blocked_origins(website_map),
        "coverage_gaps": website_map.get("coverage", {}).get("limitations", []) + [
            f"{n} request(s) to {o} were blocked by policy; if this is the application's own API/CDN, authorize it with "
            f"--allow-dependency-origin {o} — pages may have rendered without that data" for o, n in _blocked_origins(website_map).items()] + [
            f"Excluded: {e.get('element') or e.get('url')} — {e['reason']}" for e in website_map.get("exclusions", [])][:50],
        "requirement_coverage": "unknown (no requirement denominator)" if not run_meta.get("requirements_source") else
            f"{sum(1 for c in test_cases['cases'] if c['oracle']['type'] == 'requirement')} requirement-backed case(s) from {run_meta['requirements_source']}",
        "artifacts": run_meta.get("artifacts", {}),
    }
    return defects_doc, report


def compare_runs(base: dict[str, Any], current: dict[str, Any]) -> dict[str, Any]:
    """Regression comparison of two executions of the same suite, keyed by (case, browser project)."""
    key = lambda r: (r["case_id"], r.get("project", "default"))
    bad = {"failed", "blocked"}
    b = {key(r): r["status"] for r in base.get("cases", []) if r.get("skip_reason") != "primary-project-only"}
    c = {key(r): r["status"] for r in current.get("cases", []) if r.get("skip_reason") != "primary-project-only"}
    fmt = lambda k: f"{k[0]} [{k[1]}]"
    return {
        "new_failures": sorted(fmt(k) for k in c if c[k] in bad and b.get(k) not in bad),
        "fixed": sorted(fmt(k) for k in c if b.get(k) in bad and c[k] == "passed"),
        "still_failing": sorted(fmt(k) for k in c if c[k] in bad and b.get(k) in bad),
        "newly_flaky": sorted(fmt(k) for k in c if c[k] == "flaky" and b.get(k) != "flaky"),
        "not_comparable": sorted(fmt(k) for k in set(b) ^ set(c)),
    }


def site_changes(base_map: dict[str, Any], current_map: dict[str, Any]) -> dict[str, Any]:
    pages = lambda m: {s["url"]: s.get("http_status") for s in m.get("states", []) if s.get("kind") == "page"}
    b, c = pages(base_map), pages(current_map)
    return {"added_pages": sorted(set(c) - set(b)), "removed_pages": sorted(set(b) - set(c)),
            "status_changed": sorted(f"{u}: {b[u]} -> {c[u]}" for u in set(b) & set(c) if b[u] != c[u])}


def _blocked_origins(website_map: dict[str, Any]) -> dict[str, int]:
    out: dict[str, int] = {}
    for r in website_map.get("blocked_requests", []):
        if r.get("reason") == "origin not authorized":
            p = urlparse(r["url"])
            out[f"{p.scheme}://{p.netloc}"] = out.get(f"{p.scheme}://{p.netloc}", 0) + 1
    return out


def _actual_summary(error: str) -> str:
    """Compact 'actual' line from a Playwright assertion error."""
    lines = [l.strip() for l in error.splitlines() if l.strip()]
    received = [l for l in lines if l.startswith(("Received", "+ ")) and l not in ("+ Received  + 3",)]
    picked = [l.lstrip("+ ").strip() for l in received if not l.startswith("+ Array") and l != "+ ]"][:4]
    return " | ".join(picked) if picked else (lines[0] if lines else "")[:300]


def _key_evidence(paths: list[str]) -> list[str]:
    shots = [p for p in paths if p.endswith(".png")]
    traces = [p for p in paths if p.endswith(".zip")]
    return (shots[-1:] + traces[-1:]) or paths[:2]


def _count_by(items, key):
    out: dict[str, int] = {}
    for item in items:
        out[key(item)] = out.get(key(item), 0) + 1
    return out


def render_markdown(report: dict[str, Any], defects: dict[str, Any]) -> str:
    t, g = report["tests"], report["quality_gate"]
    lines = [f"# STLC website report — {report['target']['url']}", "",
             f"**Quality gate: {g['decision'].upper()}** — " + "; ".join(g["reasons"]), "",
             f"Run `{report['run_id']}` · browser {report['run'].get('browser')} · viewport {report['run'].get('viewport')} · "
             f"{report['run']['authentication_state']}", "",
             "| Explored pages | UI states | Designed | Passed | Failed | Flaky | Blocked |", "|---|---|---|---|---|---|---|",
             f"| {report['exploration'].get('pages_explored')} | {report['exploration'].get('ui_states')} | {t['designed']} | {t['passed']} | {t['failed']} | {t['flaky']} | {t['blocked']} |", ""]
    matrix = report.get("matrix", {})
    if len(matrix.get("projects", [])) > 1:
        lines += ["| Browser / device | Passed | Failed | Flaky | Blocked |", "|---|---|---|---|---|"]
        lines += [f"| {p} | {c['passed']} | {c['failed']} | {c['flaky']} | {c['blocked']} |" for p, c in matrix["per_project"].items()] + [""]
    if t.get("visual_pending_approval"):
        lines += [f"**Visual baselines:** {t['visual_pending_approval']} screenshot(s) proposed and awaiting approval "
                  f"(`python3 scripts/stlc_workflow.py approve-baseline {report['run_id']}`). Visual checks are not counted as passed until approved.", ""]
    sel = report.get("selection")
    if sel:
        lines += [f"**Test selection: {sel['mode']}** — {sel['reason']}; {len(sel['selected'])} of {sel['total']} cases run"
                  + (f" (routes: {', '.join(sel.get('routes', []))})" if sel.get("routes") else ""), ""]
    reg = report.get("regression")
    if reg:
        lines += [f"## Regression vs `{reg['base_run']}`", "",
                  f"New failures: {len(reg['new_failures'])} · fixed: {len(reg['fixed'])} · still failing: {len(reg['still_failing'])} · newly flaky: {len(reg['newly_flaky'])}", ""]
        lines += [f"- NEW: {x}" for x in reg["new_failures"][:30]] + [f"- FIXED: {x}" for x in reg["fixed"][:30]]
        sc = reg["site_changes"]
        lines += ["", f"Site changes since base: {len(sc['added_pages'])} page(s) added, {len(sc['removed_pages'])} removed, "
                      f"{len(sc['status_changed'])} status change(s)"] + [f"- {x}" for x in (sc["status_changed"] + sc["added_pages"] + sc["removed_pages"])[:20]] + [""]
    lines += ["## Defects", ""]
    if not defects["defects"]:
        lines.append("None.")
    for d in defects["defects"]:
        lines += [f"### {d['defect_id']} · {d['severity']} · {d['classification'].replace('_', ' ')}", f"{d['title']}", "",
                  "Steps: " + " → ".join(d["reproduction_steps"]), "", "Expected: " + "; ".join(d["expected"]), "",
                  f"Actual: {d.get('actual_summary') or 'see defects.json'}", "",
                  f"Oracle: {d['oracle']['type']} ({d['oracle']['ref']}) · reproducibility: {d['reproducibility']} · "
                  f"occurrences: {len(d['occurrences'])} · browsers: {', '.join(d.get('projects', []))} · evidence: {', '.join(_key_evidence(d['evidence'])) or 'none'}", ""]
    lines += ["## Coverage gaps", ""] + [f"- {gap}" for gap in report["coverage_gaps"]]
    return "\n".join(lines) + "\n"
