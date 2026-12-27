"""Unit tests for knowledge query HTTP endpoint under /api/v1/kb/query."""

from collections.abc import Iterator
from typing import NamedTuple
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.deps import (
    HEADER_WORKSPACE_ID,
    get_auth_service_dep,
    get_knowledge_service,
    require_portal_owner,
)
from api.v1.endpoints.kb import router as kb_router
from core.exceptions import register_exception_handlers
from schemas.auth import User, UserRole, WorkspaceCreateRequest
from services.auth import AuthService
from services.knowledge.schemas import (
    ChunkMetadata,
    DocType,
    KnowledgeQueryResult,
    QueryStatus,
    RetrievedChunk,
)


def create_test_app(mock_service: MagicMock) -> FastAPI:
    """Create a FastAPI application with kb_router and mock KnowledgeService."""
    app = FastAPI()
    register_exception_handlers(app)
    app.include_router(kb_router, prefix="/api/v1/kb")
    app.include_router(kb_router, prefix="/api/kb")
    mock_owner = User(
        user_id="usr_test_owner",
        username="test_owner",
        email="owner@test.local",
        role=UserRole.OWNER,
        full_name="Test Owner",
        created_at="2026-11-01T00:00:00Z",
    )
    app.dependency_overrides[get_knowledge_service] = lambda: mock_service
    app.dependency_overrides[require_portal_owner] = lambda: mock_owner
    return app


@pytest.fixture
def mock_knowledge_service() -> MagicMock:
    """Provide a mock KnowledgeService with async query method."""
    service = MagicMock()
    service.query = AsyncMock()
    return service


def test_query_knowledge_base_retrieved_200(mock_knowledge_service: MagicMock) -> None:
    """Verify POST /api/v1/kb/query returns 200 with RETRIEVED status."""
    chunk = RetrievedChunk(
        similarity=0.85,
        fused_rank=0,
        chunk_metadata=ChunkMetadata(
            doc_id="policies/refund.md",
            title="Chính sách đổi trả",
            doc_type=DocType.MARKDOWN,
            location="Bảo hành > Đổi trả",
            heading_path=["Bảo hành", "Đổi trả"],
            version=1,
            content_sha256="sha-12345",
            chunk_index=0,
            chunk_count=1,
            embedding_model="test-embedder",
            indexed_at="2026-11-08T00:00:00Z",
            page_content="Khách hàng được đổi trả hàng trong vòng 30 ngày.",
        ),
    )
    expected_result = KnowledgeQueryResult(
        workspace_id="ws-test",
        status=QueryStatus.RETRIEVED,
        relevance_threshold=0.65,
        chunks=[chunk],
    )
    mock_knowledge_service.query.return_value = expected_result

    app = create_test_app(mock_knowledge_service)
    client = TestClient(app)

    response = client.post(
        "/api/v1/kb/query",
        headers={HEADER_WORKSPACE_ID: "ws-test"},
        json={"query_text": "chính sách đổi trả"},
    )

    assert response.status_code == 200
    data = response.json()
    assert data["workspace_id"] == "ws-test"
    assert data["status"] == "RETRIEVED"
    assert data["relevance_threshold"] == pytest.approx(0.65)
    assert len(data["chunks"]) == 1
    assert data["chunks"][0]["similarity"] == pytest.approx(0.85)
    assert data["chunks"][0]["chunk_metadata"]["title"] == "Chính sách đổi trả"

    mock_knowledge_service.query.assert_awaited_once_with(
        workspace_id="ws-test",
        query_text="chính sách đổi trả",
        top_k=5,
        relevance_threshold=None,
        prefetch_limit=50,
        method="hybrid",
        task="search",
        coalesce=True,
        max_chunks_per_doc=2,
    )


def test_query_knowledge_base_insufficient_knowledge_200(
    mock_knowledge_service: MagicMock,
) -> None:
    """Verify POST /api/v1/kb/query returns 200 with INSUFFICIENT_KNOWLEDGE status."""
    expected_result = KnowledgeQueryResult(
        workspace_id="ws-test",
        status=QueryStatus.INSUFFICIENT_KNOWLEDGE,
        relevance_threshold=0.65,
        chunks=[],
    )
    mock_knowledge_service.query.return_value = expected_result

    app = create_test_app(mock_knowledge_service)
    client = TestClient(app)

    response = client.post(
        "/api/v1/kb/query",
        headers={HEADER_WORKSPACE_ID: "ws-test"},
        json={"query_text": "thời tiết hôm nay"},
    )

    assert response.status_code == 200
    data = response.json()
    assert data["workspace_id"] == "ws-test"
    assert data["status"] == "INSUFFICIENT_KNOWLEDGE"
    assert data["chunks"] == []


