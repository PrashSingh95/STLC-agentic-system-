"""Web test-case DSL: one bounded vocabulary shared by the deterministic designer, agent proposals and the
Playwright generator. Validation enforces the run policy (authorized origins, read-only actions, locators that
were observed and verified unique during exploration) before any case can be rendered or executed."""
from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import urlparse

OPS = {"goto", "click", "fill", "press"}
ASSERTIONS = {
    "status_below", "status_between", "title_nonempty", "title_equals", "h1_present", "h1_equals",
    "text_visible", "locator_visible", "attribute_equals", "url_contains", "axe_no_violations",
    "no_horizontal_overflow", "no_console_errors", "visual_matches",
}
ORACLES = {"requirement", "approved_baseline", "standard_invariant", "observed_behavior", "hypothesis"}
CONFIDENCE = {"high", "medium", "low"}
PRIORITIES = {"P0", "P1", "P2", "P3"}
KINDS = {"navigation", "broken_link", "heading", "accessibility", "responsive", "console", "negative",
         "search", "ui_state", "requirement", "exploratory", "visual"}
SEVERITIES = {"critical", "high", "medium", "low", "info"}
KEYS = {"Enter", "Escape", "Tab", "ArrowDown", "ArrowUp"}
ID_RE = re.compile(r"^[A-Z][A-Z0-9]*-[A-Z0-9-]{1,40}$")
CASE_FIELDS = {"id", "title", "kind", "domain", "priority", "severity_if_failed", "steps", "assertions", "oracle",
               "requirement_ids", "source", "target_url", "safety", "scope"}
SCOPES = {"all", "primary"}  # "primary": run only on the first browser project (browser-independent checks)
SNAPSHOT_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,100}\.png$")

# JSON schema for agent proposals (strict tool input). Locator / assertion shapes are validated in code.
LOCATOR_SCHEMA = {"type": "object", "properties": {"role": {"type": "string"}, "name": {"type": "string"}},
                  "required": ["role", "name"], "additionalProperties": False}


def locator_key(loc: dict[str, Any] | None) -> tuple | None:
    if not isinstance(loc, dict):
        return None
    if loc.get("strategy", "role") == "role":
        return ("role", loc.get("role"), loc.get("name"))
    if loc.get("strategy") == "test_id":
        return ("test_id", loc.get("test_id"))
    return None


class MapIndex:
    """What exploration actually observed: URLs per origin and verified-unique locators per page."""

    def __init__(self, website_map: dict[str, Any], allowed_origins: list[str]):
        self.allowed_origins = set(allowed_origins)
        self.urls: set[str] = set()
        self.locators: dict[str, dict[tuple, str]] = {}  # url -> locator key -> safety
        for state in website_map.get("states", []):
            if state.get("kind") != "page":
                continue
            self.urls.add(state["url"])
            per_page = self.locators.setdefault(state["url"], {})
            for el in state.get("elements", []):
                key = locator_key(el.get("locator"))
                if key:
                    per_page[key] = el.get("safety", "not_exercised")

    def origin_ok(self, url: str) -> bool:
        p = urlparse(url)
        return p.scheme in ("http", "https") and f"{p.scheme}://{p.netloc}" in self.allowed_origins


