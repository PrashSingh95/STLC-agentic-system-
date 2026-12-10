"""Deterministic test designer: website-map.json (+ optional expectations) -> test-cases.json.

Every case carries an explicit oracle. Objective invariants (pages load, internal links resolve, axe
serious/critical rules, no phone-width overflow, unknown routes return 4xx, ARIA state contracts) and supplied
requirements can produce confirmed failures; observed behavior only seeds a regression baseline."""
from __future__ import annotations

import hashlib
import re
from typing import Any
from urllib.parse import urljoin, urlparse

from .dsl import MapIndex, validate_case


def _page_states(website_map):
    return [s for s in website_map.get("states", []) if s.get("kind") == "page" and s.get("status") == "explored"]


def _path(url: str) -> str:
    p = urlparse(url)
    return p.path + (f"?{p.query}" if p.query else "")


def snapshot_name(url: str) -> str:
    """Stable, filesystem-safe screenshot name for a page (same across runs, so baselines can be reused)."""
    p = urlparse(url)
    # Hyphens only: Playwright normalizes other separators in snapshot names, which would break baseline lookup.
    slug = re.sub(r"[^a-z0-9]+", "-", (p.path.strip("/") or "home").lower()).strip("-") or "home"
    if p.query:
        slug += "-q" + hashlib.sha256(p.query.encode()).hexdigest()[:8]
    return f"{slug[:90]}.png"