def test_query_knowledge_base_missing_header_returns_rfc9457_400(
    mock_knowledge_service: MagicMock,
) -> None:
    """Verify missing X-Workspace-ID header returns RFC 9457 400 Bad Request."""
    app = create_test_app(mock_knowledge_service)
    client = TestClient(app)

    response = client.post(
        "/api/v1/kb/query",
        json={"query_text": "chính sách đổi trả"},
    )

    assert response.status_code == 400
    data = response.json()
    assert "error" in data
    assert data["error"]["status"] == 400
    assert data["error"]["title"] == "Bad Request"
    assert "X-Workspace-ID" in data["error"]["detail"]
    mock_knowledge_service.query.assert_not_called()


@pytest.mark.parametrize(
    "invalid_ws",
    [
        "   ",
        "ws/slash",
        "../../traversal",
        "ws space!",
    ],
)
def test_query_knowledge_base_invalid_workspace_header_returns_rfc9457_400(
    invalid_ws: str, mock_knowledge_service: MagicMock
) -> None:
    """Verify invalid X-Workspace-ID header returns RFC 9457 400 Bad Request."""
    app = create_test_app(mock_knowledge_service)
    client = TestClient(app)

    response = client.post(
        "/api/v1/kb/query",
        headers={HEADER_WORKSPACE_ID: invalid_ws},
        json={"query_text": "chính sách đổi trả"},
    )

    assert response.status_code == 400
    data = response.json()
    assert "error" in data
    assert data["error"]["status"] == 400
    mock_knowledge_service.query.assert_not_called()


@pytest.mark.parametrize(
    ("payload", "expected_err_keyword"),
    [
        ({"query_text": ""}, "query_text"),
        ({"query_text": "   "}, "query_text"),
        ({"query_text": "test", "top_k": 0}, "top_k"),
        ({"query_text": "test", "top_k": -1}, "top_k"),
        ({"query_text": "test", "relevance_threshold": 1.5}, "relevance_threshold"),
        ({"query_text": "test", "relevance_threshold": -0.1}, "relevance_threshold"),
        ({"query_text": "test", "top_k": 10, "prefetch_limit": 5}, "prefetch_limit"),
        ({"query_text": "test", "max_chunks_per_doc": 0}, "max_chunks_per_doc"),
        ({"query_text": "test", "method": "lexical"}, "method"),
        ({}, "query_text"),
    ],
)
def test_query_knowledge_base_validation_failures_return_rfc9457_422(
    payload: dict, expected_err_keyword: str, mock_knowledge_service: MagicMock
) -> None:
    """Verify body validation errors return RFC 9457 422 Unprocessable Entity."""
    app = create_test_app(mock_knowledge_service)
    client = TestClient(app)

    response = client.post(
        "/api/v1/kb/query",
        headers={HEADER_WORKSPACE_ID: "ws-valid"},
        json=payload,
    )

    assert response.status_code == 422
    data = response.json()
    assert "error" in data
    assert data["error"]["status"] == 422
    assert data["error"]["title"] == "Unprocessable Entity"
    mock_knowledge_service.query.assert_not_called()


def test_query_knowledge_base_custom_parameters_passed_to_service(
    mock_knowledge_service: MagicMock,
) -> None:
    """Verify custom parameters in request payload are forwarded correctly to KnowledgeService.query."""
    expected_result = KnowledgeQueryResult(
        workspace_id="ws-custom",
        status=QueryStatus.RETRIEVED,
        relevance_threshold=0.8,
        chunks=[],
    )
    mock_knowledge_service.query.return_value = expected_result

    app = create_test_app(mock_knowledge_service)
    client = TestClient(app)

    response = client.post(
        "/api/v1/kb/query",
        headers={HEADER_WORKSPACE_ID: "ws-custom"},
        json={
            "query_text": "thông tin bảo hành",
            "top_k": 10,
            "relevance_threshold": 0.8,
            "prefetch_limit": 100,
            "method": "dense",
            "task": "qa",
            "coalesce": False,
            "max_chunks_per_doc": 4,
        },
    )

    assert response.status_code == 200
    mock_knowledge_service.query.assert_awaited_once_with(
        workspace_id="ws-custom",
        query_text="thông tin bảo hành",
        top_k=10,
        relevance_threshold=0.8,
        prefetch_limit=100,
        method="dense",
        task="qa",
        coalesce=False,
        max_chunks_per_doc=4,
    )


