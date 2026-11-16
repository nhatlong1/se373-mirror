"""Widget Security Service: workspace public keys and domain allowlist enforcement (de_tai_03 §1.5, BizCare §6).

STRICT CONSTRAINT: No regular expressions are used in this module.
"""

from __future__ import annotations

from dataclasses import dataclass

from core.exceptions import ForbiddenError, UnauthorizedError


@dataclass(frozen=True)
class WorkspaceSecurityConfig:
    workspace_id: str
    public_key: str
    allowed_domains: list[str]


# Pre-seeded workspace public keys and domain allowlists (de_tai_03 §1.5, BizCare §6)
WORKSPACE_SECURITY_REGISTRY: dict[str, WorkspaceSecurityConfig] = {
    "moc-mien-florist": WorkspaceSecurityConfig(
        workspace_id="moc-mien-florist",
        public_key="pk_live_moc_mien_florist_98f12",
        allowed_domains=[
            "localhost",
            "127.0.0.1",
            "mocmien.vn",
            "tiemhoamocmien.com",
            "demo.bizcare.vn",
        ],
    ),
    "iron-viet-fitness": WorkspaceSecurityConfig(
        workspace_id="iron-viet-fitness",
        public_key="pk_live_iron_viet_fitness_42e61",
        allowed_domains=[
            "localhost",
            "127.0.0.1",
            "ironviet.vn",
            "ironvietfitness.com",
            "demo.bizcare.vn",
        ],
    ),
}


def clean_domain(raw_domain: str | None) -> str:
    """Normalize a domain string by stripping scheme, port and paths without regex."""
    if not raw_domain:
        return ""
    d = raw_domain.strip().lower()
    if d.startswith("http://"):
        d = d[7:]
    elif d.startswith("https://"):
        d = d[8:]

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
    """Retrieve workspace security configuration."""
    clean_ws = workspace_id.strip()
    return WORKSPACE_SECURITY_REGISTRY.get(clean_ws)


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
        raise ForbiddenError(
            detail=f"Workspace '{workspace_id}' không tồn tại hoặc chưa được kích hoạt widget."
        )

    # 1. Verify public key
    if not public_key or public_key.strip() != config.public_key:
        raise UnauthorizedError(
            detail=f"Public key không hợp lệ cho workspace '{workspace_id}'. Vui lòng kiểm tra thuộc tính data-public-key."
        )

    # 2. Verify domain allowlist
    effective_domain = clean_domain(host_domain) or "localhost"
    if not is_domain_allowed(effective_domain, config.allowed_domains):
        raise ForbiddenError(
            detail=(
                f"Tên miền '{effective_domain}' không nằm trong danh sách được phép nhúng (domain allowlist) "
                f"của workspace '{workspace_id}' theo quy định an toàn BizCare §6 & de_tai_03 §1.5."
            )
        )

    return config
