"""Continuous testing: portable run bundles, impact-based test selection, and CI event handling with
deduplication (a repeated event reuses its run) and supersession (a newer commit on a PR cancels the older run)."""
from __future__ import annotations

import datetime as dt
import fcntl
import fnmatch
import hashlib
import json
import os
import shutil
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from .workflow import RUNS_DIR, STAGES, Workflow, _read_json, _write_json

BUNDLE_FILES = ["request.json", "policy.json", "website-map.json", "test-cases.json", "execution-results.json",
                "test-report.json", "suite/stlc.spec.mjs", "suite/playwright.config.mjs", "suite/test-manifest.json"]
OPTIONAL_BUNDLE_FILES = ["expectations.json"]
TERMINAL = {"completed", "blocked", "failed", "cancelled"}


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# ------------------------------------------------------------------ bundles

def export_run(run_dir: Path, out_dir: Path) -> dict[str, Any]:
    """Write a portable, checksummed bundle of a completed run (no screenshots/traces) for storage in an app repo."""
    state = _read_json(run_dir / "run-state.json")
    if state["stages"]["execute"]["status"] != "completed":
        raise ValueError("only runs with a completed execution can be exported")
    out_dir.mkdir(parents=True, exist_ok=True)
    files = {}
    for rel in BUNDLE_FILES + [f for f in OPTIONAL_BUNDLE_FILES if (run_dir / f).exists()]:
        (out_dir / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(run_dir / rel, out_dir / rel)
        files[rel] = _sha(out_dir / rel)
    manifest = {"schema_version": "1.0", "kind": "stlc-run-bundle", "source_run": state["run_id"],
                "exported_at": dt.datetime.now(dt.timezone.utc).isoformat(), "quality_gate": state.get("quality_gate"),
                "target": _read_json(run_dir / "request.json").get("url"), "files": files}
    _write_json(out_dir / "bundle.json", manifest)
    return manifest


def bundle_digest(bundle_dir: Path) -> str:
    return hashlib.sha256((bundle_dir / "bundle.json").read_bytes()).hexdigest()[:16]


def import_run(bundle_dir: Path, runs_dir: Path = RUNS_DIR) -> str:
    """Recreate a completed run from a bundle after verifying every checksum. Idempotent per bundle content."""
    manifest = _read_json(bundle_dir / "bundle.json")
    if manifest.get("kind") != "stlc-run-bundle":
        raise ValueError("not an STLC run bundle")
    bad = [rel for rel, digest in manifest["files"].items() if not (bundle_dir / rel).is_file() or _sha(bundle_dir / rel) != digest]
    if bad:
        raise ValueError(f"bundle checksum mismatch: {bad}")
    run_id = f"imported-{bundle_digest(bundle_dir)}"
    run_dir = runs_dir / run_id
    if (run_dir / "run-state.json").exists():
        return run_id
    for rel in manifest["files"]:
        (run_dir / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(bundle_dir / rel, run_dir / rel)
    request = _read_json(run_dir / "request.json")
    request.update(run_id=run_id, imported_from=manifest["source_run"])
    _write_json(run_dir / "request.json", request)
    now = dt.datetime.now(dt.timezone.utc).isoformat()
    _write_json(run_dir / "run-state.json", {
        "schema_version": "1.0", "run_id": run_id, "mode": "website_url", "status": "completed", "created_at": now, "updated_at": now,
        "stages": {s: {"status": "completed", "imported": True, "outputs": []} for s in STAGES},
        "quality_gate": manifest.get("quality_gate"), "imported_from": manifest["source_run"], "trigger": "import"})
    return run_id


# ------------------------------------------------------------------ targeted selection

def _route_match(path: str, prefix: str) -> bool:
    if prefix == "/":
        return path == "/"
    prefix = prefix.rstrip("/")
    return path == prefix or path.startswith(prefix + "/")


def select_cases(test_cases: dict[str, Any], changed_files: list[str] | None, impact_map: dict[str, Any] | None) -> dict[str, Any]:
    """Pick the cases affected by changed files. Anything uncertain falls back to the full suite."""
    all_ids = [c["id"] for c in test_cases["cases"]]
    if changed_files is None or not impact_map:
        return {"mode": "full", "reason": "no changed-files list or impact map supplied", "selected": all_ids, "total": len(all_ids)}
    rules = impact_map.get("rules", [])
    routes, matched_rules, unmatched = set(impact_map.get("always_routes", [])), [], []
    for f in changed_files:
        hits = [i for i, r in enumerate(rules) if any(fnmatch.fnmatch(f, g) for g in r.get("files", []))]
        if not hits:
            unmatched.append(f)
        for i in hits:
            routes.update(rules[i].get("routes", []))
            if i not in matched_rules:
                matched_rules.append(i)
    if unmatched and impact_map.get("unmatched_files", "full") == "full":
        return {"mode": "full", "reason": f"{len(unmatched)} changed file(s) not covered by the impact map", "unmatched_files": unmatched[:50],
                "selected": all_ids, "total": len(all_ids)}
    always_kinds = set(impact_map.get("always_kinds", ["negative"]))
    selected = [c["id"] for c in test_cases["cases"]
                if c["kind"] in always_kinds or any(_route_match(urlparse(c.get("target_url") or "").path or "/", r) for r in routes)]
    return {"mode": "targeted", "reason": f"{len(changed_files)} changed file(s) mapped to {len(routes)} route prefix(es)",
            "routes": sorted(routes), "matched_rules": matched_rules, "unmatched_files": unmatched, "selected": selected, "total": len(all_ids)}


# ------------------------------------------------------------------ CI events

@contextmanager
def _locked_index(runs_dir: Path):
    runs_dir.mkdir(parents=True, exist_ok=True)
    with open(runs_dir / ".ci-events.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        path = runs_dir / "ci-events.json"
        index = json.loads(path.read_text()) if path.exists() else {}
        yield index
        _write_json(path, index)


def event_key(event: dict[str, Any]) -> str:
    material = {k: event.get(k) for k in ("event", "repo", "pr", "sha", "url", "base", "selection_inputs", "browsers", "devices", "visual", "fail_on")}
    return hashlib.sha256(json.dumps(material, sort_keys=True).encode()).hexdigest()[:20]


def handle_event(event: dict[str, Any], request: dict[str, Any], runs_dir: Path = RUNS_DIR,
                 base_bundle: Path | None = None, changed_files: list[str] | None = None,
                 impact_map: dict[str, Any] | None = None) -> dict[str, Any]:
    """Run (or reuse) the STLC run for a CI event. Returns {run_id, deduplicated, superseded, state}."""
    base_id = import_run(base_bundle, runs_dir) if base_bundle else None
    event = {**event, "base": bundle_digest(base_bundle) if base_bundle else None,
             "selection_inputs": hashlib.sha256(json.dumps([changed_files, impact_map], sort_keys=True).encode()).hexdigest()[:16]
             if changed_files is not None else None}
    key = event_key(event)
    superseded = []
    with _locked_index(runs_dir) as index:
        if key in index:
            wf = Workflow(runs_dir / index[key]["run_id"])
            prior = wf.state["status"] if wf.state_path.exists() else "missing"
            if prior not in ("failed", "cancelled", "missing"):  # completed/blocked/running: reuse; crashed or cancelled: retry
                return {"run_id": index[key]["run_id"], "event_key": key, "deduplicated": True, "superseded": [], "state": wf.state}
        if event.get("event") == "pull_request" and event.get("pr"):
            for other_key, entry in index.items():
                if entry.get("repo") == event.get("repo") and entry.get("pr") == event.get("pr") and entry.get("sha") != event.get("sha"):
                    other = Workflow(runs_dir / entry["run_id"])
                    if other.state_path.exists() and other.state["status"] not in TERMINAL:
                        other.cancel()
                        entry["superseded_by"] = event.get("sha")
                        superseded.append(entry["run_id"])
        run_id = request.get("run_id") or f"ci-{event.get('event')}-{(event.get('sha') or 'nosha')[:12]}-{uuid.uuid4().hex[:6]}"
        index[key] = {"run_id": run_id, "event": event.get("event"), "repo": event.get("repo"), "pr": event.get("pr"),
                      "sha": event.get("sha"), "url": event.get("url"), "created_at": dt.datetime.now(dt.timezone.utc).isoformat()}
    req = {**request, "run_id": run_id, "commit": event.get("sha") or request.get("commit", "not_applicable"),
           "trigger": {"push": "commit", "schedule": "schedule", "pull_request": "pull_request"}.get(event.get("event"), "manual"),
           "ci_event": {k: event.get(k) for k in ("event", "repo", "pr", "sha", "ref")}}
    if base_id:
        base_req = _read_json(runs_dir / base_id / "request.json")
        origin = lambda u: "{0.scheme}://{0.netloc}".format(urlparse(u or ""))
        if event.get("url") and origin(event["url"]) != origin(base_req["url"]):
            raise ValueError(f"base bundle targets {origin(base_req['url'])}; a regression replays that origin only. "
                             f"Use a full run (no --base-bundle) for {origin(event['url'])}")
        req = {**{k: v for k, v in base_req.items() if k not in ("run_id", "agents", "imported_from")}, **{k: v for k, v in req.items() if k != "url"},
               "regression_of": base_id, "agents": False}
        if changed_files is not None:
            req["selection_input"] = {"changed_files": changed_files, "impact_map": impact_map}
    wf = Workflow.create(req, runs_dir=runs_dir)
    wf.run()
    return {"run_id": run_id, "event_key": key, "deduplicated": False, "superseded": superseded, "state": wf.state}


def ci_summary(run_dir: Path, result: dict[str, Any]) -> str:
    """Markdown for the CI job summary (e.g. $GITHUB_STEP_SUMMARY)."""
    state = result["state"]
    lines = [f"## STLC website check — {state['status']}, quality gate **{(state.get('quality_gate') or 'n/a').upper()}**", ""]
    if result.get("deduplicated"):
        lines += [f"Repeated event: reused existing run `{result['run_id']}` (no new execution).", ""]
    if result.get("superseded"):
        lines += [f"Superseded older run(s) for this PR: {', '.join(result['superseded'])}", ""]
    report_path = run_dir / "test-report.json"
    if report_path.exists():
        r = _read_json(report_path)
        t = r.get("tests", {})
        lines += [f"Run `{r['run_id']}` · commit `{r.get('run', {}).get('commit')}` · target {r['target'].get('url')}", "",
                  f"Tests: {t.get('executed', 0)} executed · {t.get('passed', 0)} passed · {t.get('failed', 0)} failed · "
                  f"{t.get('flaky', 0)} flaky · {t.get('blocked', 0)} blocked", ""]
        sel = r.get("selection")
        if sel:
            lines += [f"Selection: **{sel['mode']}** — {sel['reason']} ({len(sel['selected'])}/{sel['total']} cases)", ""]
        reg = r.get("regression")
        if reg:
            lines += [f"Regression vs `{reg['base_run']}`: {len(reg['new_failures'])} new failure(s), {len(reg['fixed'])} fixed, "
                      f"{len(reg['still_failing'])} still failing", ""] + [f"- NEW: {x}" for x in reg["new_failures"][:15]] + [""]
        lines += [f"Gate: " + "; ".join(r["quality_gate"]["reasons"]), ""]
        defects = _read_json(run_dir / "defects.json")["defects"] if (run_dir / "defects.json").exists() else []
        if defects:
            lines += ["| Severity | Classification | Defect | Occurrences |", "|---|---|---|---|"]
            lines += [f"| {d['severity']} | {d['classification']} | {d['title'][:90]} | {len(d['occurrences'])} |" for d in defects[:15]]
    return "\n".join(lines) + "\n"
