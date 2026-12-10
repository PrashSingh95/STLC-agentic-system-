"""Approved visual baselines. A run only *proposes* screenshots; they become the comparison reference after an
explicit, logged human approval. Layout: artifacts/baselines/<origin-key>/<project>/<snapshot>.png + approvals.json"""
from __future__ import annotations

import datetime as dt
import getpass
import hashlib
import json
import os
import re
import shutil
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
BASELINES_DIR = Path(os.environ.get("STLC_BASELINES_DIR") or ROOT / "artifacts" / "baselines")
PROJECT_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,60}$")


def origin_key(origin: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", origin.lower()).strip("_")


def store_dir(origin: str, root: Path = BASELINES_DIR) -> Path:
    return root / origin_key(origin)


def available(origin: str, root: Path = BASELINES_DIR) -> dict[str, list[str]]:
    base = store_dir(origin, root)
    if not base.is_dir():
        return {}
    return {p.name: sorted(f.name for f in p.glob("*.png")) for p in sorted(base.iterdir()) if p.is_dir()}


def proposed(run_dir: Path) -> dict[str, list[str]]:
    base = run_dir / "visual" / "proposed"
    if not base.is_dir():
        return {}
    return {p.name: sorted(f.name for f in p.glob("*.png")) for p in sorted(base.iterdir()) if p.is_dir()}


def approve(run_dir: Path, origin: str, names: list[str] | None = None, projects: list[str] | None = None,
            approver: str | None = None, note: str = "", root: Path = BASELINES_DIR) -> list[dict[str, Any]]:
    """Copy proposed screenshots from a run into the approved store and append an audit record."""
    approver = approver or getpass.getuser()
    approved = []
    for project, files in proposed(run_dir).items():
        if projects and project not in projects or not PROJECT_RE.match(project):
            continue
        for name in files:
            if names and name not in names:
                continue
            src = run_dir / "visual" / "proposed" / project / name
            dst = store_dir(origin, root) / project / name
            dst.parent.mkdir(parents=True, exist_ok=True)
            replaced = dst.exists()
            shutil.copy2(src, dst)
            approved.append({"project": project, "name": name, "sha256": hashlib.sha256(dst.read_bytes()).hexdigest(),
                             "replaced_existing": replaced})
    if approved:
        log_path = store_dir(origin, root) / "approvals.json"
        log = json.loads(log_path.read_text()) if log_path.exists() else []
        log.append({"approved_at": dt.datetime.now(dt.timezone.utc).isoformat(), "approver": approver, "note": note,
                    "source_run": run_dir.name, "baselines": approved})
        log_path.write_text(json.dumps(log, indent=2), encoding="utf-8")
    return approved
