"""Widget Security Service: workspace public keys and domain allowlist enforcement (de_tai_03 §1.5, BizCare §6).

STRICT CONSTRAINT: No regular expressions are used in this module.
"""

from __future__ import annotations

import json
from dataclasses import dataclass

from core.config import (
    WIDGET_FILE,
    ConfigError,
    workspace_file,
)
from core.exceptions import ForbiddenError, UnauthorizedError


@dataclass(frozen=True)
class WorkspaceSecurityConfig:
    workspace_id: str
    public_key: str
    allowed_domains: list[str]


def clean_domain(raw_domain: str | None) -> str:
    """Normalize a domain string by stripping scheme, port and paths without regex."""
    if not raw_domain:
        return ""
    d = raw_domain.strip().lower()
    if "://" in d:
        scheme, rest = d.split("://", 1)
        if scheme in ("http", "https"):
            d = rest

    # Remove path if present
    if "/" in d:
        d = d.split("/", 1)[0]

    # Remove port if present
    if ":" in d:
        d = d.split(":", 1)[0]

    return d.strip()


def is_domain_allowed(host_domain: str, allowed_domains: list[str]) -> bool:
    """Check if host domain matches or is a subdomain of any allowed domain without regex."""
    clean_host = clean_domain(host_domain)
    if not clean_host:
        return False

    for allowed in allowed_domains:
        clean_allowed = clean_domain(allowed)
        if clean_host == clean_allowed:
            return True
        if clean_host.endswith("." + clean_allowed):
            return True
    return False


def get_workspace_security_config(workspace_id: str) -> WorkspaceSecurityConfig | None:
    """Retrieve workspace security configuration from `<workspace>/widget.json`."""
    clean_ws = workspace_id.strip()
    if not clean_ws:
        return None
    try:
        path = workspace_file(clean_ws, WIDGET_FILE)
    except ConfigError:
        return None
    if not path.is_file():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    public_key = str(data.get("public_key") or "").strip()
    # No key = widget not activated yet: the owner gets one on the portal (S8)
    if not public_key:
        return None
    return WorkspaceSecurityConfig(
        workspace_id=str(data.get("workspace_id") or clean_ws),
        public_key=public_key,
        allowed_domains=[str(d) for d in data.get("allowed_domains", [])],
    )


def verify_widget_access(
    workspace_id: str,
    public_key: str | None,
    host_domain: str | None,
) -> WorkspaceSecurityConfig:
    """Enforce workspace public key matching and domain allowlist (BizCare §6, de_tai_03 §1.5).

    Raises:
        UnauthorizedError: When public key is missing or invalid.
        ForbiddenError: When domain is not in the workspace allowlist.
    """
    config = get_workspace_security_config(workspace_id)
    if config is None:
        raise ForbiddenError(detail=f"Workspace '{workspace_id}' không tồn tại hoặc chưa được kích hoạt widget.")

    # 1. Verify public key
    if not public_key or public_key.strip() != config.public_key:
        raise UnauthorizedError(
            detail=(
                f"Public key không hợp lệ cho workspace '{workspace_id}'. Vui lòng kiểm tra thuộc tính data-public-key."
            )
        )

    # 2. Verify domain allowlist
    effective_domain = clean_domain(host_domain)
    if not effective_domain:
        raise ForbiddenError(
            detail=(
                f"Thiếu tên miền nhúng (domain) hợp lệ cho workspace '{workspace_id}' "
                "theo quy định an toàn BizCare §6 & de_tai_03 §1.5."
            )
        )
    if not is_domain_allowed(effective_domain, config.allowed_domains):
        raise ForbiddenError(
            detail=(
                f"Tên miền '{effective_domain}' không nằm trong danh sách được phép nhúng (domain allowlist) "
                f"của workspace '{workspace_id}' theo quy định an toàn BizCare §6 & de_tai_03 §1.5."
            )
        )

    return config
