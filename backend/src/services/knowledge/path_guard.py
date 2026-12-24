"""Filesystem confinement helpers enforcing per-workspace isolation for KB ingestion."""

from __future__ import annotations

import logging
import os
import tempfile
from collections.abc import Collection
from pathlib import Path, PurePosixPath, PureWindowsPath

from core.config import WORKSPACE_ID_RE, kb_ingest_root_dir

logger = logging.getLogger(__name__)

UPLOAD_STAGING_DIR_NAME = "bizcare_uploads"


class InvalidIngestionPathError(ValueError):
    """Raised when a knowledge base ingestion path violates workspace confinement rules."""


def _validate_workspace_id(workspace_id: str) -> str:
    """Validate workspace_id strictly against WORKSPACE_ID_RE."""
    if not isinstance(workspace_id, str) or not WORKSPACE_ID_RE.match(workspace_id):
        raise InvalidIngestionPathError("Invalid workspace identifier.")
    return workspace_id


def _has_traversal_parts(raw: str) -> bool:
    """Return True if raw path contains any '..' segment under POSIX or Windows parsing."""
    posix_parts = PurePosixPath(raw.replace("\\", "/")).parts
    win_parts = PureWindowsPath(raw).parts
    return ".." in posix_parts or ".." in win_parts


def _is_absolute_or_drive_qualified(raw: str) -> bool:
    """Return True if raw path is absolute or drive/UNC-qualified on POSIX or Windows."""
    if raw.startswith(("/", "\\")):
        return True
    posix_p = PurePosixPath(raw.replace("\\", "/"))
    win_p = PureWindowsPath(raw)
    return posix_p.is_absolute() or win_p.is_absolute() or bool(win_p.anchor) or bool(win_p.drive)


def validate_relative_subpath(raw_path: str) -> Path:
    """Validate and normalize a client-supplied relative directory subpath.

    Rejects empty/blank strings, NUL bytes, absolute paths, drive-qualified paths,
    and any '..' traversal segments without revealing host paths.
    """
    if not isinstance(raw_path, str):
        raise InvalidIngestionPathError("Directory path must be a relative path string.")
    cleaned = raw_path.strip()
    if not cleaned or "\x00" in cleaned:
        raise InvalidIngestionPathError("Directory path must be a non-empty relative path.")
    if _is_absolute_or_drive_qualified(cleaned):
        raise InvalidIngestionPathError("Directory path must be a relative path within the workspace ingestion root.")
    if _has_traversal_parts(cleaned):
        raise InvalidIngestionPathError("Directory path must not contain path traversal segments.")

    normalized = cleaned.replace("\\", "/")
    posix_path = PurePosixPath(normalized)
    # Collapse redundant '.' segments; PurePosixPath('.').parts is ()
    parts = [part for part in posix_path.parts if part not in ("", ".")]
    return Path(*parts) if parts else Path(".")


def get_workspace_ingest_root(workspace_id: str) -> Path:
    """Resolve and return the canonical workspace ingestion root (<kb_ingest_root>/<workspace_id>)."""
    ws_id = _validate_workspace_id(workspace_id)
    try:
        base_root = kb_ingest_root_dir().resolve(strict=True)
    except OSError as exc:
        raise InvalidIngestionPathError("Workspace ingestion root is not available.") from exc

    if not base_root.is_dir():
        raise InvalidIngestionPathError("Workspace ingestion root is not available.")

    candidate_root = base_root / ws_id
    try:
        allowed_root = candidate_root.resolve(strict=True)
    except OSError as exc:
        raise InvalidIngestionPathError("Workspace ingestion root is not available.") from exc

    if not allowed_root.is_dir() or not allowed_root.is_relative_to(base_root):
        raise InvalidIngestionPathError("Workspace ingestion root is not available.")

    return allowed_root


def get_workspace_upload_staging_root(workspace_id: str) -> Path | None:
    """Resolve and return the trusted per-workspace upload staging root if it exists."""
    ws_id = _validate_workspace_id(workspace_id)
    try:
        staging_base = (Path(tempfile.gettempdir()) / UPLOAD_STAGING_DIR_NAME).resolve(strict=True)
    except OSError:
        return None
    if not staging_base.is_dir():
        return None

    candidate_root = staging_base / ws_id
    try:
        allowed_staging = candidate_root.resolve(strict=True)
    except OSError:
        return None

    if not allowed_staging.is_dir() or not allowed_staging.is_relative_to(staging_base):
        return None
    return allowed_staging