def test_query_knowledge_base_alias_path_accessible(
    mock_knowledge_service: MagicMock,
) -> None:
    """Verify alias route under /api/kb/query functions identically."""
    expected_result = KnowledgeQueryResult(
        workspace_id="ws-alias",
        status=QueryStatus.INSUFFICIENT_KNOWLEDGE,
        relevance_threshold=0.65,
        chunks=[],
    )
    mock_knowledge_service.query.return_value = expected_result

    app = create_test_app(mock_knowledge_service)
    client = TestClient(app)

    response = client.post(
        "/api/kb/query",
        headers={HEADER_WORKSPACE_ID: "ws-alias"},
        json={"query_text": "hỏi đáp"},
    )

    assert response.status_code == 200
    assert response.json()["status"] == "INSUFFICIENT_KNOWLEDGE"


def test_query_knowledge_base_forwards_sparse_method_and_coalesced_indices(
    mock_knowledge_service: MagicMock,
) -> None:
    """Verify POST /api/v1/kb/query forwards method='sparse' and serializes coalesced_chunk_indices."""
    chunk = RetrievedChunk(
        similarity=0.0,
        fused_rank=0,
        coalesced_chunk_indices=[1, 2],
        chunk_metadata=ChunkMetadata(
            doc_id="policies/sku.md",
            title="SKU Catalog",
            doc_type=DocType.MARKDOWN,
            location="Catalog > BH-06",
            heading_path=["Catalog", "BH-06"],
            version=1,
            content_sha256="sha-sku",
            chunk_index=2,
            chunk_count=3,
            embedding_model="test-embedder",
            indexed_at="2026-11-16T00:00:00Z",
            page_content="BH-06 tulip",
        ),
    )
    mock_knowledge_service.query.return_value = KnowledgeQueryResult(
        workspace_id="ws-sparse",
        status=QueryStatus.RETRIEVED,
        relevance_threshold=0.0,
        chunks=[chunk],
    )

    app = create_test_app(mock_knowledge_service)
    client = TestClient(app)

    response = client.post(
        "/api/v1/kb/query",
        headers={HEADER_WORKSPACE_ID: "ws-sparse"},
        json={
            "query_text": "BH-06",
            "method": "sparse",
            "relevance_threshold": 0.0,
        },
    )

    assert response.status_code == 200
    data = response.json()
    assert data["chunks"][0]["coalesced_chunk_indices"] == [1, 2]
    mock_knowledge_service.query.assert_awaited_once_with(
        workspace_id="ws-sparse",
        query_text="BH-06",
        top_k=5,
        relevance_threshold=0.0,
        prefetch_limit=50,
        method="sparse",
        task="search",
        coalesce=True,
        max_chunks_per_doc=2,
    )


def test_query_knowledge_base_accepts_upper_bound_parameters(
    mock_knowledge_service: MagicMock,
) -> None:
    """Verify POST /api/v1/kb/query accepts exact maximum boundary values."""
    expected_result = KnowledgeQueryResult(
        workspace_id="ws-bounds",
        status=QueryStatus.RETRIEVED,
        relevance_threshold=0.65,
        chunks=[],
    )
    mock_knowledge_service.query.return_value = expected_result

    app = create_test_app(mock_knowledge_service)
    client = TestClient(app)

    response = client.post(
        "/api/v1/kb/query",
        headers={HEADER_WORKSPACE_ID: "ws-bounds"},
        json={
            "query_text": "chính sách bảo hành",
            "top_k": 100,
            "prefetch_limit": 200,
            "max_chunks_per_doc": 10,
        },
    )

    assert response.status_code == 200
    mock_knowledge_service.query.assert_awaited_once_with(
        workspace_id="ws-bounds",
        query_text="chính sách bảo hành",
        top_k=100,
        relevance_threshold=None,
        prefetch_limit=200,
        method="hybrid",
        task="search",
        coalesce=True,
        max_chunks_per_doc=10,
    )


