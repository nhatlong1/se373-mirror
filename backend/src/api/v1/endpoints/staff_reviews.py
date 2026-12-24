"""Queue of replies awaiting staff review (the human review step of the main workflow).

- GET  /staff/reviews                       : list (filter by status, pending by default)
- GET  /staff/reviews/{review_id}           : details of one request
- POST /staff/reviews/{review_id}/decision  : approve | edit | reject -> the graph resumes, the customer gets the reply
                                              (widget: fetched by /chat/updates; Messenger: sent right away through the
                                              Send API, only inside the 24-hour window, services/messenger.py)
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import Field

from agents.orchestrator import Review, ReviewStatus
from api.deps import require_staff
from api.v1.endpoints import chat
from api.v1.endpoints.staff_tickets import get_current_workspace_id
from core.base_schema import BaseSchema
from core.exceptions import BadRequestError, NotFoundError
from schemas.auth import User
from schemas.ticket import Channel, conversation_channel
from services import messenger

router = APIRouter()


class ReviewOut(BaseSchema):
    review_id: str
    session_id: str
    run_id: str
    customer_message: str
    draft_reply: str
    reason: str
    intent: str
    status: str
    final_reply: str
    staff_note: str
    created_at: str
    decided_at: str
    delivered: bool
    citations: list[dict[str, Any]] = Field(default_factory=list)

    @classmethod
    def of(cls, review: Review) -> ReviewOut:
        data = review.to_dict()
        data.pop("workspace_id", None)
        return cls(**data)


class ReviewListResponse(BaseSchema):
    items: list[ReviewOut]


class ReviewDecisionRequest(BaseSchema):
    decision: Literal["approve", "edit", "reject"]
    reply: str | None = Field(None, description="Câu trả lời mới (bắt buộc khi edit, tuỳ chọn khi reject)")
    note: str = Field("", description="Ghi chú nội bộ của nhân viên")


@router.get("/staff/reviews", response_model=ReviewListResponse)
def list_reviews(
    workspace_id: Annotated[str, Depends(get_current_workspace_id)],
    _staff: Annotated[User, Depends(require_staff)],
    status: Annotated[
        str | None,
        Query(description="Lọc theo trạng thái; bỏ trống hoặc 'all' = tất cả"),
    ] = ReviewStatus.PENDING.value,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> ReviewListResponse:
    raw = (status or "").strip().lower()
    if not raw or raw == "all":
        status_value: str | None = None
    else:
        try:
            status_value = ReviewStatus(raw).value
        except ValueError as exc:
            raise BadRequestError(detail=f"Trạng thái lọc không hợp lệ: {status}") from exc
    reviews = chat.get_orchestrator(workspace_id).reviews.list(workspace_id, status_value, limit)
    return ReviewListResponse(items=[ReviewOut.of(r) for r in reviews])


@router.get("/staff/reviews/{review_id}", response_model=ReviewOut)
def get_review(
    review_id: str,
    workspace_id: Annotated[str, Depends(get_current_workspace_id)],
    _staff: Annotated[User, Depends(require_staff)],
) -> ReviewOut:
    review = chat.get_orchestrator(workspace_id).reviews.get(review_id)
    if review is None or review.workspace_id != workspace_id:
        raise NotFoundError(detail=f"Không tìm thấy yêu cầu duyệt {review_id}")
    return ReviewOut.of(review)


@router.post("/staff/reviews/{review_id}/decision", response_model=ReviewOut)
def decide_review(
    review_id: str,
    payload: ReviewDecisionRequest,
    workspace_id: Annotated[str, Depends(get_current_workspace_id)],
    _staff: Annotated[User, Depends(require_staff)],
) -> ReviewOut:
    orchestrator = chat.get_orchestrator(workspace_id)
    try:
        review = orchestrator.decide(review_id, payload.decision, payload.reply, payload.note)
    except LookupError as exc:
        raise NotFoundError(detail=str(exc)) from exc
    except ValueError as exc:
        raise BadRequestError(detail=str(exc)) from exc
    if conversation_channel(review.session_id) == Channel.MESSENGER:
        messenger.deliver_review_updates(workspace_id, review.session_id, orchestrator)
        review = orchestrator.reviews.get(review_id) or review
    return ReviewOut.of(review)
