"""S3-compatible document store adapter for original files and audit trails."""

import hashlib
import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote

import boto3
from botocore.exceptions import ClientError

from core.config import get_settings

logger = logging.getLogger(__name__)


class DocumentStore:
    """Manages raw document storage and audit logging in S3."""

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

    @staticmethod
    def get_workspace_bucket(workspace_id: str) -> str:
        """Derive standard workspace bucket name from workspace identifier."""
        # S3 bucket names must be lowercase, alphanumeric/hyphens, and <= 63 characters
        cleaned_id = workspace_id.lower().replace("_", "-")
        prefix = "ws-"
        max_id_len = 63 - len(prefix)
        truncated = cleaned_id[:max_id_len].rstrip("-")
        return f"{prefix}{truncated}"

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

    def store_document(
        self,
        workspace_id: str,
        doc_id: str,
        version: str,
        filename: str,
        content_bytes: bytes,
        actor: str,
        extra_metadata: dict[str, Any] | None = None,
    ) -> str:
        """Upload raw document binary and write an audit log entry in the workspace bucket.

        Args:
            workspace_id: Tenant workspace ID.
            doc_id: Unique document identifier.
            version: Document revision string (e.g. '1.0.0').
            filename: Original file name.
            content_bytes: Binary contents of the document.
            actor: Identity of actor performing the write.
            extra_metadata: Optional dictionary of additional audit details.

        Returns:
            The S3 storage key path.
        """
        bucket = self.ensure_bucket_exists(workspace_id)
        file_sha256 = hashlib.sha256(content_bytes).hexdigest()
        storage_key = f"documents/{doc_id}/v{version}/{filename}"

        # 1. Upload original document (URL-encode metadata to ensure ASCII-safe HTTP headers)
        self._s3.put_object(
            Bucket=bucket,
            Key=storage_key,
            Body=content_bytes,
            Metadata={
                "doc_id": quote(doc_id, safe=""),
                "version": quote(version, safe=""),
                "sha256": file_sha256,
                "workspace_id": quote(workspace_id, safe=""),
            },
        )

        # 2. Record audit log entry mandated by AGENTS.md
        now_iso = datetime.now(timezone.utc).isoformat()
        audit_payload = {
            "actor": actor,
            "workspace_id": workspace_id,
            "timestamp": now_iso,
            "doc_id": doc_id,
            "version": version,
            "filename": filename,
            "sha256": file_sha256,
            "storage_key": storage_key,
            "metadata": extra_metadata or {},
        }
        audit_key = f"audit/{doc_id}/{now_iso.replace(':', '-')}.json"
        self._s3.put_object(
            Bucket=bucket,
            Key=audit_key,
            Body=json.dumps(audit_payload, ensure_ascii=False, indent=2).encode(
                "utf-8"
            ),
            ContentType="application/json",
        )

        logger.info(
            "Uploaded original document '%s' to S3 %s/%s (audit: %s)",
            filename,
            bucket,
            storage_key,
            audit_key,
        )
        return storage_key
