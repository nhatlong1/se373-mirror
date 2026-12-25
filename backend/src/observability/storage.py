import json
import logging
import os
import threading
from pathlib import Path
from typing import Any

from observability.trace_index import index_appended_record
from security.hook import mask_for_trace

logger = logging.getLogger(__name__)

DEFAULT_TRACE_DIR = os.getenv("LOCAL_TRACE_DIR", "traces")
_file_write_lock = threading.Lock()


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


def save_run_trace(
    workspace_id: str,
    trace_data: dict[str, Any],
    base_dir: str | None = None,
) -> str:
    """
    Save a completed run trace to the workspace-isolated JSONL file.
    Ensures 100% PII masking before writing via centralized security hook and thread-safe file appending.
    """
    if not workspace_id:
        raise ValueError("workspace_id is required to save trace.")

    # Enforce PII masking on the trace data before writing to disk through centralized hook
    sanitized_trace = mask_for_trace(trace_data, workspace_id=workspace_id)

    ws_dir = get_workspace_dir(workspace_id, base_dir=base_dir)
    trace_file = ws_dir / "trace.jsonl"

    json_line = json.dumps(sanitized_trace, ensure_ascii=False)
    payload = (json_line + "\n").encode("utf-8")

    with _file_write_lock, open(trace_file, "ab") as f:
        f.write(payload)
        f.flush()
        end_offset = f.tell()
    start_offset = max(0, end_offset - len(payload))

    try:
        index_appended_record(
            workspace_id=workspace_id,
            ws_dir=ws_dir,
            json_line=json_line,
            start_offset=start_offset,
            end_offset=end_offset,
        )
    except Exception as exc:  # noqa: BLE001 - trace.jsonl append is canonical; next read catches up
        logger.error(
            "Failed to update SQLite trace index for workspace_id=%s: %s",
            workspace_id,
            exc,
            exc_info=True,
        )

    return str(trace_file)


def get_workspace_traces(
    requester_workspace_id: str,
    target_workspace_id: str,
    limit: int = 50,
    base_dir: str | None = None,
) -> list[dict[str, Any]]:
    """
    Retrieve trace records for a workspace with strict tenant isolation.

    Raises:
        PermissionError: If requester_workspace_id != target_workspace_id.
    """
    if not requester_workspace_id or not target_workspace_id:
        raise ValueError("Both requester_workspace_id and target_workspace_id are required.")

    # Strict multi-tenant authorization check
    if requester_workspace_id != target_workspace_id:
        raise PermissionError(
            f"Access Denied: Cross-workspace trace access is strictly forbidden. "
            f"Requester '{requester_workspace_id}' cannot access traces of '{target_workspace_id}'."
        )

    root = get_trace_root(base_dir)
    trace_file = root / target_workspace_id / "trace.jsonl"

    if not trace_file.exists():
        return []

    records: list[dict[str, Any]] = []
    with open(trace_file, encoding="utf-8") as f:
        for line_no, line in enumerate(f, start=1):
            line_str = line.strip()
            if line_str:
                try:
                    records.append(json.loads(line_str))
                except json.JSONDecodeError as exc:
                    logger.warning(
                        "Skipping malformed JSONL trace record: workspace_id=%s line=%d error=%s",
                        target_workspace_id,
                        line_no,
                        exc.msg,
                    )
                    continue

    if limit > 0:
        return records[-limit:]
    return records


def get_run_trace(
    requester_workspace_id: str,
    target_workspace_id: str,
    run_id: str,
    base_dir: str | None = None,
) -> dict[str, Any] | None:
    """Retrieve a single run trace by run_id with strict tenant isolation."""
    traces = get_workspace_traces(
        requester_workspace_id=requester_workspace_id,
        target_workspace_id=target_workspace_id,
        limit=0,
        base_dir=base_dir,
    )
    for record in reversed(traces):
        if record.get("run_id") == run_id:
            return record
    return None