def validate_case(case: dict[str, Any], index: MapIndex) -> list[str]:
    errs: list[str] = []
    cid = case.get("id", "?")
    unknown = set(case) - CASE_FIELDS
    if unknown:
        errs.append(f"{cid}: unknown fields {sorted(unknown)}")
    if not isinstance(case.get("id"), str) or not ID_RE.match(case["id"]):
        errs.append(f"{cid}: id must look like KIND-123")
    for field, allowed in (("kind", KINDS), ("priority", PRIORITIES), ("severity_if_failed", SEVERITIES)):
        if case.get(field) not in allowed:
            errs.append(f"{cid}: {field} must be one of {sorted(allowed)}")
    if case.get("scope", "all") not in SCOPES:
        errs.append(f"{cid}: scope must be one of {sorted(SCOPES)}")
    if not isinstance(case.get("title"), str) or not case["title"].strip():
        errs.append(f"{cid}: title required")
    oracle = case.get("oracle")
    if not isinstance(oracle, dict) or oracle.get("type") not in ORACLES or oracle.get("confidence") not in CONFIDENCE \
            or not isinstance(oracle.get("ref"), str) or not oracle["ref"]:
        errs.append(f"{cid}: oracle needs type in {sorted(ORACLES)}, non-empty ref and confidence")
    steps, assertions = case.get("steps"), case.get("assertions")
    if not isinstance(steps, list) or not steps or not isinstance(steps[0], dict) or steps[0].get("op") != "goto":
        errs.append(f"{cid}: steps must start with goto")
        return errs
    if not isinstance(assertions, list) or not assertions:
        errs.append(f"{cid}: at least one assertion required")
        return errs
    current = None
    for i, step in enumerate(steps):
        op = step.get("op") if isinstance(step, dict) else None
        if op not in OPS:
            errs.append(f"{cid}: step {i} op must be one of {sorted(OPS)}")
            continue
        if op == "goto":
            url = step.get("url")
            if not isinstance(url, str) or not index.origin_ok(url):
                errs.append(f"{cid}: step {i} goto url is not on an authorized origin")
            current = url
            continue
        key = locator_key(step.get("locator"))
        known = index.locators.get(current or "", {})
        if key is None or key not in known:
            errs.append(f"{cid}: step {i} {op} locator was not observed as unique on {current}")
            continue
        safety = known[key]
        if op == "click" and safety not in ("navigate", "toggle"):
            errs.append(f"{cid}: step {i} click target is classified '{safety}' (only navigate/toggle allowed)")
        if op in ("fill", "press") and safety != "search_input":
            errs.append(f"{cid}: step {i} {op} allowed only on GET search inputs (target is '{safety}')")
        if op == "fill" and (not isinstance(step.get("value"), str) or len(step["value"]) > 100):
            errs.append(f"{cid}: step {i} fill value must be a string <= 100 chars")
        if op == "press" and step.get("key") not in KEYS:
            errs.append(f"{cid}: step {i} key must be one of {sorted(KEYS)}")
        if op == "click" and safety == "navigate":
            current = None  # destination unknown until runtime; later locator steps would be unverifiable
    for j, a in enumerate(assertions):
        t = a.get("type") if isinstance(a, dict) else None
        if t not in ASSERTIONS:
            errs.append(f"{cid}: assertion {j} type must be one of {sorted(ASSERTIONS)}")
            continue
        if t in ("title_equals", "h1_equals", "text_visible", "url_contains") and not isinstance(a.get("value"), str):
            errs.append(f"{cid}: assertion {j} {t} needs string value")
        if t in ("locator_visible", "attribute_equals") and locator_key(a.get("locator")) is None:
            errs.append(f"{cid}: assertion {j} {t} needs a locator")
        if t == "visual_matches" and (not isinstance(a.get("name"), str) or not SNAPSHOT_RE.match(a["name"])):
            errs.append(f"{cid}: assertion {j} visual_matches needs a safe snapshot name like store.png")
        if t == "attribute_equals" and not (isinstance(a.get("attribute"), str) and a["attribute"].startswith("aria-")):
            errs.append(f"{cid}: assertion {j} attribute_equals supports aria-* attributes only")
    return errs


def describe_steps(case: dict[str, Any]) -> list[str]:
    """Human-readable reproduction steps."""
    out = []
    for s in case.get("steps", []):
        loc = s.get("locator") or {}
        target = f'{loc.get("role")} "{loc.get("name")}"' if loc.get("strategy", "role") == "role" else f'test id {loc.get("test_id")}'
        out.append({"goto": f"Open {s.get('url')}", "click": f"Click {target}",
                    "fill": f"Type {json.dumps(s.get('value'))} into {target}",
                    "press": f"Press {s.get('key')} in {target}"}[s["op"]])
    return out


def describe_assertion(a: dict[str, Any]) -> str:
    t = a["type"]
    return {
        "status_below": f"HTTP status < {a.get('value', 400)}",
        "status_between": f"HTTP status between {a.get('min')} and {a.get('max')}",
        "title_nonempty": "Document title is not empty",
        "title_equals": f"Title is {json.dumps(a.get('value'))}",
        "h1_present": "Page has a non-empty <h1>",
        "h1_equals": f"First <h1> is {json.dumps(a.get('value'))}",
        "text_visible": f"Text {json.dumps(a.get('value'))} is visible",
        "locator_visible": f"{(a.get('locator') or {}).get('role')} {json.dumps((a.get('locator') or {}).get('name'))} is visible",
        "attribute_equals": f"{a.get('attribute')} of {json.dumps((a.get('locator') or {}).get('name'))} is {json.dumps(a.get('value'))}",
        "url_contains": f"URL contains {json.dumps(a.get('value'))}",
        "axe_no_violations": f"No axe violations with impact {', '.join(a.get('impacts', ['serious', 'critical']))}",
        "no_horizontal_overflow": f"No horizontal overflow at {a.get('width', 375)}px width",
        "no_console_errors": "No console errors during load",
        "visual_matches": f"Screenshot matches approved baseline {a.get('name')} (max diff ratio {a.get('max_diff_ratio', 0.01)})",
    }[t]
