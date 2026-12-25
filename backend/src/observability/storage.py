import logging
import os
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from observability.trace_index import (
    append_trace_record,
    iter_workspace_records_jsonl,
    query_latest_run_record,
    query_workspace_records,
)
from observability.trace_index import (
    prune_workspace_traces as _prune_workspace_traces_db,
)
from observability.trace_writer import submit_trace_task
from security.hook import mask_for_trace

logger = logging.getLogger(__name__)

DEFAULT_TRACE_DIR = os.getenv("LOCAL_TRACE_DIR", "traces")
_PRUNE_EVERY_N_WRITES = 100
_PRUNE_MIN_INTERVAL_SECONDS = 300.0

_prune_schedule_lock = threading.Lock()
_writes_since_prune: dict[str, int] = {}
_last_prune_monotonic: dict[str, float] = {}


def get_trace_root(base_dir: str | None = None) -> Path:
    """Resolve trace directory root robustly across working directories."""
    if base_dir:
        return Path(base_dir)
    env_dir = os.getenv("LOCAL_TRACE_DIR", "traces")
    p = Path(env_dir)
    if p.is_absolute():
        return p
    project_root = Path(__file__).resolve().parents[3]
    if (project_root / p).exists() or (project_root / "traces").exists():
        return project_root / p.name
    return p


def get_workspace_dir(workspace_id: str, base_dir: str | None = None) -> Path:
    """Get the partitioned directory path for a workspace."""
    clean_ws = (workspace_id or "default").strip()
    root = get_trace_root(base_dir)
    target_dir = root / clean_ws
    target_dir.mkdir(parents=True, exist_ok=True)
    return target_dir


def _assert_same_workspace(requester_workspace_id: str, target_workspace_id: str) -> None:
    """Enforce strict multi-tenant workspace isolation."""
    if not requester_workspace_id or not target_workspace_id:
        raise ValueError("Both requester_workspace_id and target_workspace_id are required.")
    if requester_workspace_id != target_workspace_id:
        raise PermissionError(
            f"Access Denied: Cross-workspace trace access is strictly forbidden. "
            f"Requester '{requester_workspace_id}' cannot access traces of '{target_workspace_id}'."
        )


def _maybe_schedule_retention_prune(workspace_id: str, ws_dir: Path) -> None:
    """Periodically schedule off-thread trace retention pruning without blocking writes."""
    key = str(ws_dir)
    now = time.monotonic()
    should_prune = False
    with _prune_schedule_lock:
        count = _writes_since_prune.get(key, 0) + 1
        last = _last_prune_monotonic.get(key, 0.0)
        if count >= _PRUNE_EVERY_N_WRITES or (last > 0.0 and (now - last) >= _PRUNE_MIN_INTERVAL_SECONDS):
            _writes_since_prune[key] = 0
            _last_prune_monotonic[key] = now
            should_prune = True
        else:
            _writes_since_prune[key] = count
            if last == 0.0:
                _last_prune_monotonic[key] = now

    if not should_prune:
        return

    def _run_prune() -> None:
        try:
            _prune_workspace_traces_db(workspace_id, ws_dir, reclaim_space=True)
        except Exception as exc:  # noqa: BLE001 - background retention must never fail callers
            logger.warning(
                "Background trace retention prune failed for workspace_id=%s: %s",
                workspace_id,
                exc,
                exc_info=True,
            )

    submit_trace_task(_run_prune)


def save_run_trace(
    workspace_id: str,
    trace_data: dict[str, Any],
    base_dir: str | None = None,
) -> str:
    """Save a completed run trace to the workspace-isolated canonical SQLite WAL store.

    Enforces 100% PII masking via the centralized security hook before any payload
    reaches disk, and uses SQLite WAL ``BEGIN IMMEDIATE`` transactions for multi-worker
    concurrency without writing duplicate ``trace.jsonl`` files.
    """
    if not workspace_id:
        raise ValueError("workspace_id is required to save trace.")

    # Enforce PII masking on the trace data before writing to disk through centralized hook
    sanitized_trace = mask_for_trace(trace_data, workspace_id=workspace_id)

    ws_dir = get_workspace_dir(workspace_id, base_dir=base_dir)
    db_path = append_trace_record(
        workspace_id=workspace_id,
        ws_dir=ws_dir,
        record=sanitized_trace,
    )
    _maybe_schedule_retention_prune(workspace_id, ws_dir)
    return str(db_path)


