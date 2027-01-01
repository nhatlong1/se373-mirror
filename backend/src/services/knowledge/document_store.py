"""S3-compatible document store adapter implementing the S3 versioning architecture.

Layout relative to workspace bucket:
index.json
documents/{doc_key}/manifest.json
documents/{doc_key}/versions/{n:06d}/content
documents/{doc_key}/versions/{n:06d}/meta.json
audit/{doc_key}/{utc_ts}-{event_id}.json
"""

import hashlib
import json
import logging
import math
import os
import threading
import time
import unicodedata
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any
from uuid import uuid4

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

from core.config import WORKSPACE_ID_RE, get_settings
from core.logging import with_current_context
from observability.langfuse_client import langfuse_observation, update_langfuse_observation
from services.knowledge.index_cache import (
    DocumentIndexCache,
    get_shared_index_cache,
    notify_index_invalidated,
)
from services.knowledge.schemas import (
    AuditEvent,
    AuditEventType,
    DirectoryIndex,
    DocType,
    DocumentError,
    DocumentManifest,
    DocumentMetadata,
    DocumentState,
    IndexDocumentEntry,
    normalize_source_url,
)

logger = logging.getLogger(__name__)

DEFAULT_AUDIT_EVENTS_LIMIT = 50
MAX_AUDIT_EVENTS_LIMIT = 200
MAX_DOCUMENT_ERRORS_BATCH_SIZE = 50
DEFAULT_DOCUMENT_ERRORS_CONCURRENCY = 8
DEFAULT_S3_READ_CONCURRENCY = 8
MAX_RECONCILE_WORKERS_CAP = 16
SLOW_S3_CALL_MS = 1000.0
_CGROUP_V2_CPU_MAX = Path("/sys/fs/cgroup/cpu.max")
_CGROUP_V1_CPU_QUOTA = Path("/sys/fs/cgroup/cpu/cpu.cfs_quota_us")
_CGROUP_V1_CPU_PERIOD = Path("/sys/fs/cgroup/cpu/cpu.cfs_period_us")
_UNSET: Any = object()

_INDEX_LOCKS_GUARD = threading.Lock()
_WORKSPACE_INDEX_LOCKS: dict[str, threading.Lock] = {}


def _read_cgroup_cpu_quota() -> int | None:
    """Return integer CPU ceiling from Linux cgroup v2 or v1 quotas, or None when uncapped."""
    try:
        if _CGROUP_V2_CPU_MAX.is_file():
            parts = _CGROUP_V2_CPU_MAX.read_text(encoding="utf-8").strip().split()
            if len(parts) >= 2 and parts[0] != "max":
                quota = int(parts[0])
                period = int(parts[1])
                if quota > 0 and period > 0:
                    return max(1, math.ceil(quota / period))
    except (OSError, ValueError):
        # logging-guardrail: ignore[silent-except]: cgroup v2 files unavailable outside Linux containers
        pass

    try:
        if _CGROUP_V1_CPU_QUOTA.is_file() and _CGROUP_V1_CPU_PERIOD.is_file():
            quota = int(_CGROUP_V1_CPU_QUOTA.read_text(encoding="utf-8").strip())
            period = int(_CGROUP_V1_CPU_PERIOD.read_text(encoding="utf-8").strip())
            if quota > 0 and period > 0:
                return max(1, math.ceil(quota / period))
    except (OSError, ValueError):
        # logging-guardrail: ignore[silent-except]: cgroup v1 files unavailable outside Linux containers
        pass

    return None


def get_effective_cpu_count() -> int:
    """Return effective CPU count bounded by os.cpu_count() and container cgroup CPU quotas."""
    host_cpus = os.cpu_count() or 1
    quota_cpus = _read_cgroup_cpu_quota()
    if quota_cpus is not None and quota_cpus > 0:
        return max(1, min(host_cpus, quota_cpus))
    return max(1, host_cpus)


def resolve_reconcile_workers(
    max_workers: int | None = None,
    *,
    pool_cap: int | None = None,
    gate_limit: int | None = None,
) -> int:
    """Compute bounded reconciliation worker concurrency from host/container CPUs and pool limits.

    Args:
        max_workers: Explicit caller override; when provided, returned directly (clamped >= 1).
        pool_cap: Optional connection-pool or thread-pool ceiling.
        gate_limit: Optional AdmissionGate concurrency ceiling.

    Returns:
        Positive integer worker/semaphore concurrency limit.
    """
    if max_workers is not None:
        return max(1, int(max_workers))

    effective_cpus = get_effective_cpu_count()
    workers = min(max(effective_cpus * 2, 2), MAX_RECONCILE_WORKERS_CAP)
    if pool_cap is not None:
        workers = min(workers, max(1, int(pool_cap)))
    if gate_limit is not None:
        workers = min(workers, max(1, int(gate_limit)))
    return max(1, workers)


def get_workspace_index_lock(workspace_id: str) -> threading.Lock:
    """Acquire the fine-grained per-workspace lock dedicated strictly to index.json S3 mutations.

    Args:
        workspace_id: Tenant workspace identifier.

    Returns:
        Process-wide lock guarding the workspace index.json mutations.
    """
    with _INDEX_LOCKS_GUARD:
        if workspace_id not in _WORKSPACE_INDEX_LOCKS:
            _WORKSPACE_INDEX_LOCKS[workspace_id] = threading.Lock()
        return _WORKSPACE_INDEX_LOCKS[workspace_id]


def validate_workspace_id(workspace_id: str) -> str:
    """Validate tenant workspace ID against strict security and injective mapping rules.

    Args:
        workspace_id: Tenant workspace identifier.

    Returns:
        The validated workspace_id.

    Raises:
        ValueError: If workspace_id does not conform to ^[a-z0-9][a-z0-9-]{1,58}[a-z0-9]$.
    """
    if not isinstance(workspace_id, str) or not WORKSPACE_ID_RE.match(workspace_id):
        raise ValueError(
            f"Invalid workspace_id '{workspace_id}'. Must be 3-60 characters, "
            "lowercase alphanumeric and hyphens only, starting and ending with alphanumeric."
        )
    return workspace_id


class InvalidDocIdError(ValueError):
    """Raised when a document identifier fails normalization or path-safety validation."""


def normalize_doc_id(doc_id: str) -> str:
    """Normalize and validate doc_id as a relative NFC POSIX path.

    Args:
        doc_id: Raw relative document path or identifier.

    Returns:
        Normalized NFC POSIX path without leading or trailing slashes.

    Raises:
        InvalidDocIdError: If doc_id is empty, contains NUL bytes, starts with a leading
            slash or backslash, is an absolute or drive-qualified path, contains traversal
            or empty segments ('.', '..'), or has any segment exceeding 255 UTF-8 bytes.
    """
    normalized = unicodedata.normalize("NFC", doc_id).strip()
    if not normalized or "\x00" in normalized:
        raise InvalidDocIdError(f"Invalid doc_id '{doc_id}': must be a non-empty path.")

    # Reject prepending '/' and '\' after Unicode/whitespace normalization and before pathlib checks.
    if normalized.startswith(("/", "\\")):
        raise InvalidDocIdError(f"Invalid doc_id '{doc_id}': Path traversal or absolute path is not allowed.")

    normalized = normalized.replace("\\", "/").rstrip("/")
    if not normalized:
        raise InvalidDocIdError(f"Invalid doc_id '{doc_id}': must be a non-empty path.")

    # Keep BOTH PurePosixPath and PureWindowsPath (never replace with OS-dependent Path, and do not
    # remove either check as an optimization without maintainer approval):
    # - normalize_doc_id receives raw untrusted strings from HTTP path params, multipart form fields
    #   before router staging, and direct DocumentStore or KnowledgeService callers.
    # - Path instantiates WindowsPath on Windows (Path("/etc/passwd").is_absolute() is False) and
    #   PosixPath on Linux (Path("C:/a/b").is_absolute() is False).
    # - PureWindowsPath.anchor (drive and root) also catches Windows drive-relative paths ("C:foo.md",
    #   "D:foo.md", "1:b") whose is_absolute() is False but which resolve against per-drive CWDs or
    #   drop staging_root on Windows Path joins.
    # - Checking both PurePosixPath.anchor and PureWindowsPath.anchor keeps the pathlib guard
    #   self-contained across POSIX and Windows rules even if the leading-slash check above changes.
    if PurePosixPath(normalized).anchor or PureWindowsPath(normalized).anchor:
        raise InvalidDocIdError(f"Invalid doc_id '{doc_id}': Path traversal or absolute path is not allowed.")

    # Strict '.' and empty-segment ('//') rejection:
    # normalize_doc_id returns raw `normalized` (not PurePosixPath(normalized).as_posix()), and
    # DocumentStore.get_doc_key hashes SHA-256(normalized) while Path.relative_to strips '.' and '//'.
    # Leaving '.' or '//' uncollapsed would split S3 keys and diverge from staged paths.
    # Observation for future impact: if strict '.' rejection causes caller friction or extra
    # pre-normalization detours, evaluate returning canonical PurePosixPath(normalized).as_posix()
    # instead (while still rejecting bare '.', './', empty strings, and '..' traversal).
    segments = normalized.split("/")
    for seg in segments:
        if not seg or seg in (".", ".."):
            raise InvalidDocIdError(f"Invalid doc_id '{doc_id}': Path traversal or empty segments are forbidden.")
        if len(seg.encode("utf-8")) > 255:
            raise InvalidDocIdError(f"Invalid doc_id '{doc_id}': path segment exceeds 255 UTF-8 bytes.")

    return normalized