def design(website_map: dict[str, Any], expectations: dict[str, Any] | None = None, visual: dict[str, Any] | None = None) -> dict[str, Any]:
    origin = website_map["target"]["origin"]
    pages = _page_states(website_map)
    ok_pages = [s for s in pages if (s.get("http_status") or 0) < 400]
    cases: list[dict[str, Any]] = []
    n = {"c": 0}

    def add(kind, prefix, title, url, steps, assertions, oracle, priority, severity, requirement_ids=(), scope="all"):
        n["c"] += 1
        cases.append({"scope": scope, "id": f"{prefix}-{n['c']:03d}", "title": title, "kind": kind, "domain": "frontend",
                      "priority": priority, "severity_if_failed": severity, "target_url": url,
                      "steps": steps, "assertions": assertions, "oracle": oracle,
                      "requirement_ids": list(requirement_ids), "source": "deterministic_designer",
                      "safety": {"mutating": False}})

    inv = lambda ref, conf="high": {"type": "standard_invariant", "ref": ref, "confidence": conf}

    for s in ok_pages:
        url, p = s["url"], _path(s["url"])
        go = [{"op": "goto", "url": url}]
        add("navigation", "NAV", f"{p} loads with a title", url, go,
            [{"type": "status_below", "value": 400}, {"type": "title_nonempty"}], inv("page-must-load"), "P1", "high")
        add("heading", "H1", f"{p} has a primary heading", url, go, [{"type": "h1_present"}],
            inv("wcag-2.4.6-headings-best-practice", "medium"), "P3", "low")
        add("accessibility", "A11Y", f"{p} has no serious/critical axe violations", url, go,
            [{"type": "axe_no_violations", "impacts": ["serious", "critical"]}], inv("axe-core wcag2a/2aa/21a/21aa"), "P2", "medium",
            scope="primary")
        if visual is not None:
            add("visual", "VIS", f"{p} matches its approved visual baseline", url, go,
                [{"type": "visual_matches", "name": snapshot_name(url), "max_diff_ratio": float(visual.get("max_diff_ratio", 0.001))}],
                {"type": "approved_baseline", "ref": f"baseline:{snapshot_name(url)}", "confidence": "high"}, "P2", "medium")
        add("responsive", "RESP", f"{p} has no horizontal overflow at 375px", url, go,
            [{"type": "no_horizontal_overflow", "width": 375}], inv("responsive-no-horizontal-scroll"), "P2", "medium")
        add("console", "CONS", f"{p} loads without console errors", url, go, [{"type": "no_console_errors"}],
            inv("no-console-errors", "medium"), "P3", "low")

    broken: dict[str, list[dict]] = {}
    for link in website_map.get("broken_links", []):
        broken.setdefault(link["to"], []).append(link)
    for to, links in broken.items():
        sources = "; ".join(f'"{l["text"]}" on {_path(l["from"])}' for l in links)
        add("broken_link", "LINK", f"Internal link target {_path(to)} resolves (linked from {sources})", to,
            [{"op": "goto", "url": to}], [{"type": "status_below", "value": 400}],
            inv("internal-links-must-resolve"), "P1", "high")

    probe = urljoin(origin + "/", "__stlc_missing_" + hashlib.sha256(origin.encode()).hexdigest()[:8])
    add("negative", "NEG", "Unknown route returns a 4xx status (no soft-404)", probe, [{"op": "goto", "url": probe}],
        [{"type": "status_between", "min": 400, "max": 499}], inv("unknown-routes-return-4xx"), "P2", "medium")

    by_id = {s["id"]: s for s in website_map.get("states", [])}
    for t in website_map.get("transitions", []):
        if t["action"]["type"] != "toggle" or not t.get("observed"):
            continue
        obs, src = t["observed"], by_id.get(t["from"], {})
        if obs.get("after") is None or obs.get("after") == obs.get("before"):
            continue
        loc = t["action"]["locator"]
        assertions = [{"type": "attribute_equals", "locator": loc, "attribute": obs["attribute"], "value": obs["after"]}]
        add("ui_state", "UI", f'Activating {loc["role"]} "{loc["name"]}" on {_path(src.get("url", ""))} sets {obs["attribute"]}={obs["after"]}',
            src.get("url"), [{"op": "goto", "url": src.get("url")}, {"op": "click", "locator": loc}], assertions,
            inv("wai-aria-apg-tab-disclosure-state", "medium"), "P2", "medium")

    exp_search = (expectations or {}).get("search") or {}
    for ex in website_map.get("search", {}).get("exercised", []):
        if ex.get("error") or not ex.get("input"):
            continue
        src_url = by_id.get(ex["from_state"], {}).get("url")
        steps = [{"op": "goto", "url": src_url}, {"op": "fill", "locator": ex["input"], "value": ex["query"]},
                 {"op": "press", "locator": ex["input"], "key": "Enter"}]
        if exp_search.get("query") == ex["query"]:
            assertions = [{"type": "h1_equals", "value": exp_search["expected_heading"]}]
            if exp_search.get("expected_result"):
                assertions.append({"type": "text_visible", "value": exp_search["expected_result"]})
            oracle = {"type": "requirement", "ref": "expectations:search", "confidence": "high"}
            add("search", "SRCH", f'Search for "{ex["query"]}" shows the specified results', src_url, steps, assertions, oracle, "P1", "high", ["expectations:search"])
        else:
            assertions = [{"type": "h1_equals", "value": (ex.get("h1") or [""])[0]}]
            oracle = {"type": "observed_behavior", "ref": f"website-map:search:{ex['query']}", "confidence": "low"}
            add("search", "SRCH", f'Search for "{ex["query"]}" matches the observed baseline', src_url, steps, assertions, oracle, "P2", "info")

    for route, spec in ((expectations or {}).get("independent_expectations") or {}).items():
        url = urljoin(origin + "/", route.lstrip("/"))
        assertions = [{"type": "status_below", "value": 400}]
        if spec.get("title"):
            assertions.append({"type": "title_equals", "value": spec["title"]})
        if spec.get("h1"):
            assertions.append({"type": "h1_equals", "value": spec["h1"]})
        if spec.get("result"):
            assertions.append({"type": "text_visible", "value": spec["result"]})
        add("requirement", "REQ", f"{route} matches its specification", url, [{"op": "goto", "url": url}], assertions,
            {"type": "requirement", "ref": f"expectations:{route}", "confidence": "high"}, "P0", "high", [f"expectations:{route}"])

    return {"schema_version": "1.0", "run_id": website_map.get("run_id"), "target": website_map["target"],
            "cases": cases, "exclusions": [], "sources": ["deterministic_designer"] + (["expectations"] if expectations else [])}


def merge_proposals(test_cases: dict[str, Any], proposals: list[dict[str, Any]], index: MapIndex, source: str) -> dict[str, Any]:
    """Validate agent-proposed cases against the map and policy; keep valid ones, record rejections."""
    existing = {c["id"] for c in test_cases["cases"]}
    for prop in proposals:
        case = dict(prop)
        case.setdefault("domain", "frontend")
        case.setdefault("safety", {"mutating": False})
        case.setdefault("requirement_ids", [])
        case["source"] = source
        if case.get("id") in existing:
            case["id"] = f"{case['id']}-A"
        errors = validate_case(case, index)
        if errors:
            test_cases["exclusions"].append({"case": prop.get("id"), "source": source, "reason": "; ".join(errors)[:500]})
        else:
            test_cases["cases"].append(case)
            existing.add(case["id"])
    if source not in test_cases["sources"]:
        test_cases["sources"].append(source)
    return test_cases