def get_workspace_traces(
    requester_workspace_id: str,
    target_workspace_id: str,
    limit: int = 50,
    base_dir: str | None = None,
) -> list[dict[str, Any]]:
    """Retrieve trace records for a workspace from SQLite with strict tenant isolation.

    Automatically imports legacy ``trace.jsonl`` records on first open.

    Raises:
        PermissionError: If requester_workspace_id != target_workspace_id.
    """
    _assert_same_workspace(requester_workspace_id, target_workspace_id)
    root = get_trace_root(base_dir)
    ws_dir = root / target_workspace_id
    return query_workspace_records(
        workspace_id=target_workspace_id,
        ws_dir=ws_dir,
        limit=limit,
    )


def get_run_trace(
    requester_workspace_id: str,
    target_workspace_id: str,
    run_id: str,
    base_dir: str | None = None,
) -> dict[str, Any] | None:
    """Retrieve the latest run trace record by run_id with strict tenant isolation."""
    _assert_same_workspace(requester_workspace_id, target_workspace_id)
    root = get_trace_root(base_dir)
    ws_dir = root / target_workspace_id
    return query_latest_run_record(
        workspace_id=target_workspace_id,
        ws_dir=ws_dir,
        run_id=run_id,
    )


def iter_workspace_traces_jsonl(
    requester_workspace_id: str,
    target_workspace_id: str,
    *,
    base_dir: str | None = None,
    since: str | None = None,
    until: str | None = None,
    limit: int = 0,
) -> Iterator[str]:
    """Stream PII-masked workspace trace records as JSONL lines for on-demand audit export."""
    _assert_same_workspace(requester_workspace_id, target_workspace_id)
    root = get_trace_root(base_dir)
    ws_dir = root / target_workspace_id
    return iter_workspace_records_jsonl(
        workspace_id=target_workspace_id,
        ws_dir=ws_dir,
        since=since,
        until=until,
        limit=limit,
    )


def export_workspace_traces_jsonl(
    requester_workspace_id: str,
    target_workspace_id: str,
    output_path: str | Path | None = None,
    *,
    base_dir: str | None = None,
    since: str | None = None,
    until: str | None = None,
    limit: int = 0,
) -> str:
    """Export workspace traces on demand as JSONL (to a file path or returned as a string).

    Enforces strict per-workspace tenant isolation.
    """
    lines = iter_workspace_traces_jsonl(
        requester_workspace_id=requester_workspace_id,
        target_workspace_id=target_workspace_id,
        base_dir=base_dir,
        since=since,
        until=until,
        limit=limit,
    )
    if output_path is not None:
        dest = Path(output_path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        with dest.open("w", encoding="utf-8") as fh:
            for line in lines:
                fh.write(line)
        return str(dest)
    return "".join(lines)


def prune_workspace_traces(
    requester_workspace_id: str,
    target_workspace_id: str,
    *,
    max_age_days: int | None = None,
    max_runs: int | None = None,
    base_dir: str | None = None,
    reclaim_space: bool = True,
) -> dict[str, int]:
    """Enforce retention limits and reclaim space for a workspace with strict tenant isolation."""
    _assert_same_workspace(requester_workspace_id, target_workspace_id)
    root = get_trace_root(base_dir)
    ws_dir = root / target_workspace_id
    return _prune_workspace_traces_db(
        workspace_id=target_workspace_id,
        ws_dir=ws_dir,
        max_age_days=max_age_days,
        max_runs=max_runs,
        reclaim_space=reclaim_space,
    )