@pytest.mark.parametrize(
    ("payload", "expected_field"),
    [
        ({"query_text": "chính sách bảo hành", "top_k": 101, "prefetch_limit": 200}, "top_k"),
        ({"query_text": "chính sách bảo hành", "prefetch_limit": 201}, "prefetch_limit"),
        ({"query_text": "chính sách bảo hành", "max_chunks_per_doc": 11}, "max_chunks_per_doc"),
    ],
)
def test_query_knowledge_base_rejects_above_upper_bounds_with_rfc9457_422(
    payload: dict[str, object],
    expected_field: str,
    mock_knowledge_service: MagicMock,
) -> None:
    """Verify out-of-range upper bound values return RFC 9457 422 without calling service."""
    app = create_test_app(mock_knowledge_service)
    client = TestClient(app)

    response = client.post(
        "/api/v1/kb/query",
        headers={HEADER_WORKSPACE_ID: "ws-valid"},
        json=payload,
    )

    assert response.status_code == 422
    data = response.json()
    assert "error" in data
    assert data["error"]["status"] == 422
    assert data["error"]["title"] == "Unprocessable Entity"
    assert any(
        param["name"] == f"body.{expected_field}" and param["type"] == "less_than_equal"
        for param in data["error"]["invalid_params"]
    )
    mock_knowledge_service.query.assert_not_called()


class QueryAuthContext(NamedTuple):
    """Auth-enforced query test context with isolated AuthService and mock KnowledgeService."""

    client: TestClient
    mock_service: MagicMock
    workspace_id: str
    owner_alpha_token: str
    owner_beta_token: str
    staff_alpha_token: str
    customer_alpha_token: str


def create_auth_query_app(mock_service: MagicMock, auth_service: AuthService) -> FastAPI:
    """Create FastAPI app with kb_router enforcing real require_portal_owner authorization."""
    app = FastAPI()
    register_exception_handlers(app)
    app.include_router(kb_router, prefix="/api/v1/kb")
    app.include_router(kb_router, prefix="/api/kb")
    app.dependency_overrides[get_knowledge_service] = lambda: mock_service
    app.dependency_overrides[get_auth_service_dep] = lambda: auth_service
    return app


@pytest.fixture
def query_auth_ctx(
    tmp_path,
    monkeypatch,
    mock_knowledge_service: MagicMock,
) -> Iterator[QueryAuthContext]:
    """Provide FastAPI TestClient exercising real auth and workspace isolation on /kb/query."""
    monkeypatch.setenv("WORKSPACE_CONFIG_DIR", str(tmp_path / "ws_configs"))
    monkeypatch.setattr(
        "services.knowledge.document_store.DocumentStore.ensure_bucket_exists",
        lambda self, ws_id: f"ws-{ws_id}",
    )

    auth_service = AuthService(db_path=tmp_path / "query_auth.db")
    test_password = "test_password_123"  # pragma: allowlist secret

    _, owner_alpha, _, _ = auth_service.register_user_with_workspace(
        username="owner_alpha",
        email="owner_alpha@example.local",
        password=test_password,
        role=UserRole.OWNER,
        full_name="Chủ cửa hàng Alpha",
    )
    auth_service.create_workspace(
        owner_alpha,
        WorkspaceCreateRequest(
            workspace_id="ws-alpha",
            name="Cửa hàng Alpha",
            greeting="Xin chào từ Alpha!",
            hotline="0901000001",
        ),
    )
    owner_alpha_token, _, _ = auth_service.authenticate("owner_alpha", test_password)

    _, owner_beta, _, _ = auth_service.register_user_with_workspace(
        username="owner_beta",
        email="owner_beta@example.local",
        password=test_password,
        role=UserRole.OWNER,
        full_name="Chủ cửa hàng Beta",
    )
    auth_service.create_workspace(
        owner_beta,
        WorkspaceCreateRequest(
            workspace_id="ws-beta",
            name="Cửa hàng Beta",
            greeting="Xin chào từ Beta!",
            hotline="0901000002",
        ),
    )
    owner_beta_token, _, _ = auth_service.authenticate("owner_beta", test_password)

    auth_service.register_user_with_workspace(
        username="staff_alpha",
        email="staff_alpha@example.local",
        password=test_password,
        role=UserRole.STAFF,
        full_name="Nhân viên CSKH Alpha",
    )
    staff_alpha_token, _, _ = auth_service.authenticate("staff_alpha", test_password)

    auth_service.register_user_with_workspace(
        username="customer_alpha",
        email="customer_alpha@example.local",
        password=test_password,
        role=UserRole.CUSTOMER,
        full_name="Khách hàng Alpha",
    )
    customer_alpha_token, _, _ = auth_service.authenticate("customer_alpha", test_password)

    app = create_auth_query_app(mock_knowledge_service, auth_service)
    client = TestClient(app)
    try:
        yield QueryAuthContext(
            client=client,
            mock_service=mock_knowledge_service,
            workspace_id="ws-alpha",
            owner_alpha_token=owner_alpha_token,
            owner_beta_token=owner_beta_token,
            staff_alpha_token=staff_alpha_token,
            customer_alpha_token=customer_alpha_token,
        )
    finally:
        app.dependency_overrides.clear()


