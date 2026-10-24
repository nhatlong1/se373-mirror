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
import re
import threading
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import boto3
from botocore.exceptions import ClientError

from core.config import get_settings
from services.knowledge.schemas import (
    AuditEvent,
    AuditEventType,
    DirectoryIndex,
    DocType,
    DocumentManifest,
    DocumentMetadata,
    DocumentState,
    IndexDocumentEntry,
)

logger = logging.getLogger(__name__)

WORKSPACE_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]{1,58}[a-z0-9]$")


def validate_workspace_id(workspace_id: str) -> str:
    """Validate tenant workspace ID against strict security and injective mapping rules.

    Args:
        workspace_id: Tenant workspace identifier.

    Returns:
        The validated workspace_id.

    Raises:
        ValueError: If workspace_id does not conform to ^[a-z0-9][a-z0-9-]{1,58}[a-z0-9]$.
    """
    if not isinstance(workspace_id, str) or not WORKSPACE_ID_PATTERN.match(workspace_id):
        raise ValueError(
            f"Invalid workspace_id '{workspace_id}'. Must be 3-60 characters, "
            "lowercase alphanumeric and hyphens only, starting and ending with alphanumeric."
        )
    return workspace_id


class DocumentStore:
    """Manages raw document versioning, manifests, and audit logging in S3."""

    def __init__(
        self,
        endpoint_url: str | None = None,
        access_key: str | None = None,
        secret_key: str | None = None,
        region_name: str | None = None,
    ) -> None:
        settings = get_settings()
        self.endpoint_url = endpoint_url or settings.fs_s3_endpoint
        self.access_key = access_key or settings.seaweedfs_access_key
        self.secret_key = secret_key or settings.seaweedfs_secret_key
        self.region_name = region_name or settings.fs_s3_region

        if (
            not self.endpoint_url
            or not self.access_key
            or not self.secret_key
            or not self.region_name
        ):
            raise ValueError(
                "S3 endpoint URL, credentials, and region must be provided."
            )

        self._s3 = boto3.client(
            "s3",
            endpoint_url=self.endpoint_url,
            aws_access_key_id=self.access_key,
            aws_secret_access_key=self.secret_key,
            region_name=self.region_name,
        )
        self._known_buckets: set[str] = set()
        self._doc_locks: dict[str, threading.Lock] = {}
        self._doc_locks_guard = threading.Lock()
        self._ws_locks: dict[str, threading.Lock] = {}
        self._ws_locks_guard = threading.Lock()

    def get_doc_lock(self, workspace_id: str, doc_key: str) -> threading.Lock:
        """Get or create in-memory lock for a specific document."""
        key = f"{workspace_id}:{doc_key}"
        with self._doc_locks_guard:
            if key not in self._doc_locks:
                self._doc_locks[key] = threading.Lock()
            return self._doc_locks[key]

    def get_ws_lock(self, workspace_id: str) -> threading.Lock:
        """Get or create in-memory lock for a specific workspace directory index."""
        with self._ws_locks_guard:
            if workspace_id not in self._ws_locks:
                self._ws_locks[workspace_id] = threading.Lock()
            return self._ws_locks[workspace_id]

    @staticmethod
    def get_workspace_bucket(workspace_id: str) -> str:
        """Derive standard workspace bucket name from workspace identifier."""
        valid_id = validate_workspace_id(workspace_id)
        return f"ws-{valid_id}"

    @staticmethod
    def get_doc_key(doc_id: str) -> str:
        """Derive standard SHA-256 hex digest for normalized doc_id."""
        return hashlib.sha256(doc_id.encode("utf-8")).hexdigest()

    @staticmethod
    def get_content_key(doc_key: str, version: int) -> str:
        """Derive S3 storage key for document version raw binary content."""
        return f"documents/{doc_key}/versions/{version:06d}/content"

    @staticmethod
    def get_meta_key(doc_key: str, version: int) -> str:
        """Derive S3 storage key for document version meta.json."""
        return f"documents/{doc_key}/versions/{version:06d}/meta.json"

    @staticmethod
    def get_manifest_key(doc_key: str) -> str:
        """Derive S3 storage key for document manifest.json."""
        return f"documents/{doc_key}/manifest.json"

    @staticmethod
    def get_index_key() -> str:
        """Derive S3 storage key for directory index.json."""
        return "index.json"

    def ensure_bucket_exists(self, workspace_id: str) -> str:
        """Ensure the tenant-isolated bucket exists in S3-compatible storage."""
        bucket = self.get_workspace_bucket(workspace_id)
        if bucket in self._known_buckets:
            return bucket

        try:
            self._s3.head_bucket(Bucket=bucket)
            self._known_buckets.add(bucket)
        except ClientError as exc:
            error_code = str(exc.response.get("Error", {}).get("Code", ""))
            status_code = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
            if error_code in ("404", "NoSuchBucket", "NotFound") or status_code == 404:
                kwargs: dict[str, Any] = {"Bucket": bucket}
                if self.region_name != "us-east-1":
                    kwargs["CreateBucketConfiguration"] = {
                        "LocationConstraint": self.region_name
                    }
                self._s3.create_bucket(**kwargs)
                self._known_buckets.add(bucket)
                logger.info("Created S3 bucket: %s", bucket)
            else:
                raise
        return bucket

    def get_manifest(self, workspace_id: str, doc_key: str) -> DocumentManifest | None:
        """Fetch and parse document manifest.json if it exists."""
        bucket = self.ensure_bucket_exists(workspace_id)
        key = self.get_manifest_key(doc_key)
        try:
            resp = self._s3.get_object(Bucket=bucket, Key=key)
            raw = resp["Body"].read().decode("utf-8")
            return DocumentManifest.model_validate_json(raw)
        except ClientError as exc:
            code = str(exc.response.get("Error", {}).get("Code", ""))
            if code in ("404", "NoSuchKey", "NotFound"):
                return None
            raise

    def get_index(self, workspace_id: str) -> DirectoryIndex:
        """Fetch and parse workspace index.json, returning an empty index if missing."""
        bucket = self.ensure_bucket_exists(workspace_id)
        key = self.get_index_key()
        try:
            resp = self._s3.get_object(Bucket=bucket, Key=key)
            raw = resp["Body"].read().decode("utf-8")
            return DirectoryIndex.model_validate_json(raw)
        except ClientError as exc:
            code = str(exc.response.get("Error", {}).get("Code", ""))
            if code in ("404", "NoSuchKey", "NotFound"):
                now_iso = datetime.now(UTC).isoformat()
                return DirectoryIndex(
                    workspace_id=workspace_id, updated_at=now_iso, documents=[]
                )
            raise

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
    ) -> str:
        """Store document following the S3 layout and state machine write order:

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
        """
        if not isinstance(version, int) or version < 1:
            raise ValueError(f"version must be a positive integer >= 1, got {version!r}")

        bucket = self.ensure_bucket_exists(workspace_id)
        doc_key = self.get_doc_key(doc_id)

        with self.get_doc_lock(workspace_id, doc_key):
            file_sha256 = hashlib.sha256(content_bytes).hexdigest()
            size_bytes = len(content_bytes)
            content_key = self.get_content_key(doc_key, version)
            meta_key = self.get_meta_key(doc_key, version)
            manifest_key = self.get_manifest_key(doc_key)
            now_iso = datetime.now(UTC).isoformat()

            # 1. Write immutable content bytes
            self._s3.put_object(
                Bucket=bucket,
                Key=content_key,
                Body=content_bytes,
                ContentType="application/octet-stream",
            )

            # 2. Write write-once meta.json
            chunk_count = (
                extra_metadata.get("chunks_count") if extra_metadata else None
            )
            meta = DocumentMetadata(
                schema_version=1,
                doc_id=doc_id,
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
                chunk_count=chunk_count,
                content_deleted_at=None,
            )
            self._s3.put_object(
                Bucket=bucket,
                Key=meta_key,
                Body=meta.model_dump_json(indent=2).encode("utf-8"),
                ContentType="application/json",
                IfNoneMatch="*",
            )

            # 3. Write mutable manifest.json
            existing_manifest = self.get_manifest(workspace_id, doc_key)
            from_state = (
                existing_manifest.state if existing_manifest else DocumentState.NONE
            )
            to_state = DocumentState.STORED

            manifest = DocumentManifest(
                schema_version=1,
                workspace_id=workspace_id,
                doc_id=doc_id,
                doc_key=doc_key,
                doc_type=doc_type,
                state=to_state,
                latest_version=version,
                latest_sha256=file_sha256,
                active_version=version,
                active_sha256=file_sha256,
                indexed_version=(
                    existing_manifest.indexed_version if existing_manifest else None
                ),
                created_at=(
                    existing_manifest.created_at if existing_manifest else now_iso
                ),
                updated_at=now_iso,
            )
            self._s3.put_object(
                Bucket=bucket,
                Key=manifest_key,
                Body=manifest.model_dump_json(indent=2).encode("utf-8"),
                ContentType="application/json",
            )

            # 4. Write index.json under workspace lock
            with self.get_ws_lock(workspace_id):
                directory_index = self.get_index(workspace_id)
                entry = IndexDocumentEntry(
                    doc_id=doc_id,
                    doc_key=doc_key,
                    state=to_state,
                    active_version=version,
                    latest_version=version,
                    updated_at=now_iso,
                )
                updated_docs = [
                    d for d in directory_index.documents if d.doc_key != doc_key
                ]
                updated_docs.append(entry)
                directory_index.documents = updated_docs
                directory_index.updated_at = now_iso

                self._s3.put_object(
                    Bucket=bucket,
                    Key=self.get_index_key(),
                    Body=directory_index.model_dump_json(indent=2).encode("utf-8"),
                    ContentType="application/json",
                )

            # 5. Write append-only audit event
            audit_event = AuditEvent(
                event_id=str(uuid4()),
                at=now_iso,
                actor=actor,
                doc_id=doc_id,
                event=AuditEventType.INGEST,
                from_state=from_state,
                to_state=to_state,
                version=version,
                sha256=file_sha256,
                detail=extra_metadata or {},
            )
            audit_key = audit_event.format_key(doc_key)
            self._s3.put_object(
                Bucket=bucket,
                Key=audit_key,
                Body=audit_event.model_dump_json(indent=2).encode("utf-8"),
                ContentType="application/json",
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
