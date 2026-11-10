"""Generate the Business API OpenAPI file from contract.py (single source of truth, never hand-written).

Run from backend/src:  python -m business_api.openapi  (overwrites docs/business-api/openapi.yaml)
Businesses open this file in Swagger Editor / Postman to read the schema and generate server code.
"""

from pathlib import Path

import yaml
from fastapi import FastAPI, Security
from fastapi.security import APIKeyHeader
from pydantic import BaseModel

from business_api.contract import (
    CONTRACT_VERSION,
    ENDPOINTS,
    ERROR_HTTP_STATUS,
    BusinessMeta,
    Endpoint,
    EndpointSpec,
    ErrorCode,
    ErrorResponse,
)

OUTPUT = Path(__file__).resolve().parents[3] / "docs" / "business-api" / "openapi.yaml"
API_KEY = APIKeyHeader(
    name="X-Api-Key", auto_error=False, description="Khoá do doanh nghiệp cấp"
)
DESCRIPTION = (
    "Mọi doanh nghiệp trên BizCare cài cùng bộ endpoint này tại `{workspace_url}`. "
    "Hướng dẫn đầy đủ: docs/business-api/README.md."
)


def _errors(spec: EndpointSpec) -> dict[int, dict]:
    codes = [ErrorCode.UNAUTHORIZED, ErrorCode.INVALID_INPUT, ErrorCode.INTERNAL_ERROR]
    if spec.identity:
        codes.append(ErrorCode.NOT_FOUND_OR_MISMATCH)
    if spec.write:
        codes += [ErrorCode.SLOT_UNAVAILABLE, ErrorCode.NOT_ALLOWED]
    by_status: dict[int, list[str]] = {}
    for code in codes:
        by_status.setdefault(ERROR_HTTP_STATUS[code], []).append(code)
    return {
        status: {"model": ErrorResponse, "description": ", ".join(names)}
        for status, names in sorted(by_status.items())
    }


def _stub(model: type[BaseModel]):
    """Empty function carrying the body type so FastAPI generates the schema (never called)."""

    def endpoint(body: model, api_key: str | None = Security(API_KEY)): ...

    return endpoint


def build_app() -> FastAPI:
    app = FastAPI(
        title="BizCare Business API", version=CONTRACT_VERSION, description=DESCRIPTION
    )
    app.add_api_route(
        f"/{Endpoint.META}",
        _stub_meta,
        methods=["GET"],
        response_model=BusinessMeta,
        operation_id=Endpoint.META,
        summary="Doanh nghiệp tự mô tả: nhãn, mã mẫu, dịch vụ, trường riêng",
        tags=["meta"],
    )
    for endpoint, spec in ENDPOINTS.items():
        write_note = (
            " Mặc định ghi thật; body có 'dry_run': true (tuỳ chọn) để chỉ xem trước, không ghi."
            if spec.write
            else ""
        )
        identity_note = (
            " Sai mã hoặc sai SĐT đều trả 404 NOT_FOUND_OR_MISMATCH."
            if spec.identity
            else ""
        )
        app.add_api_route(
            f"/{endpoint}",
            _stub(spec.request),
            methods=["POST"],
            response_model=spec.response,
            responses=_errors(spec),
            operation_id=endpoint,
            summary=spec.summary,
            description=f"Tool `{endpoint}` của agent.{identity_note}{write_note}",
            tags=[spec.capability],
        )
    return app


def _stub_meta(api_key: str | None = Security(API_KEY)): ...


def render() -> str:
    return yaml.safe_dump(
        build_app().openapi(), allow_unicode=True, sort_keys=False, width=100
    )


if __name__ == "__main__":
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(render(), encoding="utf-8")
    print(f"Đã ghi {OUTPUT}")