@pytest.mark.parametrize("path", ["/api/v1/kb/query", "/api/kb/query"])
def test_query_knowledge_base_unauthenticated_and_x_session_token_return_401(
    path: str,
    query_auth_ctx: QueryAuthContext,
) -> None:
    """Verify missing Bearer token or X-Session-Token header returns 401 on KB query routes."""
    res_missing = query_auth_ctx.client.post(
        path,
        headers={HEADER_WORKSPACE_ID: query_auth_ctx.workspace_id},
        json={"query_text": "chính sách đổi trả"},
    )
    assert res_missing.status_code == 401
    assert res_missing.json()["error"]["status"] == 401

    res_session_hdr = query_auth_ctx.client.post(
        path,
        headers={
            HEADER_WORKSPACE_ID: query_auth_ctx.workspace_id,
            "X-Session-Token": query_auth_ctx.owner_alpha_token,
        },
        json={"query_text": "chính sách đổi trả"},
    )
    assert res_session_hdr.status_code == 401
    assert res_session_hdr.json()["error"]["status"] == 401
    query_auth_ctx.mock_service.query.assert_not_called()


@pytest.mark.parametrize("path", ["/api/v1/kb/query", "/api/kb/query"])
def test_query_knowledge_base_staff_and_customer_return_403(
    path: str,
    query_auth_ctx: QueryAuthContext,
) -> None:
    """Verify staff and customer accounts are rejected with 403 on KB query routes."""
    for token in (query_auth_ctx.staff_alpha_token, query_auth_ctx.customer_alpha_token):
        res = query_auth_ctx.client.post(
            path,
            headers={
                HEADER_WORKSPACE_ID: query_auth_ctx.workspace_id,
                "Authorization": f"Bearer {token}",
            },
            json={"query_text": "chính sách đổi trả"},
        )
        assert res.status_code == 403
        assert res.json()["error"]["status"] == 403

    query_auth_ctx.mock_service.query.assert_not_called()


@pytest.mark.parametrize("path", ["/api/v1/kb/query", "/api/kb/query"])
def test_query_knowledge_base_cross_workspace_owner_returns_403(
    path: str,
    query_auth_ctx: QueryAuthContext,
) -> None:
    """Verify an owner of another workspace receives 403 when querying ws-alpha."""
    res = query_auth_ctx.client.post(
        path,
        headers={
            HEADER_WORKSPACE_ID: query_auth_ctx.workspace_id,
            "Authorization": f"Bearer {query_auth_ctx.owner_beta_token}",
        },
        json={"query_text": "chính sách đổi trả"},
    )
    assert res.status_code == 403
    assert res.json()["error"]["status"] == 403
    query_auth_ctx.mock_service.query.assert_not_called()


@pytest.mark.parametrize("path", ["/api/v1/kb/query", "/api/kb/query"])
def test_query_knowledge_base_owning_owner_returns_200(
    path: str,
    query_auth_ctx: QueryAuthContext,
) -> None:
    """Verify the owning owner receives 200 and executes KnowledgeService.query."""
    query_auth_ctx.mock_service.query.return_value = KnowledgeQueryResult(
        workspace_id=query_auth_ctx.workspace_id,
        status=QueryStatus.RETRIEVED,
        relevance_threshold=0.65,
        chunks=[],
    )

    res = query_auth_ctx.client.post(
        path,
        headers={
            HEADER_WORKSPACE_ID: query_auth_ctx.workspace_id,
            "Authorization": f"Bearer {query_auth_ctx.owner_alpha_token}",
        },
        json={"query_text": "chính sách đổi trả"},
    )
    assert res.status_code == 200
    assert res.json()["workspace_id"] == query_auth_ctx.workspace_id
    query_auth_ctx.mock_service.query.assert_awaited_once()