def resolve_workspace_directory(
    workspace_id: str,
    dir_path: Path | str,
    *,
    require_relative: bool = False,
    allow_missing_within_root: bool = False,
) -> tuple[Path, Path]:
    """Resolve and verify a directory path is strictly confined to <kb_ingest_root>/<workspace_id>.

    Args:
        workspace_id: Tenant workspace identifier.
        dir_path: Relative subpath (or absolute Path inside the workspace root when require_relative=False).
        require_relative: When True (HTTP API), reject all absolute or drive-qualified paths.
        allow_missing_within_root: When True, allow a non-existent subdirectory strictly inside
            an existing workspace root (still rejecting traversal, escaping symlinks, and outside paths).

    Returns:
        Tuple of (allowed_root, resolved_target_dir).

    Raises:
        InvalidIngestionPathError: If workspace_id is invalid, the path is outside the allowed root,
            uses traversal, escapes via symlink, or (when allow_missing_within_root=False) does not exist.
    """
    allowed_root = get_workspace_ingest_root(workspace_id)

    raw_str = str(dir_path).strip()
    if not raw_str or "\x00" in raw_str:
        raise InvalidIngestionPathError("Directory path must be a non-empty path.")

    if require_relative:
        rel_path = validate_relative_subpath(raw_str)
        candidate = allowed_root / rel_path
    else:
        if _has_traversal_parts(raw_str):
            raise InvalidIngestionPathError("Directory path must not contain path traversal segments.")
        path_obj = Path(raw_str)
        if _is_absolute_or_drive_qualified(raw_str):
            if not path_obj.is_absolute():
                # Catches Windows drive-qualified paths on POSIX (e.g. 'C:/foo')
                raise InvalidIngestionPathError("Requested directory is outside the workspace ingestion root.")
            candidate = path_obj
        else:
            rel_path = validate_relative_subpath(raw_str)
            candidate = allowed_root / rel_path

    try:
        resolved_target = candidate.resolve(strict=True)
    except FileNotFoundError as exc:
        if not allow_missing_within_root:
            raise InvalidIngestionPathError(
                "Requested ingestion directory does not exist or is not accessible."
            ) from exc

        # Verify lexical containment and existing ancestor containment without following escaping symlinks.
        resolved_non_strict = candidate.resolve(strict=False)
        if not resolved_non_strict.is_relative_to(allowed_root):
            raise InvalidIngestionPathError("Requested directory escapes the workspace ingestion root.") from exc
        # Walk up to the nearest existing ancestor and verify it stays strictly inside allowed_root.
        ancestor = candidate.parent
        while not ancestor.exists():
            if ancestor == ancestor.parent:
                raise InvalidIngestionPathError("Requested directory escapes the workspace ingestion root.") from exc
            ancestor = ancestor.parent
        try:
            resolved_ancestor = ancestor.resolve(strict=True)
        except OSError as ancestor_exc:
            raise InvalidIngestionPathError(
                "Requested directory escapes the workspace ingestion root."
            ) from ancestor_exc
        if not resolved_ancestor.is_relative_to(allowed_root):
            raise InvalidIngestionPathError("Requested directory escapes the workspace ingestion root.") from exc
        return allowed_root, resolved_non_strict
    except OSError as exc:
        raise InvalidIngestionPathError("Requested ingestion directory does not exist or is not accessible.") from exc

    if not resolved_target.is_relative_to(allowed_root):
        raise InvalidIngestionPathError("Requested directory escapes the workspace ingestion root.")
    if not resolved_target.is_dir():
        raise InvalidIngestionPathError("Requested ingestion path is not a directory.")

    return allowed_root, resolved_target