class DocumentStore:
    """Manages raw document versioning, manifests, and audit logging in S3."""

    WORKSPACE_BUCKET_PREFIX: str = "ws-"
    DEFAULT_TIMEOUT: float = 30.0
    DEFAULT_MAX_ATTEMPTS: int = 3
    _index_cache: DocumentIndexCache | None = None
    _use_shared_index_cache: bool = False

    def __init__(
        self,
        endpoint_url: str | None = None,
        access_key: str | None = None,
        secret_key: str | None = None,
        region_name: str | None = None,
        max_pool_connections: int = 10,
        timeout: float = DEFAULT_TIMEOUT,
        max_attempts: int = DEFAULT_MAX_ATTEMPTS,
        use_shared_index_cache: bool = False,
    ) -> None:
        """Initialize the S3 client backing tenant document storage.

        Args:
            endpoint_url: Optional S3-compatible endpoint; defaults to settings.
            access_key: Optional S3 access key; defaults to settings.
            secret_key: Optional S3 secret key; defaults to settings.
            region_name: Optional S3 region; defaults to settings.
            max_pool_connections: Minimum connection pool size, clamped to at least 10.
            timeout: Connect and read timeout in seconds.
            max_attempts: Maximum standard retry attempts per S3 request.
            use_shared_index_cache: Whether ``get_index`` should use the shared L1/L2 index cache.

        Raises:
            ValueError: If endpoint, credentials, or region resolve to empty.
        """
        settings = get_settings()
        self.endpoint_url = endpoint_url or settings.fs_s3_endpoint
        self.access_key = access_key or settings.seaweedfs_access_key
        self.secret_key = secret_key or settings.seaweedfs_secret_key
        self.region_name = region_name or settings.fs_s3_region
        self.max_pool_connections = max(max_pool_connections, 10)
        self.timeout = timeout
        self.max_attempts = max_attempts

        if not self.endpoint_url or not self.access_key or not self.secret_key or not self.region_name:
            raise ValueError("S3 endpoint URL, credentials, and region must be provided.")

        self._s3 = boto3.client(
            "s3",
            endpoint_url=self.endpoint_url,
            aws_access_key_id=self.access_key,
            aws_secret_access_key=self.secret_key,
            region_name=self.region_name,
            config=Config(
                max_pool_connections=self.max_pool_connections,
                connect_timeout=self.timeout,
                read_timeout=self.timeout,
                retries={"mode": "standard", "max_attempts": self.max_attempts},
            ),
        )
        self._s3.meta.events.register("needs-retry.s3.*", self._on_s3_retry)
        self._index_cache: DocumentIndexCache | None = None
        self._use_shared_index_cache: bool = bool(use_shared_index_cache)

    def _get_active_index_cache(self) -> DocumentIndexCache | None:
        """Return the index cache bound to this store, or None for uncached direct S3 reads."""
        if self._index_cache is not None:
            return self._index_cache
        if self._use_shared_index_cache:
            return get_shared_index_cache()
        return None

    def _invalidate_index_caches(self, workspace_id: str) -> None:
        """Invalidate local L1, shared L1/Valkey L2, and registered catalog caches after index writes."""
        if self._index_cache is not None:
            self._index_cache.invalidate(workspace_id)
        shared_cache = get_shared_index_cache()
        if shared_cache is not self._index_cache:
            shared_cache.invalidate(workspace_id)
        notify_index_invalidated(workspace_id, self)

    def _on_s3_retry(
        self,
        attempts: int = 0,
        operation: Any = None,
        response: Any = None,
        caught_exception: BaseException | None = None,
        request_dict: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> None:
        """Emit WARNING on S3 retry and ERROR when retries are exhausted.

        Args:
            attempts: Retry attempt count reported by botocore.
            operation: botocore operation model for the failing request.
            response: Optional tuple of HTTP response and parsed body.
            caught_exception: Exception that triggered the retry, if any.
            request_dict: Request metadata carrying the target URL.
            **kwargs: Additional botocore event arguments.
        """
        status_code: int | None = None
        if response is not None:
            http_resp, _ = response
            status_code = http_resp.status_code
        is_retryable_status = status_code is not None and (status_code >= 500 or status_code == 429)
        if caught_exception is None and not is_retryable_status:
            return
        op_name = operation.name if operation is not None else "unknown"
        url = (request_dict or {}).get("url", "")
        bucket = url.split("/")[3] if url.count("/") >= 3 else "unknown"
        err_summary = str(caught_exception) if caught_exception is not None else f"HTTP {status_code}"
        if attempts >= self.max_attempts:
            logger.error(
                "S3 retry exhausted (op=%s, bucket=%s, attempt=%d): %s",
                op_name,
                bucket,
                attempts,
                err_summary,
                exc_info=caught_exception if caught_exception is not None else False,
            )
            return
        logger.warning(
            "S3 retry (op=%s, bucket=%s, attempt=%d): %s",
            op_name,
            bucket,
            attempts,
            err_summary,
        )

    def _call_s3(self, operation: str, /, **kwargs: Any) -> Any:
        """Execute an S3 client operation with latency timing, error logging, and fail-open Langfuse spans."""
        bucket = kwargs.get("Bucket")
        key = kwargs.get("Key")
        span_meta: dict[str, Any] = {"operation": operation}
        if bucket is not None:
            span_meta["bucket"] = str(bucket)
        if key is not None:
            span_meta["key"] = str(key)

        start_time = time.perf_counter()
        with langfuse_observation(
            f"s3.{operation}",
            as_type="span",
            metadata=span_meta,
            record_exception_as_error=False,
            require_active_trace=True,
        ) as lf_obs:
            method = getattr(self._s3, operation)
            try:
                resp = method(**kwargs)
            except ClientError as exc:
                duration_ms = round((time.perf_counter() - start_time) * 1000.0, 2)
                err_code = str(exc.response.get("Error", {}).get("Code", ""))
                http_status = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
                is_not_found = err_code in ("404", "NoSuchBucket", "NoSuchKey", "NotFound") or http_status == 404
                if is_not_found:
                    logger.debug(
                        "S3 operation not found (op=%s, bucket=%s, code=%s, status=%s, duration_ms=%.2f)",
                        operation,
                        bucket or "unknown",
                        err_code or "404",
                        http_status,
                        duration_ms,
                        extra={
                            "operation": operation,
                            "bucket": bucket,
                            "error_code": err_code,
                            "http_status": http_status,
                            "duration_ms": duration_ms,
                        },
                    )
                    update_langfuse_observation(
                        lf_obs,
                        output={"status": "not_found", "http_status": http_status or 404},
                        metadata={
                            **span_meta,
                            "error_code": err_code,
                            "http_status": http_status or 404,
                            "duration_ms": duration_ms,
                        },
                    )
                else:
                    logger.error(
                        "S3 operation failed (op=%s, bucket=%s, code=%s, status=%s, duration_ms=%.2f)",
                        operation,
                        bucket or "unknown",
                        err_code or "unknown",
                        http_status,
                        duration_ms,
                        exc_info=True,
                        extra={
                            "operation": operation,
                            "bucket": bucket,
                            "error_code": err_code,
                            "http_status": http_status,
                            "duration_ms": duration_ms,
                        },
                    )
                    update_langfuse_observation(
                        lf_obs,
                        level="ERROR",
                        status_message=f"{err_code or 'ClientError'} (HTTP {http_status})",
                        metadata={
                            **span_meta,
                            "error_code": err_code,
                            "http_status": http_status,
                            "duration_ms": duration_ms,
                        },
                    )
                raise
            except Exception as exc:
                duration_ms = round((time.perf_counter() - start_time) * 1000.0, 2)
                logger.error(
                    "S3 operation error (op=%s, bucket=%s, duration_ms=%.2f): %s",
                    operation,
                    bucket or "unknown",
                    duration_ms,
                    exc,
                    exc_info=True,
                    extra={
                        "operation": operation,
                        "bucket": bucket,
                        "duration_ms": duration_ms,
                        "error_type": type(exc).__name__,
                    },
                )
                update_langfuse_observation(
                    lf_obs,
                    level="ERROR",
                    status_message=f"{type(exc).__name__}: {exc}",
                    metadata={
                        **span_meta,
                        "duration_ms": duration_ms,
                        "error_type": type(exc).__name__,
                    },
                )
                raise

            duration_ms = round((time.perf_counter() - start_time) * 1000.0, 2)
            http_status = resp.get("ResponseMetadata", {}).get("HTTPStatusCode") if isinstance(resp, dict) else None
            update_langfuse_observation(
                lf_obs,
                output={"status": "ok", "http_status": http_status},
                metadata={
                    **span_meta,
                    "http_status": http_status,
                    "duration_ms": duration_ms,
                },
            )
            if duration_ms >= SLOW_S3_CALL_MS:
                logger.warning(
                    "Slow S3 operation (op=%s, bucket=%s, status=%s, duration_ms=%.2f)",
                    operation,
                    bucket or "unknown",
                    http_status,
                    duration_ms,
                    extra={
                        "operation": operation,
                        "bucket": bucket,
                        "http_status": http_status,
                        "duration_ms": duration_ms,
                    },
                )
            else:
                logger.debug(
                    "S3 operation completed (op=%s, bucket=%s, status=%s, duration_ms=%.2f)",
                    operation,
                    bucket or "unknown",
                    http_status,
                    duration_ms,
                    extra={
                        "operation": operation,
                        "bucket": bucket,
                        "http_status": http_status,
                        "duration_ms": duration_ms,
                    },
                )
            return resp

    @classmethod
    def get_workspace_bucket(cls, workspace_id: str) -> str:
        """Derive standard workspace bucket name from workspace identifier.

        Args:
            workspace_id: Tenant workspace identifier.

        Returns:
            Bucket name in the form ws-{workspace_id}.
        """
        valid_id = validate_workspace_id(workspace_id)
        return f"{cls.WORKSPACE_BUCKET_PREFIX}{valid_id}"

    @staticmethod
    def get_doc_key(doc_id: str) -> str:
        """Derive standard SHA-256 hex digest for normalized doc_id.

        Args:
            doc_id: Relative document path or identifier.

        Returns:
            SHA-256 hex digest of the normalized document identifier.
        """
        normalized = normalize_doc_id(doc_id)
        return hashlib.sha256(normalized.encode("utf-8")).hexdigest()

    @staticmethod
    def get_content_key(doc_key: str, version: int) -> str:
        """Derive S3 storage key for document version raw binary content.

        Args:
            doc_key: SHA-256 document key.
            version: Positive integer document version.

        Returns:
            S3 object key for the version content blob.
        """
        return f"documents/{doc_key}/versions/{version:06d}/content"

    @staticmethod
    def get_normalized_key(doc_key: str, version: int) -> str:
        """Derive S3 storage key for immutable ingest-time normalized.md."""
        return f"documents/{doc_key}/versions/{version:06d}/normalized.md"

    @staticmethod
    def get_tables_key(doc_key: str, version: int) -> str:
        """Derive S3 storage key for immutable ingest-time tables.json."""
        return f"documents/{doc_key}/versions/{version:06d}/tables.json"

    @staticmethod
    def get_meta_key(doc_key: str, version: int) -> str:
        """Derive S3 storage key for document version meta.json.

        Args:
            doc_key: SHA-256 document key.
            version: Positive integer document version.

        Returns:
            S3 object key for the version metadata document.
        """
        return f"documents/{doc_key}/versions/{version:06d}/meta.json"

    @staticmethod
    def get_manifest_key(doc_key: str) -> str:
        """Derive S3 storage key for document manifest.json.

        Args:
            doc_key: SHA-256 document key.

        Returns:
            S3 object key for the document manifest.
        """
        return f"documents/{doc_key}/manifest.json"

    @staticmethod
    def get_index_key() -> str:
        """Derive S3 storage key for directory index.json.

        Returns:
            Constant S3 object key for the workspace directory index.
        """
        return "index.json"

    def is_bucket_exists(self, workspace_id: str) -> bool:
        """Check if workspace bucket exists without creating it.

        Args:
            workspace_id: Tenant workspace identifier.

        Returns:
            True if the bucket exists, False if S3 reports it missing.

        Raises:
            ClientError: If S3 returns an error other than bucket-not-found.
        """
        bucket = self.get_workspace_bucket(workspace_id)
        try:
            self._call_s3("head_bucket", Bucket=bucket)
            return True
        except ClientError as exc:
            error_code = str(exc.response.get("Error", {}).get("Code", ""))
            status_code = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
            if error_code in ("404", "NoSuchBucket", "NotFound") or status_code == 404:
                return False
            raise

    def list_workspaces(self) -> list[str]:
        """Discover and return all workspace IDs from S3 bucket prefixes.

        Returns:
            Sorted workspace identifiers whose buckets match the ws- prefix.
        """
        resp = self._call_s3("list_buckets")
        workspaces: list[str] = []
        for b in resp.get("Buckets", []):
            name = b.get("Name", "")
            if name.startswith(self.WORKSPACE_BUCKET_PREFIX):
                ws_id = name[len(self.WORKSPACE_BUCKET_PREFIX) :]
                try:
                    validate_workspace_id(ws_id)
                    workspaces.append(ws_id)
                except ValueError:
                    continue
        return sorted(workspaces)

    def ensure_bucket_exists(self, workspace_id: str) -> str:
        """Ensure the tenant-isolated bucket exists in S3-compatible storage.

        Args:
            workspace_id: Tenant workspace identifier.

        Returns:
            Bucket name backing the workspace.

        Raises:
            ClientError: If S3 returns an error other than bucket-not-found.
        """
        bucket = self.get_workspace_bucket(workspace_id)
        try:
            self._call_s3("head_bucket", Bucket=bucket)
            return bucket
        except ClientError as exc:
            error_code = str(exc.response.get("Error", {}).get("Code", ""))
            status_code = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
            if error_code in ("404", "NoSuchBucket", "NotFound") or status_code == 404:
                kwargs: dict[str, Any] = {"Bucket": bucket}
                if self.region_name != "us-east-1":
                    kwargs["CreateBucketConfiguration"] = {"LocationConstraint": self.region_name}
                try:
                    self._call_s3("create_bucket", **kwargs)
                except ClientError as create_exc:
                    create_code = str(create_exc.response.get("Error", {}).get("Code", ""))
                    if create_code not in (
                        "BucketAlreadyOwnedByYou",
                        "BucketAlreadyExists",
                    ):
                        raise
                logger.info("Created S3 bucket: %s", bucket)
                return bucket
            raise

    def _get_manifest_from_bucket(self, bucket: str, doc_key: str) -> DocumentManifest | None:
        """Fetch and parse manifest.json directly from S3 without a head_bucket pre-check."""
        key = self.get_manifest_key(doc_key)
        try:
            resp = self._call_s3("get_object", Bucket=bucket, Key=key)
            raw = resp["Body"].read().decode("utf-8")
            return DocumentManifest.model_validate_json(raw)
        except ClientError as exc:
            code = str(exc.response.get("Error", {}).get("Code", ""))
            status_code = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
            if code in ("404", "NoSuchBucket", "NoSuchKey", "NotFound") or status_code == 404:
                return None
            raise

    def get_manifest(self, workspace_id: str, doc_key: str) -> DocumentManifest | None:
        """Fetch and parse document manifest.json if it exists.

        Args:
            workspace_id: Tenant workspace identifier.
            doc_key: SHA-256 document key.

        Returns:
            Parsed DocumentManifest, or None when the bucket or object is missing.

        Raises:
            ClientError: If S3 returns an error other than bucket/object-not-found.
        """
        bucket = self.get_workspace_bucket(workspace_id)
        return self._get_manifest_from_bucket(bucket, doc_key)

    def get_document_error(
        self,
        workspace_id: str,
        doc_key: str,
        *,
        check_bucket: bool = True,
    ) -> DocumentError | None:
        """Fetch only the persisted last_error field from a document manifest.

        Args:
            workspace_id: Tenant workspace identifier.
            doc_key: SHA-256 document key.
            check_bucket: Whether to run an S3 head_bucket check first. Batch callers
                should verify bucket existence once and pass check_bucket=False.

        Returns:
            Persisted DocumentError if present on the manifest, otherwise None.
        """
        if check_bucket and not self.is_bucket_exists(workspace_id):
            return None
        bucket = self.get_workspace_bucket(workspace_id)
        manifest = self._get_manifest_from_bucket(bucket, doc_key)
        if manifest is None:
            return None
        return manifest.last_error

    def _get_version_metadata_from_bucket(
        self,
        bucket: str,
        doc_key: str,
        version: int,
    ) -> DocumentMetadata | None:
        """Fetch and parse versions/{version:06d}/meta.json directly from S3 without a head_bucket pre-check."""
        key = self.get_meta_key(doc_key, version)
        try:
            resp = self._call_s3("get_object", Bucket=bucket, Key=key)
            raw = resp["Body"].read().decode("utf-8")
            return DocumentMetadata.model_validate_json(raw)
        except ClientError as exc:
            code = str(exc.response.get("Error", {}).get("Code", ""))
            status_code = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
            if code in ("404", "NoSuchBucket", "NoSuchKey", "NotFound") or status_code == 404:
                return None
            raise

    def get_version_metadata(
        self,
        workspace_id: str,
        doc_key: str,
        version: int,
    ) -> DocumentMetadata | None:
        """Fetch and parse versions/{version:06d}/meta.json if it exists.

        Args:
            workspace_id: Tenant workspace identifier.
            doc_key: SHA-256 document key.
            version: Positive integer document version.

        Returns:
            Parsed DocumentMetadata, or None when the bucket or object is missing.

        Raises:
            ClientError: If S3 returns an error other than bucket/object-not-found.
        """
        bucket = self.get_workspace_bucket(workspace_id)
        return self._get_version_metadata_from_bucket(bucket, doc_key, version)

    def list_version_metadata(
        self,
        workspace_id: str,
        doc_key: str,
        latest_version: int,
        *,
        check_bucket: bool = True,
        max_workers: int = DEFAULT_S3_READ_CONCURRENCY,
    ) -> list[DocumentMetadata]:
        """Fetch metadata for versions 1..latest_version with bounded concurrency.

        Args:
            workspace_id: Tenant workspace identifier.
            doc_key: SHA-256 document key.
            latest_version: Highest version number to fetch (inclusive).
            check_bucket: Whether to run a single head_bucket check before fetching.
            max_workers: Maximum concurrent S3 get_object workers.

        Returns:
            Parsed DocumentMetadata records ordered by ascending version number.
        """
        if latest_version <= 0:
            return []
        if check_bucket and not self.is_bucket_exists(workspace_id):
            return []

        bucket = self.get_workspace_bucket(workspace_id)
        versions = range(1, latest_version + 1)
        worker_count = max(1, min(max_workers, latest_version))
        if worker_count == 1:
            fetched = [self._get_version_metadata_from_bucket(bucket, doc_key, v) for v in versions]
        else:
            with ThreadPoolExecutor(max_workers=worker_count) as pool:
                futures = [
                    pool.submit(with_current_context(self._get_version_metadata_from_bucket, bucket, doc_key, v))
                    for v in versions
                ]
                fetched = [future.result() for future in futures]
        return [meta for meta in fetched if meta is not None]

    def _get_index_from_s3(self, workspace_id: str) -> DirectoryIndex:
        """Fetch and parse workspace index.json directly from S3 without a head_bucket pre-check."""
        now_iso = datetime.now(UTC).isoformat()
        bucket = self.get_workspace_bucket(workspace_id)
        key = self.get_index_key()
        try:
            resp = self._call_s3("get_object", Bucket=bucket, Key=key)
            raw = resp["Body"].read().decode("utf-8")
            return DirectoryIndex.model_validate_json(raw)
        except ClientError as exc:
            code = str(exc.response.get("Error", {}).get("Code", ""))
            status_code = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
            if code in ("404", "NoSuchBucket", "NoSuchKey", "NotFound") or status_code == 404:
                return DirectoryIndex(workspace_id=workspace_id, updated_at=now_iso, documents=[])
            raise

    def get_index(self, workspace_id: str) -> DirectoryIndex:
        """Fetch and parse workspace index.json, returning an empty index if missing.

        Args:
            workspace_id: Tenant workspace identifier.

        Returns:
            Parsed DirectoryIndex, or an empty index when the bucket or object is missing.

        Raises:
            ClientError: If S3 returns an error other than bucket/object-not-found.
        """
        validate_workspace_id(workspace_id)
        cache = self._get_active_index_cache()
        if cache is not None:
            cached = cache.get(workspace_id)
            if cached is not None:
                return cached

        directory_index = self._get_index_from_s3(workspace_id)
        if cache is not None:
            cache.set(workspace_id, directory_index)
        return directory_index

    @staticmethod
    def _should_skip_index_upsert(existing: IndexDocumentEntry, entry: IndexDocumentEntry) -> bool:
        """Return True when conflict guards reject overwriting ``existing`` with ``entry``."""
        # Never downgrade an ACTIVE document to STORED for the same version
        if (
            existing.state == DocumentState.ACTIVE
            and entry.state == DocumentState.STORED
            and existing.active_version == entry.active_version
        ):
            return True
        # Never overwrite a newer entry with an older timestamp
        return existing.updated_at > entry.updated_at

    def _record_index_entry(
        self,
        bucket: str,
        workspace_id: str,
        entry: IndexDocumentEntry,
        now_iso: str,
        *,
        update_index: bool = True,
        index_entry_collector: Callable[[IndexDocumentEntry], None] | None = None,
    ) -> None:
        """Collect an index entry and/or immediately upsert it into S3 index.json."""
        if index_entry_collector is not None:
            index_entry_collector(entry)
        if update_index:
            self._upsert_index_entry(bucket, workspace_id, entry, now_iso)

    def _upsert_index_entry(self, bucket: str, workspace_id: str, entry: IndexDocumentEntry, now_iso: str) -> None:
        """Update or insert a document entry in index.json.

        Args:
            bucket: Workspace bucket containing the index.
            workspace_id: Tenant workspace identifier.
            entry: Index entry to insert or update.
            now_iso: ISO timestamp recorded for the mutation.
        """
        with get_workspace_index_lock(workspace_id):
            cache = self._get_active_index_cache()
            if cache is not None:
                cache.invalidate_l1(workspace_id)
            directory_index = self.get_index(workspace_id)
            existing = next(
                (d for d in directory_index.documents if d.doc_key == entry.doc_key),
                None,
            )
            if existing is not None and self._should_skip_index_upsert(existing, entry):
                return

            updated_docs = [d for d in directory_index.documents if d.doc_key != entry.doc_key]
            updated_docs.append(entry)
            updated_docs.sort(key=lambda d: d.doc_id)
            directory_index.documents = updated_docs
            directory_index.updated_at = now_iso

            self._call_s3(
                "put_object",
                Bucket=bucket,
                Key=self.get_index_key(),
                Body=directory_index.model_dump_json(indent=2).encode("utf-8"),
                ContentType="application/json",
            )
            self._invalidate_index_caches(workspace_id)

    def batch_upsert_index_entries(
        self,
        workspace_id: str,
        entries: Sequence[IndexDocumentEntry],
        now_iso: str | None = None,
    ) -> None:
        """Batch-merge multiple document index entries into index.json in a single S3 read/write cycle.

        Acquires ``get_workspace_index_lock`` once, downloads ``index.json`` once, merges
        all entries via a ``doc_key`` dictionary while enforcing both conflict guards
        (no ``ACTIVE`` -> ``STORED`` downgrade for the same ``active_version``, and no
        overwriting a newer ``updated_at`` timestamp), sorts once by ``doc_id``, and
        uploads ``index.json`` once.

        Args:
            workspace_id: Tenant workspace identifier.
            entries: Sequence of index entries to merge.
            now_iso: Optional ISO timestamp recorded on the index; defaults to current UTC time.
        """
        if not entries:
            return

        bucket = self.ensure_bucket_exists(workspace_id)
        resolved_now = now_iso or datetime.now(UTC).isoformat()

        with get_workspace_index_lock(workspace_id):
            cache = self._get_active_index_cache()
            if cache is not None:
                cache.invalidate_l1(workspace_id)
            directory_index = self.get_index(workspace_id)
            by_key: dict[str, IndexDocumentEntry] = {d.doc_key: d for d in directory_index.documents}
            changed = False

            for entry in entries:
                existing = by_key.get(entry.doc_key)
                if existing is not None and self._should_skip_index_upsert(existing, entry):
                    continue
                by_key[entry.doc_key] = entry
                changed = True

            if not changed:
                return

            directory_index.documents = sorted(by_key.values(), key=lambda d: d.doc_id)
            directory_index.updated_at = resolved_now

            self._call_s3(
                "put_object",
                Bucket=bucket,
                Key=self.get_index_key(),
                Body=directory_index.model_dump_json(indent=2).encode("utf-8"),
                ContentType="application/json",
            )
            self._invalidate_index_caches(workspace_id)

    def _remove_index_entry(self, bucket: str, workspace_id: str, doc_key: str, now_iso: str) -> None:
        """Remove a document entry from index.json.

        Args:
            bucket: Workspace bucket containing the index.
            workspace_id: Tenant workspace identifier.
            doc_key: SHA-256 document key to remove.
            now_iso: ISO timestamp recorded for the mutation.
        """
        with get_workspace_index_lock(workspace_id):
            cache = self._get_active_index_cache()
            if cache is not None:
                cache.invalidate_l1(workspace_id)
            directory_index = self.get_index(workspace_id)
            directory_index.documents = [d for d in directory_index.documents if d.doc_key != doc_key]
            directory_index.updated_at = now_iso

            self._call_s3(
                "put_object",
                Bucket=bucket,
                Key=self.get_index_key(),
                Body=directory_index.model_dump_json(indent=2).encode("utf-8"),
                ContentType="application/json",
            )
            self._invalidate_index_caches(workspace_id)

    def _write_audit_event(self, bucket: str, doc_key: str, event: AuditEvent) -> str:
        """Write an append-only audit event to audit/{doc_key}/{utc_ts}-{event_id}.json.

        Args:
            bucket: Workspace bucket receiving the audit object.
            doc_key: SHA-256 document key the event describes.
            event: Audit event to serialize.

        Returns:
            S3 object key of the written audit event.
        """
        audit_key = event.format_key(doc_key)
        self._call_s3(
            "put_object",
            Bucket=bucket,
            Key=audit_key,
            Body=event.model_dump_json(indent=2).encode("utf-8"),
            ContentType="application/json",
        )
        return audit_key

    @staticmethod
    def _index_entry_from_manifest(manifest: DocumentManifest) -> IndexDocumentEntry:
        """Project a DocumentManifest into its compact DirectoryIndex entry.

        Args:
            manifest: Source document manifest.

        Returns:
            IndexDocumentEntry populated with the nine manifest summary fields.
        """
        return IndexDocumentEntry(
            doc_id=manifest.doc_id,
            doc_key=manifest.doc_key,
            state=manifest.state,
            active_version=manifest.active_version,
            latest_version=manifest.latest_version,
            updated_at=manifest.updated_at,
            source_url=manifest.source_url,
            show_quote=manifest.show_quote,
            has_error=manifest.last_error is not None,
        )

    def _commit_manifest_change(
        self,
        bucket: str,
        workspace_id: str,
        manifest: DocumentManifest,
        actor: str,
        event_type: AuditEventType,
        from_state: DocumentState,
        *,
        version: int | None = None,
        sha256: str | None = None,
        detail: dict[str, Any] | None = None,
        update_index: bool = True,
        index_entry_collector: Callable[[IndexDocumentEntry], None] | None = None,
        remove_from_index: bool = False,
    ) -> str:
        """Persist manifest.json, synchronize index.json, and write an AuditEvent in order.

        Args:
            bucket: Workspace S3 bucket name.
            workspace_id: Tenant workspace identifier.
            manifest: Updated document manifest to persist.
            actor: Identity of the actor performing the transition.
            event_type: Lifecycle audit event type to record.
            from_state: Pre-transition document lifecycle state.
            version: Optional audit event version override; defaults to ``manifest.active_version``.
            sha256: Optional audit event content digest override; defaults to ``manifest.active_sha256``.
            detail: Optional audit event detail payload.
            update_index: Whether to immediately upsert into S3 index.json when not removing.
            index_entry_collector: Optional callback receiving the projected index entry for batching.
            remove_from_index: When True, remove the document entry from index.json instead of upserting.

        Returns:
            S3 object key of the written audit event.
        """
        self._call_s3(
            "put_object",
            Bucket=bucket,
            Key=self.get_manifest_key(manifest.doc_key),
            Body=manifest.model_dump_json(indent=2).encode("utf-8"),
            ContentType="application/json",
        )

        if remove_from_index:
            self._remove_index_entry(bucket, workspace_id, manifest.doc_key, manifest.updated_at)
        else:
            entry = self._index_entry_from_manifest(manifest)
            self._record_index_entry(
                bucket,
                workspace_id,
                entry,
                manifest.updated_at,
                update_index=update_index,
                index_entry_collector=index_entry_collector,
            )

        audit_event = AuditEvent(
            event_id=str(uuid4()),
            at=manifest.updated_at,
            actor=actor,
            doc_id=manifest.doc_id,
            event=event_type,
            from_state=from_state,
            to_state=manifest.state,
            version=manifest.active_version if version is None else version,
            sha256=manifest.active_sha256 if sha256 is None else sha256,
            detail=detail or {},
        )
        return self._write_audit_event(bucket, manifest.doc_key, audit_event)

    def check_ingest_candidate(
        self,
        workspace_id: str,
        doc_id: str,
        content_bytes: bytes,
        *,
        update_index: bool = True,
        index_entry_collector: Callable[[IndexDocumentEntry], None] | None = None,
    ) -> tuple[int, bool, DocumentState]:
        """Evaluate candidate content against existing manifest for version allocation and no-op check.

        Args:
            workspace_id: Tenant workspace ID.
            doc_id: Relative document POSIX path.
            content_bytes: Raw candidate bytes.
            update_index: Whether to immediately heal index.json if out of sync.
            index_entry_collector: Optional callback receiving healed index entries.

        Returns:
            Tuple of (allocated_or_active_version, is_unchanged, current_state).
        """
        norm_doc_id = normalize_doc_id(doc_id)
        doc_key = self.get_doc_key(norm_doc_id)
        file_sha256 = hashlib.sha256(content_bytes).hexdigest()

        manifest = self.get_manifest(workspace_id, doc_key)
        if manifest is None:
            return 1, False, DocumentState.NONE

        if manifest.state == DocumentState.DELETED:
            return manifest.latest_version + 1, False, DocumentState.DELETED

        if file_sha256 in (manifest.latest_sha256, manifest.active_sha256):
            if manifest.state != DocumentState.DELETED:
                manifest_has_error = manifest.last_error is not None
                if not update_index:
                    if index_entry_collector is not None:
                        index_entry_collector(self._index_entry_from_manifest(manifest))
                else:
                    index = self.get_index(workspace_id)
                    existing = next((e for e in index.documents if e.doc_key == doc_key), None)
                    if existing is None or existing.state != manifest.state or existing.has_error != manifest_has_error:
                        bucket = self.ensure_bucket_exists(workspace_id)
                        entry = self._index_entry_from_manifest(manifest)
                        self._record_index_entry(
                            bucket,
                            workspace_id,
                            entry,
                            manifest.updated_at,
                            update_index=update_index,
                            index_entry_collector=index_entry_collector,
                        )
            return manifest.active_version, True, manifest.state

        return manifest.latest_version + 1, False, manifest.state

    def store_document(
        self,
        workspace_id: str,
        doc_id: str,
        version: int,
        filename: str,
        content_bytes: bytes,
        actor: str,
        extra_metadata: dict[str, Any] | None = None,
        doc_type: DocType = DocType.MARKDOWN,
        title: str | None = None,
        source_url: str | None = None,
        show_quote: bool | None = None,
        normalized_markdown: str | None = None,
        tables_payload: dict[str, Any] | None = None,
        *,
        update_index: bool = True,
        index_entry_collector: Callable[[IndexDocumentEntry], None] | None = None,
    ) -> str:
        """Store a document following the S3 layout and state machine write order.

        1. versions/{n:06d}/content
        2. versions/{n:06d}/meta.json
        3. documents/{doc_key}/manifest.json
        4. index.json
        5. audit/{doc_key}/{utc_ts}-{event_id}.json

        Args:
            workspace_id: Tenant workspace ID.
            doc_id: Normalized relative POSIX path.
            version: Contiguous positive integer document revision.
            filename: Original file name.
            content_bytes: Binary contents of the document.
            actor: Identity of actor performing the write.
            extra_metadata: Optional dictionary of additional audit details.
            doc_type: Document format type.
            title: Customer-facing document title.

        Returns:
            The content storage key path.

        Raises:
            ValueError: If version is not a positive integer or violates contiguity.
        """
        if not isinstance(version, int) or version < 1:
            raise ValueError(f"version must be a positive integer >= 1, got {version!r}")

        norm_doc_id = normalize_doc_id(doc_id)
        bucket = self.ensure_bucket_exists(workspace_id)
        doc_key = self.get_doc_key(norm_doc_id)

        existing_manifest = self.get_manifest(workspace_id, doc_key)
        file_sha256 = hashlib.sha256(content_bytes).hexdigest()

        # Crash recovery between manifest write and index write on previous run:
        if (
            existing_manifest is not None
            and version == existing_manifest.latest_version
            and existing_manifest.latest_sha256 == file_sha256
        ):
            entry = self._index_entry_from_manifest(existing_manifest)
            self._record_index_entry(
                bucket,
                workspace_id,
                entry,
                existing_manifest.updated_at,
                update_index=update_index,
                index_entry_collector=index_entry_collector,
            )
            return self.get_content_key(doc_key, version)

        expected_version = 1 if existing_manifest is None else existing_manifest.latest_version + 1
        if version != expected_version:
            raise ValueError(
                f"Version {version} violates contiguity: expected version {expected_version} "
                f"(latest_version={existing_manifest.latest_version if existing_manifest else 0})."
            )

        file_sha256 = hashlib.sha256(content_bytes).hexdigest()
        size_bytes = len(content_bytes)
        content_key = self.get_content_key(doc_key, version)
        meta_key = self.get_meta_key(doc_key, version)
        manifest_key = self.get_manifest_key(doc_key)
        now_iso = datetime.now(UTC).isoformat()

        # 1. Write immutable content bytes and optional ingest-time derived artifacts
        self._call_s3(
            "put_object",
            Bucket=bucket,
            Key=content_key,
            Body=content_bytes,
            ContentType="application/octet-stream",
        )
        if normalized_markdown is not None:
            self._call_s3(
                "put_object",
                Bucket=bucket,
                Key=self.get_normalized_key(doc_key, version),
                Body=normalized_markdown.encode("utf-8"),
                ContentType="text/markdown; charset=utf-8",
            )
        if tables_payload is not None:
            self._call_s3(
                "put_object",
                Bucket=bucket,
                Key=self.get_tables_key(doc_key, version),
                Body=json.dumps(tables_payload, ensure_ascii=False).encode("utf-8"),
                ContentType="application/json",
            )

        # 2. Write meta.json with conditional write (If-None-Match: *) as cross-process guard
        meta = DocumentMetadata(
            schema_version=1,
            doc_id=norm_doc_id,
            doc_key=doc_key,
            version=version,
            filename=filename,
            doc_type=doc_type,
            title=title or filename,
            size_bytes=size_bytes,
            sha256=file_sha256,
            content_key=content_key,
            created_at=now_iso,
            created_by=actor,
            indexed_at=None,
            chunk_count=None,
            content_deleted_at=None,
        )
        self._call_s3(
            "put_object",
            Bucket=bucket,
            Key=meta_key,
            Body=meta.model_dump_json(indent=2).encode("utf-8"),
            ContentType="application/json",
            IfNoneMatch="*",
        )

        # 3. Write mutable manifest.json
        from_state = existing_manifest.state if existing_manifest else DocumentState.NONE
        to_state = DocumentState.STORED

        resolved_source_url = (
            normalize_source_url(source_url)
            if source_url is not None
            else (existing_manifest.source_url if existing_manifest else None)
        )
        resolved_show_quote = (
            bool(show_quote)
            if show_quote is not None
            else (existing_manifest.show_quote if existing_manifest else True)
        )

        manifest = DocumentManifest(
            schema_version=1,
            workspace_id=workspace_id,
            doc_id=norm_doc_id,
            doc_key=doc_key,
            doc_type=doc_type,
            state=to_state,
            latest_version=version,
            latest_sha256=file_sha256,
            active_version=version,
            active_sha256=file_sha256,
            indexed_version=(existing_manifest.indexed_version if existing_manifest else None),
            created_at=(existing_manifest.created_at if existing_manifest else now_iso),
            updated_at=now_iso,
            source_url=resolved_source_url,
            show_quote=resolved_show_quote,
        )
        # 3-5. Write mutable manifest.json, update index.json, and write append-only audit event
        audit_key = self._commit_manifest_change(
            bucket,
            workspace_id,
            manifest,
            actor,
            AuditEventType.INGEST,
            from_state,
            version=version,
            sha256=file_sha256,
            detail=extra_metadata or {},
            update_index=update_index,
            index_entry_collector=index_entry_collector,
        )

        logger.info(
            "Stored document version %d at %s/%s (manifest: %s, audit: %s)",
            version,
            bucket,
            content_key,
            manifest_key,
            audit_key,
        )
        return content_key

    def record_indexed(
        self,
        workspace_id: str,
        doc_id: str,
        version: int,
        chunk_count: int,
        actor: str = "system",
        *,
        update_index: bool = True,
        index_entry_collector: Callable[[IndexDocumentEntry], None] | None = None,
    ) -> DocumentManifest:
        """Record successful Qdrant indexing, transitioning document state to ACTIVE.

        Args:
            workspace_id: Tenant workspace ID.
            doc_id: Relative document POSIX path.
            version: Version being marked as indexed.
            chunk_count: Number of chunks persisted to Qdrant.
            actor: Identity of the actor recording the index.

        Returns:
            Updated DocumentManifest in ACTIVE state.

        Raises:
            ValueError: If the document is missing, not STORED, or the version
                does not match the active version.
        """
        norm_doc_id = normalize_doc_id(doc_id)
        doc_key = self.get_doc_key(norm_doc_id)
        bucket = self.ensure_bucket_exists(workspace_id)

        manifest = self.get_manifest(workspace_id, doc_key)
        if manifest is None:
            raise ValueError(f"Document '{norm_doc_id}' does not exist.")
        if manifest.state != DocumentState.STORED:
            if manifest.state == DocumentState.ACTIVE and manifest.indexed_version == version:
                return manifest  # Idempotent re-run
            raise ValueError(
                f"Cannot index document '{norm_doc_id}' in state {manifest.state}: only STORED is permitted."
            )

        if version != manifest.active_version:
            raise ValueError(
                f"Cannot record indexed version {version} for '{norm_doc_id}': "
                f"active_version is {manifest.active_version}."
            )

        meta = self.get_version_metadata(workspace_id, doc_key, version)
        if meta is None:
            raise ValueError(f"Version {version} metadata not found for '{norm_doc_id}'.")

        now_iso = datetime.now(UTC).isoformat()
        from_state = manifest.state

        # Update meta.json with indexed_at and chunk_count
        meta.indexed_at = now_iso
        meta.chunk_count = chunk_count
        self._call_s3(
            "put_object",
            Bucket=bucket,
            Key=self.get_meta_key(doc_key, version),
            Body=meta.model_dump_json(indent=2).encode("utf-8"),
            ContentType="application/json",
        )

        # Update manifest.json, index.json, and emit audit event
        manifest.state = DocumentState.ACTIVE
        manifest.indexed_version = version
        manifest.last_error = None
        manifest.updated_at = now_iso
        self._commit_manifest_change(
            bucket,
            workspace_id,
            manifest,
            actor,
            AuditEventType.INDEX,
            from_state,
            version=version,
            sha256=meta.sha256,
            detail={"chunk_count": chunk_count},
            update_index=update_index,
            index_entry_collector=index_entry_collector,
        )
        logger.info(
            "Document '%s' transitioned to ACTIVE (version=%d, chunks=%d, ws=%s)",
            norm_doc_id,
            version,
            chunk_count,
            workspace_id,
        )
        return manifest

    def record_index_failed(
        self,
        workspace_id: str,
        doc_id: str,
        version: int,
        error_message: str,
        actor: str = "system",
        *,
        update_index: bool = True,
        index_entry_collector: Callable[[IndexDocumentEntry], None] | None = None,
    ) -> DocumentManifest:
        """Record Qdrant indexing failure, keeping state STORED and setting last_error.

        Args:
            workspace_id: Tenant workspace ID.
            doc_id: Relative document POSIX path.
            version: Version whose indexing failed.
            error_message: Failure detail recorded on the manifest.
            actor: Identity of the actor recording the failure.

        Returns:
            Updated DocumentManifest in STORED state with the recorded error.

        Raises:
            ValueError: If the document is missing or is RETRACTED or DELETED.
        """
        norm_doc_id = normalize_doc_id(doc_id)
        doc_key = self.get_doc_key(norm_doc_id)
        bucket = self.ensure_bucket_exists(workspace_id)

        manifest = self.get_manifest(workspace_id, doc_key)
        if manifest is None:
            raise ValueError(f"Document '{norm_doc_id}' does not exist.")
        if manifest.state in (DocumentState.DELETED, DocumentState.RETRACTED):
            raise ValueError(f"Cannot record index failure for document '{norm_doc_id}' in state {manifest.state}.")

        now_iso = datetime.now(UTC).isoformat()
        from_state = manifest.state

        manifest.state = DocumentState.STORED
        manifest.last_error = DocumentError(
            stage="index",
            message=error_message,
            at=now_iso,
        )
        manifest.updated_at = now_iso
        self._commit_manifest_change(
            bucket,
            workspace_id,
            manifest,
            actor,
            AuditEventType.INDEX_FAILED,
            from_state,
            version=version,
            detail={"error": error_message},
            update_index=update_index,
            index_entry_collector=index_entry_collector,
        )
        logger.warning(
            "Document '%s' recorded INDEX_FAILED (version=%d, ws=%s): %s",
            norm_doc_id,
            version,
            workspace_id,
            error_message,
        )
        return manifest

    def rollback(
        self,
        workspace_id: str,
        doc_id: str,
        target_version: int,
        actor: str,
        reason: str = "",
    ) -> DocumentManifest:
        """Rollback active_version to target_version without allocating a new version.

        Transitions from ACTIVE, STORED, or RETRACTED to STORED.

        Args:
            workspace_id: Tenant workspace ID.
            doc_id: Relative document POSIX path.
            target_version: Version to restore as the active version.
            actor: Identity of the actor performing the rollback.
            reason: Optional explanation recorded in the audit event.

        Returns:
            Updated DocumentManifest pointing at the target version.

        Raises:
            ValueError: If the document is missing or DELETED, or the target
                version is out of range.
        """
        norm_doc_id = normalize_doc_id(doc_id)
        doc_key = self.get_doc_key(norm_doc_id)
        bucket = self.ensure_bucket_exists(workspace_id)

        manifest = self.get_manifest(workspace_id, doc_key)
        if manifest is None:
            raise ValueError(f"Document '{norm_doc_id}' does not exist.")
        if manifest.state == DocumentState.DELETED:
            raise ValueError(f"Cannot rollback DELETED document '{norm_doc_id}'.")

        if target_version < 1 or target_version > manifest.latest_version:
            raise ValueError(f"target_version {target_version} is out of range (1..{manifest.latest_version}).")

        if target_version == manifest.active_version and manifest.state == DocumentState.ACTIVE:
            raise ValueError(f"Version {target_version} is already active for '{norm_doc_id}'.")

        meta = self.get_version_metadata(workspace_id, doc_key, target_version)
        if meta is None or meta.content_deleted_at is not None:
            raise ValueError(f"Version {target_version} content has been deleted or is missing.")

        now_iso = datetime.now(UTC).isoformat()
        from_state = manifest.state
        prev_active = manifest.active_version

        manifest.state = DocumentState.STORED
        manifest.active_version = target_version
        manifest.active_sha256 = meta.sha256
        # Enforce STORED invariant: indexed_version is null or differs from active_version
        manifest.indexed_version = None
        manifest.retracted_at = None
        manifest.retracted_by = None
        manifest.last_error = None
        manifest.updated_at = now_iso

        self._commit_manifest_change(
            bucket,
            workspace_id,
            manifest,
            actor,
            AuditEventType.ROLLBACK,
            from_state,
            version=target_version,
            sha256=meta.sha256,
            detail={
                "reason": reason,
                "previous_active_version": prev_active,
            },
        )
        logger.info(
            "Document '%s' rollback to version %d (ws=%s, actor=%s)",
            norm_doc_id,
            target_version,
            workspace_id,
            actor,
        )
        return manifest

    def retract(
        self,
        workspace_id: str,
        doc_id: str,
        actor: str,
        reason: str = "",
    ) -> DocumentManifest:
        """Transition document from ACTIVE or STORED (or idempotently RETRACTED) to RETRACTED.

        Args:
            workspace_id: Tenant workspace ID.
            doc_id: Relative document POSIX path.
            actor: Identity of the actor performing the retraction.
            reason: Optional explanation recorded in the audit event.

        Returns:
            Updated DocumentManifest in RETRACTED state.

        Raises:
            ValueError: If the document is missing or already DELETED.
        """
        norm_doc_id = normalize_doc_id(doc_id)
        doc_key = self.get_doc_key(norm_doc_id)
        bucket = self.ensure_bucket_exists(workspace_id)

        manifest = self.get_manifest(workspace_id, doc_key)
        if manifest is None:
            raise ValueError(f"Document '{norm_doc_id}' does not exist.")
        if manifest.state == DocumentState.DELETED:
            raise ValueError(f"Cannot retract DELETED document '{norm_doc_id}'.")
        if manifest.state == DocumentState.RETRACTED:
            return manifest  # Idempotent re-run: preserve timestamps and audit event

        now_iso = datetime.now(UTC).isoformat()
        from_state = manifest.state

        manifest.state = DocumentState.RETRACTED
        manifest.indexed_version = None
        manifest.retracted_at = now_iso
        manifest.retracted_by = actor
        manifest.last_error = None
        manifest.updated_at = now_iso

        self._commit_manifest_change(
            bucket,
            workspace_id,
            manifest,
            actor,
            AuditEventType.RETRACT,
            from_state,
            detail={"reason": reason},
        )
        logger.info(
            "Document '%s' transitioned to RETRACTED (ws=%s, actor=%s)",
            norm_doc_id,
            workspace_id,
            actor,
        )
        return manifest

    def delete_document(
        self,
        workspace_id: str,
        doc_id: str,
        actor: str,
        reason: str = "",
    ) -> DocumentManifest:
        """Delete all version content bytes for a RETRACTED document and transition to DELETED.

        Args:
            workspace_id: Tenant workspace ID.
            doc_id: Relative document POSIX path.
            actor: Identity of the actor performing the deletion.
            reason: Optional explanation recorded in the audit event.

        Returns:
            Updated DocumentManifest in DELETED state.

        Raises:
            ValueError: If the document is missing or is not RETRACTED.
        """
        norm_doc_id = normalize_doc_id(doc_id)
        doc_key = self.get_doc_key(norm_doc_id)
        if not self.is_bucket_exists(workspace_id):
            raise ValueError(f"Document '{norm_doc_id}' does not exist.")
        bucket = self.get_workspace_bucket(workspace_id)

        manifest = self.get_manifest(workspace_id, doc_key)
        if manifest is None:
            raise ValueError(f"Document '{norm_doc_id}' does not exist.")
        if manifest.state == DocumentState.DELETED:
            return manifest  # Idempotent re-run: preserve timestamps and audit event
        if manifest.state != DocumentState.RETRACTED:
            raise ValueError(
                f"Document '{norm_doc_id}' must be in RETRACTED state before delete (current: {manifest.state})."
            )

        now_iso = datetime.now(UTC).isoformat()
        from_state = manifest.state

        for v in range(1, manifest.latest_version + 1):
            self._call_s3("delete_object", Bucket=bucket, Key=self.get_content_key(doc_key, v))
            self._call_s3("delete_object", Bucket=bucket, Key=self.get_normalized_key(doc_key, v))
            self._call_s3("delete_object", Bucket=bucket, Key=self.get_tables_key(doc_key, v))
            meta = self.get_version_metadata(workspace_id, doc_key, v)
            if meta is not None and meta.content_deleted_at is None:
                meta.content_deleted_at = now_iso
                self._call_s3(
                    "put_object",
                    Bucket=bucket,
                    Key=self.get_meta_key(doc_key, v),
                    Body=meta.model_dump_json(indent=2).encode("utf-8"),
                    ContentType="application/json",
                )

        manifest.state = DocumentState.DELETED
        manifest.indexed_version = None
        manifest.deleted_at = now_iso
        manifest.deleted_by = actor
        manifest.updated_at = now_iso

        self._commit_manifest_change(
            bucket,
            workspace_id,
            manifest,
            actor,
            AuditEventType.DELETE,
            from_state,
            detail={"reason": reason},
            remove_from_index=True,
        )
        logger.info(
            "Document '%s' transitioned to DELETED (ws=%s, actor=%s)",
            norm_doc_id,
            workspace_id,
            actor,
        )
        return manifest

    def read_version_content(self, workspace_id: str, doc_id: str, version: int) -> bytes:
        """Read raw bytes of a specific document version from S3.

        Args:
            workspace_id: Tenant workspace ID.
            doc_id: Relative document POSIX path.
            version: Version whose content bytes are read.

        Returns:
            Raw content bytes of the requested version.

        Raises:
            FileNotFoundError: If the bucket or version object does not exist.
        """
        norm_doc_id = normalize_doc_id(doc_id)
        doc_key = self.get_doc_key(norm_doc_id)
        if not self.is_bucket_exists(workspace_id):
            raise FileNotFoundError(
                f"Content for document '{norm_doc_id}' version {version} has been deleted or does not exist."
            )
        bucket = self.get_workspace_bucket(workspace_id)
        key = self.get_content_key(doc_key, version)
        try:
            resp = self._call_s3("get_object", Bucket=bucket, Key=key)
            return resp["Body"].read()
        except ClientError as exc:
            code = str(exc.response.get("Error", {}).get("Code", ""))
            if code in ("404", "NoSuchKey", "NotFound"):
                raise FileNotFoundError(
                    f"Content for document '{norm_doc_id}' version {version} has been deleted or does not exist."
                ) from exc
            raise

    def _read_optional_version_text(self, workspace_id: str, key: str) -> str | None:
        if not self.is_bucket_exists(workspace_id):
            return None
        bucket = self.get_workspace_bucket(workspace_id)
        try:
            resp = self._call_s3("get_object", Bucket=bucket, Key=key)
            return resp["Body"].read().decode("utf-8")
        except ClientError as exc:
            code = str(exc.response.get("Error", {}).get("Code", ""))
            if code in ("404", "NoSuchKey", "NotFound"):
                return None
            raise

    def read_version_normalized_markdown(self, workspace_id: str, doc_id: str, version: int) -> str | None:
        """Read ingest-time derived normalized.md for a version, or None if absent (legacy version)."""
        doc_key = self.get_doc_key(normalize_doc_id(doc_id))
        return self._read_optional_version_text(workspace_id, self.get_normalized_key(doc_key, version))

    def read_version_tables(self, workspace_id: str, doc_id: str, version: int) -> dict[str, Any] | None:
        """Read ingest-time derived tables.json for a version, or None if absent (legacy version)."""
        doc_key = self.get_doc_key(normalize_doc_id(doc_id))
        raw = self._read_optional_version_text(workspace_id, self.get_tables_key(doc_key, version))
        return json.loads(raw) if raw is not None else None

    def read_active_content(self, workspace_id: str, doc_id: str) -> bytes:
        """Read raw bytes of the currently active version in two GETs (manifest -> content).

        Args:
            workspace_id: Tenant workspace ID.
            doc_id: Relative document POSIX path.

        Returns:
            Raw content bytes of the active version.

        Raises:
            FileNotFoundError: If the document is missing, deleted, or its
                content object does not exist.
        """
        norm_doc_id = normalize_doc_id(doc_id)
        doc_key = self.get_doc_key(norm_doc_id)
        manifest = self.get_manifest(workspace_id, doc_key)
        if manifest is None:
            raise FileNotFoundError(f"Document '{norm_doc_id}' not found.")
        if manifest.state == DocumentState.DELETED:
            raise FileNotFoundError(f"Document '{norm_doc_id}' has been deleted.")
        return self.read_version_content(workspace_id, norm_doc_id, manifest.active_version)

    def list_audit_events(
        self,
        workspace_id: str,
        doc_id: str,
        *,
        limit: int = DEFAULT_AUDIT_EVENTS_LIMIT,
        max_workers: int = DEFAULT_S3_READ_CONCURRENCY,
    ) -> list[AuditEvent]:
        """List recent append-only audit trail events for a document, sorted chronologically.

        Args:
            workspace_id: Tenant workspace ID.
            doc_id: Relative document POSIX path.
            limit: Maximum number of most recent audit events to fetch (1..MAX_AUDIT_EVENTS_LIMIT).
            max_workers: Maximum concurrent S3 get_object workers.

        Returns:
            Chronologically sorted list of up to ``limit`` most recent AuditEvent records.

        Raises:
            ValueError: If limit is less than 1 or exceeds MAX_AUDIT_EVENTS_LIMIT.
        """
        if limit < 1 or limit > MAX_AUDIT_EVENTS_LIMIT:
            raise ValueError(f"limit must be between 1 and {MAX_AUDIT_EVENTS_LIMIT}, got {limit!r}.")
        norm_doc_id = normalize_doc_id(doc_id)
        doc_key = self.get_doc_key(norm_doc_id)
        if not self.is_bucket_exists(workspace_id):
            return []
        bucket = self.get_workspace_bucket(workspace_id)
        prefix = f"audit/{doc_key}/"
        audit_keys: list[str] = []
        continuation_token: str | None = None

        while True:
            kwargs: dict[str, Any] = {"Bucket": bucket, "Prefix": prefix}
            if continuation_token:
                kwargs["ContinuationToken"] = continuation_token
            resp = self._call_s3("list_objects_v2", **kwargs)
            for obj in resp.get("Contents", []):
                key = obj.get("Key", "")
                if key.endswith(".json"):
                    audit_keys.append(key)

            if resp.get("IsTruncated"):
                continuation_token = resp.get("NextContinuationToken")
                if not continuation_token:
                    break
            else:
                break

        audit_keys.sort()
        selected_keys = audit_keys[-limit:]
        if not selected_keys:
            return []

        def _fetch_audit_event(key: str) -> AuditEvent:
            obj_resp = self._call_s3("get_object", Bucket=bucket, Key=key)
            raw = obj_resp["Body"].read().decode("utf-8")
            return AuditEvent.model_validate_json(raw)

        worker_count = max(1, min(max_workers, len(selected_keys)))
        if worker_count == 1:
            events = [_fetch_audit_event(key) for key in selected_keys]
        else:
            with ThreadPoolExecutor(max_workers=worker_count) as pool:
                futures = [pool.submit(with_current_context(_fetch_audit_event, key)) for key in selected_keys]
                events = [future.result() for future in futures]

        events.sort(key=lambda e: (e.at, e.event_id))
        return events

    def rebuild_index(
        self,
        workspace_id: str,
        *,
        max_workers: int | None = None,
        manifests_out: dict[str, DocumentManifest] | None = None,
    ) -> DirectoryIndex:
        """Rebuild workspace index.json by scanning documents/*/manifest.json via Delimiter='/'.

        Per-document manifest reads execute concurrently in a bounded worker pool scaled from
        host/container CPU limits (or an explicit ``max_workers`` override) while preserving
        sorted ``doc_id`` order in the persisted ``DirectoryIndex``.

        Args:
            workspace_id: Tenant workspace ID.
            max_workers: Optional worker-pool concurrency override for manifest reads.
            manifests_out: Optional dict populated with ``doc_key -> DocumentManifest`` for
                non-deleted documents so callers (such as reconciliation) avoid re-reading
                manifests from S3.

        Returns:
            Rebuilt DirectoryIndex persisted to S3.
        """
        bucket = self.ensure_bucket_exists(workspace_id)
        doc_keys: list[str] = []
        continuation_token: str | None = None

        while True:
            kwargs: dict[str, Any] = {
                "Bucket": bucket,
                "Prefix": "documents/",
                "Delimiter": "/",
            }
            if continuation_token:
                kwargs["ContinuationToken"] = continuation_token

            resp = self._call_s3("list_objects_v2", **kwargs)
            for prefix_obj in resp.get("CommonPrefixes", []):
                prefix = prefix_obj.get("Prefix", "")
                parts = prefix.strip("/").split("/")
                if len(parts) == 2 and parts[0] == "documents":
                    doc_keys.append(parts[1])

            if resp.get("IsTruncated"):
                continuation_token = resp.get("NextContinuationToken")
                if not continuation_token:
                    break
            else:
                break

        loaded_manifests: list[DocumentManifest | None] = []
        if doc_keys:
            worker_count = min(
                len(doc_keys),
                resolve_reconcile_workers(
                    max_workers=max_workers,
                    pool_cap=self.max_pool_connections,
                ),
            )
            if worker_count <= 1:
                loaded_manifests = [self._get_manifest_from_bucket(bucket, dk) for dk in doc_keys]
            else:
                with ThreadPoolExecutor(
                    max_workers=worker_count,
                    thread_name_prefix="kb-index-rebuild",
                ) as pool:
                    futures = [
                        pool.submit(with_current_context(self._get_manifest_from_bucket, bucket, dk)) for dk in doc_keys
                    ]
                    loaded_manifests = [future.result() for future in futures]

        entries: list[IndexDocumentEntry] = []
        for manifest in loaded_manifests:
            if manifest is not None and manifest.state != DocumentState.DELETED:
                if manifests_out is not None:
                    manifests_out[manifest.doc_key] = manifest
                entries.append(self._index_entry_from_manifest(manifest))

        entries.sort(key=lambda e: e.doc_id)
        now_iso = datetime.now(UTC).isoformat()
        directory_index = DirectoryIndex(
            workspace_id=workspace_id,
            updated_at=now_iso,
            documents=entries,
        )

        with get_workspace_index_lock(workspace_id):
            self._call_s3(
                "put_object",
                Bucket=bucket,
                Key=self.get_index_key(),
                Body=directory_index.model_dump_json(indent=2).encode("utf-8"),
                ContentType="application/json",
            )
            self._invalidate_index_caches(workspace_id)

        return directory_index

    def update_document_metadata(
        self,
        workspace_id: str,
        doc_id: str,
        *,
        source_url: str | None = _UNSET,
        show_quote: bool | None = _UNSET,
        actor: str,
        update_index: bool = True,
        index_entry_collector: Callable[[IndexDocumentEntry], None] | None = None,
    ) -> DocumentManifest:
        """Update mutable business metadata (source_url, show_quote) without re-indexing.

        Fields left as `_UNSET` preserve their existing values on the manifest so partial
        PATCH calls never wipe unrelated metadata.
        """
        norm_doc_id = normalize_doc_id(doc_id)
        doc_key = self.get_doc_key(norm_doc_id)
        bucket = self.ensure_bucket_exists(workspace_id)

        manifest = self.get_manifest(workspace_id, doc_key)
        if manifest is None:
            raise ValueError(f"Document '{norm_doc_id}' does not exist.")
        if manifest.state == DocumentState.DELETED:
            raise ValueError(f"Cannot update metadata for DELETED document '{norm_doc_id}'.")

        prev_url = manifest.source_url
        prev_show_quote = manifest.show_quote

        next_url = prev_url if source_url is _UNSET else normalize_source_url(source_url)
        next_show_quote = prev_show_quote if show_quote is _UNSET or show_quote is None else bool(show_quote)

        if prev_url == next_url and prev_show_quote == next_show_quote:
            return manifest

        now_iso = datetime.now(UTC).isoformat()
        manifest.source_url = next_url
        manifest.show_quote = next_show_quote
        manifest.updated_at = now_iso

        self._commit_manifest_change(
            bucket,
            workspace_id,
            manifest,
            actor,
            AuditEventType.UPDATE_METADATA,
            manifest.state,
            version=max(manifest.active_version, 1),
            detail={
                "source_url": next_url,
                "previous_source_url": prev_url,
                "show_quote": next_show_quote,
                "previous_show_quote": prev_show_quote,
            },
            update_index=update_index,
            index_entry_collector=index_entry_collector,
        )
        logger.info(
            "Updated metadata for document '%s' (ws=%s, actor=%s, source_url=%s, show_quote=%s)",
            norm_doc_id,
            workspace_id,
            actor,
            next_url,
            next_show_quote,
        )
        return manifest

    def get_source_url_map(self, workspace_id: str) -> dict[str, str]:
        """Return a mapping of doc_id -> source_url for documents that have a URL configured."""
        directory_index = self.get_index(workspace_id)
        return {entry.doc_id: entry.source_url for entry in directory_index.documents if entry.source_url}

    def get_citation_settings_map(self, workspace_id: str) -> tuple[dict[str, str], dict[str, bool]]:
        """Return (source_url_map, show_quote_map) from a single S3 index.json read."""
        directory_index = self.get_index(workspace_id)
        source_urls: dict[str, str] = {}
        show_quotes: dict[str, bool] = {}
        for entry in directory_index.documents:
            if entry.source_url:
                source_urls[entry.doc_id] = entry.source_url
            show_quotes[entry.doc_id] = bool(entry.show_quote)
        return source_urls, show_quotes


_SHARED_DOCUMENT_STORE_LOCK = threading.Lock()
_SHARED_DOCUMENT_STORE: DocumentStore | None = None


def get_shared_document_store() -> DocumentStore:
    """Return one shared fail-fast DocumentStore(timeout=1.5, max_attempts=1) with L1/L2 index caching."""
    global _SHARED_DOCUMENT_STORE

    cached = _SHARED_DOCUMENT_STORE
    if cached is not None and type(cached) is DocumentStore:
        return cached

    with _SHARED_DOCUMENT_STORE_LOCK:
        cached = _SHARED_DOCUMENT_STORE
        if cached is not None and type(cached) is DocumentStore:
            return cached
        store = DocumentStore(timeout=1.5, max_attempts=1, use_shared_index_cache=True)
        if type(store) is DocumentStore:
            _SHARED_DOCUMENT_STORE = store
        return store


def is_shared_document_store(store: object) -> bool:
    """Return True when ``store`` is the process-wide shared fail-fast DocumentStore singleton."""
    return store is not None and store is _SHARED_DOCUMENT_STORE


def reset_shared_document_store() -> None:
    """Reset the shared fail-fast DocumentStore singleton (intended for tests)."""
    global _SHARED_DOCUMENT_STORE
    with _SHARED_DOCUMENT_STORE_LOCK:
        _SHARED_DOCUMENT_STORE = None
