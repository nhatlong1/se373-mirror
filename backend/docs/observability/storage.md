# Trace storage specifications

The trace storage module provides thread-safe, tenant-isolated filesystem persistence for agent interaction logs. Storage and access control logic is implemented in [src/observability/storage.py](../../src/observability/storage.py).

## Storage directory structure

Trace records persist within workspace-isolated directories beneath a configurable root path. The directory hierarchy enforces isolation at the filesystem level:

```
traces/
|-- iron-viet-fitness/
|   `-- trace.jsonl
|-- moc-mien-florist/
|   `-- trace.jsonl
`-- default/
    `-- trace.jsonl
```

### Root path resolution

The storage engine resolves the target root directory through `get_trace_root(base_dir: str | None = None)`:

- Explicit override: If `base_dir` is provided as an argument, it takes precedence.
- Environment variable: Evaluates `LOCAL_TRACE_DIR` (defaulting to `"traces"`).
- Absolute path handling: Returns absolute paths directly.
- Project root discovery: For relative paths, inspects `Path(__file__).resolve().parents[3] / p.name` to ensure consistent resolution regardless of current working directory.

### Partitioned workspace directories

The `get_workspace_dir(workspace_id: str, base_dir: str | None = None) -> Path` helper sanitizes workspace identifiers:

- Fallback identifier: Strips whitespace and substitutes `"default"` if `workspace_id` is empty.
- Directory creation: Recursively creates missing directory hierarchies via `target_dir.mkdir(parents=True, exist_ok=True)`.
- Return value: Returns the resolved `Path` targeting the workspace directory.

## Persistence operations

Trace persistence is append-only and thread-safe across concurrent server workers:

### Thread-safe append execution

The `save_run_trace(workspace_id: str, trace_data: dict[str, Any], base_dir: str | None = None) -> str` function executes the write sequence:

1. Workspace validation: Enforces non-empty `workspace_id`, raising `ValueError` if missing or blank.
2. In-memory data masking: Invokes `mask_sensitive_data(trace_data)` before disk serialization.
3. Serialization: Serializes the sanitized dictionary to JSON with UTF-8 character preservation (`ensure_ascii=False`).
4. Thread synchronization: Acquires the module-level mutex `_file_write_lock` before appending to `trace.jsonl` with a trailing newline.
5. Return value: Returns the string filesystem path of the modified `trace.jsonl` file.

## Tenant access control

Cross-tenant trace retrieval is strictly forbidden and actively enforced at the service interface:

### Access control contract

The `get_workspace_traces(requester_workspace_id: str, target_workspace_id: str, limit: int = 50, base_dir: str | None = None) -> list[dict[str, Any]]` function validates requester authority:

- Parameter validation: Raises `ValueError` if either `requester_workspace_id` or `target_workspace_id` is empty.
- Multi-tenant boundary check: Compares `requester_workspace_id` against `target_workspace_id`.
- Rejection behavior: If the IDs do not match, immediately raises `PermissionError` stating that cross-workspace trace access is forbidden.
- Safe log retrieval: Upon authorization, reads `trace.jsonl`, parses valid JSON lines, skips corrupted lines gracefully, and returns up to `limit` of the most recent entries.
- Path resolution behavior: Unlike `save_run_trace()`, which resolves relative paths via `get_trace_root()`, `get_workspace_traces()` constructs the trace file path directly as `(Path(base_dir) if base_dir else Path(DEFAULT_TRACE_DIR)) / target_workspace_id / "trace.jsonl"` without project root discovery.