def resolve_workspace_file(
    workspace_id: str,
    file_path: Path | str,
    *,
    ingestion_root: Path | str | None = None,
    allow_upload_staging: bool = False,
) -> tuple[Path, Path, Path]:
    """Resolve and verify a file and its ingestion_root stay within the workspace's allowed root.

    Args:
        workspace_id: Tenant workspace identifier.
        file_path: Path to target document file.
        ingestion_root: Optional root directory used to derive doc_id.
        allow_upload_staging: When True (trusted staged upload), also permit files under
            <tempdir>/bizcare_uploads/<workspace_id>.

    Returns:
        Tuple of (allowed_root, resolved_ingestion_root, resolved_file).

    Raises:
        InvalidIngestionPathError: If the file or ingestion_root is outside the allowed root,
            contains traversal, escapes via symlink, or does not exist.
    """
    _validate_workspace_id(workspace_id)

    raw_file = str(file_path).strip()
    if not raw_file or "\x00" in raw_file or _has_traversal_parts(raw_file):
        raise InvalidIngestionPathError("File path is invalid or contains path traversal segments.")

    if ingestion_root is not None:
        raw_root = str(ingestion_root).strip()
        if not raw_root or "\x00" in raw_root or _has_traversal_parts(raw_root):
            raise InvalidIngestionPathError("Ingestion root path is invalid or contains path traversal segments.")

    allowed_roots: list[Path] = []
    if allow_upload_staging:
        staging_root = get_workspace_upload_staging_root(workspace_id)
        if staging_root is not None:
            allowed_roots.append(staging_root)

    try:
        allowed_roots.append(get_workspace_ingest_root(workspace_id))
    except InvalidIngestionPathError:
        if not allowed_roots:
            raise

    file_obj = Path(raw_file)
    if not file_obj.is_absolute():
        if _is_absolute_or_drive_qualified(raw_file):
            raise InvalidIngestionPathError("Requested file is outside the workspace ingestion root.")
        # Resolve relative file paths against the workspace ingest root, never CWD.
        ws_root = get_workspace_ingest_root(workspace_id)
        file_obj = ws_root / validate_relative_subpath(raw_file)

    try:
        resolved_file = file_obj.resolve(strict=True)
    except OSError as exc:
        raise InvalidIngestionPathError("Requested ingestion file does not exist or is not accessible.") from exc

    if not resolved_file.is_file():
        raise InvalidIngestionPathError("Requested ingestion path is not a file.")

    matched_root: Path | None = None
    for root in allowed_roots:
        if resolved_file.is_relative_to(root):
            matched_root = root
            break

    if matched_root is None:
        raise InvalidIngestionPathError("Requested file escapes the workspace ingestion root.")

    if ingestion_root is not None:
        root_obj = Path(str(ingestion_root).strip())
        if not root_obj.is_absolute():
            if _is_absolute_or_drive_qualified(str(ingestion_root).strip()):
                raise InvalidIngestionPathError("Ingestion root is outside the workspace ingestion root.")
            root_obj = matched_root / validate_relative_subpath(str(ingestion_root).strip())
        try:
            resolved_ingestion_root = root_obj.resolve(strict=True)
        except OSError as exc:
            raise InvalidIngestionPathError("Ingestion root does not exist or is not accessible.") from exc
        if not resolved_ingestion_root.is_dir() or not resolved_ingestion_root.is_relative_to(matched_root):
            raise InvalidIngestionPathError("Ingestion root escapes the workspace ingestion root.")
    else:
        resolved_ingestion_root = resolved_file.parent

    if not resolved_file.is_relative_to(resolved_ingestion_root):
        raise InvalidIngestionPathError("Requested file is outside the specified ingestion root.")

    return matched_root, resolved_ingestion_root, resolved_file


def iter_confined_files(
    target_dir: Path,
    allowed_root: Path,
    *,
    recursive: bool = True,
    extensions: Collection[str] | None = None,
) -> list[Path]:
    """Collect canonical files within target_dir while rejecting or skipping escaping symlinks.

    Directory symlinks are never traversed (followlinks=False), and every candidate file is
    canonicalized with resolve(strict=True) and verified to remain inside both allowed_root
    and target_dir.
    """
    canonical_root = allowed_root.resolve(strict=True)
    canonical_dir = target_dir.resolve(strict=True)
    if not canonical_dir.is_relative_to(canonical_root):
        raise InvalidIngestionPathError("Requested directory escapes the workspace ingestion root.")

    candidates: list[Path] = []
    if recursive:
        for current_root, dirnames, filenames in os.walk(canonical_dir, followlinks=False):
            current_path = Path(current_root)
            # Prune symlinked directories so os.walk never descends into escaping links.
            safe_dirnames: list[str] = []
            for dirname in sorted(dirnames):
                sub_path = current_path / dirname
                if sub_path.is_symlink():
                    logger.warning(
                        "Skipping symlinked directory '%s' during confined KB traversal",
                        dirname,
                    )
                    continue
                safe_dirnames.append(dirname)
            dirnames[:] = safe_dirnames

            for filename in sorted(filenames):
                candidates.append(current_path / filename)
    else:
        for entry in sorted(canonical_dir.iterdir(), key=lambda p: p.name):
            if entry.is_dir() and not entry.is_symlink():
                continue
            candidates.append(entry)

    discovered: list[Path] = []
    seen: set[Path] = set()
    for entry in candidates:
        try:
            resolved_file = entry.resolve(strict=True)
        except OSError:
            logger.warning("Skipping inaccessible or broken symlink '%s' during confined KB traversal", entry.name)
            continue

        if not resolved_file.is_file():
            continue

        if not resolved_file.is_relative_to(canonical_root) or not resolved_file.is_relative_to(canonical_dir):
            logger.warning(
                "Skipping file '%s' whose resolved target escapes the workspace ingestion root",
                entry.name,
            )
            continue

        if extensions is not None and resolved_file.suffix.lower() not in extensions:
            continue

        if resolved_file not in seen:
            seen.add(resolved_file)
            discovered.append(resolved_file)

    return sorted(discovered)
