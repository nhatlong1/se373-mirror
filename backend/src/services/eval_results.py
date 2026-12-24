"""Eval dashboard (P3-T11 S10, de_tai_03 §5.a "dashboard eval"): read the structured files of the eval runner.

`python -m evals.run --all --tag <tag>` writes evals/results/<tag>/<stamp>/results.json (evals/harness/report.py).
This module lists those runs and returns per-suite checks + token/cost/latency usage. Individual cases are not
returned: they hold the synthetic data of every sample workspace, and the dashboard needs only aggregates.

STRICT CONSTRAINT: No regular expressions are used in this module.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from core.config import eval_results_dir

logger = logging.getLogger("bizcare.eval_results")

RESULTS_FILE = "results.json"
SAFE_NAME_CHARS = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_.")
SUITE_KEYS = ("uc", "title", "status", "metrics", "usage", "notes", "blocked_reason")
CHECK_KEYS = ("name", "target", "value", "passed", "result", "detail", "source")
META_KEYS = ("tag", "mode", "started_at", "finished_at", "duration_s", "model", "suites", "dataset_frozen_at")


def _sanitize_meta(raw_meta: Any) -> dict[str, Any]:
    """Return only safe display metadata, stripping host platform/python and internal drift paths."""
    if not isinstance(raw_meta, dict):
        return {}
    sanitized = {k: raw_meta.get(k) for k in META_KEYS if k in raw_meta}
    sha = raw_meta.get("dataset_combined_sha256")
    if isinstance(sha, str) and sha:
        sanitized["dataset_sha256"] = sha[:16]
    if "dataset_drift" in raw_meta:
        sanitized["dataset_drift"] = bool(raw_meta.get("dataset_drift"))
    return sanitized


def is_safe_name(value: str) -> bool:
    """A tag / timestamp folder name: no path separators, no '..'."""
    return bool(value) and value not in (".", "..") and all(ch in SAFE_NAME_CHARS for ch in value)


def _load(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        logger.warning("Cannot read eval result %s: %s", path, exc)
        return None
    return data if isinstance(data, dict) else None


def _counts(checks: list[dict[str, Any]]) -> dict[str, int]:
    return {
        "passed": sum(1 for c in checks if c.get("passed") is True),
        "failed": sum(1 for c in checks if c.get("passed") is False),
        "not_measured": sum(1 for c in checks if c.get("passed") is None),
    }


def list_runs() -> list[dict[str, Any]]:
    root = eval_results_dir()
    if not root.is_dir():
        return []
    runs: list[dict[str, Any]] = []
    for path in root.glob(f"*/*/{RESULTS_FILE}"):
        tag, stamp = path.parent.parent.name, path.parent.name
        if not (is_safe_name(tag) and is_safe_name(stamp)):
            continue
        data = _load(path)
        if data is None:
            continue
        raw_meta = data.get("meta")
        meta = raw_meta if isinstance(raw_meta, dict) else {}
        suites = [s for s in data.get("suites") or [] if isinstance(s, dict)]
        all_checks = [c for s in suites for c in s.get("checks") or [] if isinstance(c, dict)]
        runs.append(
            {
                "tag": tag,
                "stamp": stamp,
                "started_at": meta.get("started_at"),
                "mode": meta.get("mode"),
                "model": meta.get("model"),
                "dataset_sha256": (meta.get("dataset_combined_sha256") or "")[:16] or None,
                "dataset_drift": bool(meta.get("dataset_drift")),
                "suites": [
                    {
                        "uc": s.get("uc"),
                        "title": s.get("title"),
                        "status": s.get("status"),
                    }
                    for s in suites
                ],
                **_counts(all_checks),
            }
        )
    runs.sort(key=lambda r: str(r.get("started_at") or r["stamp"]), reverse=True)
    return runs


def run_detail(tag: str, stamp: str) -> dict[str, Any] | None:
    if not (is_safe_name(tag) and is_safe_name(stamp)):
        return None
    path = eval_results_dir() / tag / stamp / RESULTS_FILE
    if not path.is_file():
        return None
    data = _load(path)
    if data is None:
        return None
    suites = []
    for s in data.get("suites") or []:
        if not isinstance(s, dict):
            continue
        checks = [{k: c.get(k) for k in CHECK_KEYS} for c in s.get("checks") or [] if isinstance(c, dict)]
        suites.append({**{k: s.get(k) for k in SUITE_KEYS}, "checks": checks, **_counts(checks)})
    return {
        "tag": tag,
        "stamp": stamp,
        "meta": _sanitize_meta(data.get("meta")),
        "suites": suites,
        "dataset_checks": [
            {k: c.get(k) for k in CHECK_KEYS} for c in data.get("dataset_checks") or [] if isinstance(c, dict)
        ],
    }
