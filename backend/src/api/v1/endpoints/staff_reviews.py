"""Queue of replies awaiting staff review (the human review step of the main workflow).

- GET  /staff/reviews                       : list (filter by status, pending by default; supports limit/offset & ETag)
- GET  /staff/reviews/count                 : lightweight pending and total counts for the active workspace
- GET  /staff/reviews/{review_id}           : details of one request
- POST /staff/reviews/{review_id}/decision  : approve | edit | reject -> the graph resumes, the customer gets the reply
                                              (widget: fetched by /chat/updates; Messenger: sent right away through the
                                              Send API, only inside the 24-hour window, services/messenger.py)
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query, Request, Response, status
from fastapi.responses import StreamingResponse
from pydantic import Field

from agents.orchestrator import Review, ReviewStatus
from api.deps import require_staff
from api.v1.endpoints import chat
from api.v1.endpoints.staff_tickets import get_current_workspace_id
from core.base_schema import BaseSchema
from core.exceptions import AppException, BadRequestError, NotFoundError
from schemas.auth import User
from schemas.ticket import Channel, conversation_channel
from services import messenger
from services.messenger_queue import get_messenger_queue
from services.sse_events import (
    SseEnvelope,
    StreamLimitExceededError,
    get_sse_event_hub,
    stream_sse_queue,
)

router = APIRouter()
logger = logging.getLogger(__name__)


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
    total: int = 0
    pending_count: int = 0


class ReviewCountResponse(BaseSchema):
    pending: int
    total: int


class ReviewDecisionRequest(BaseSchema):
    decision: Literal["approve", "edit", "reject"]
    reply: str | None = Field(None, description="Câu trả lời mới (bắt buộc khi edit, tuỳ chọn khi reject)")
    note: str = Field("", description="Ghi chú nội bộ của nhân viên")


def _compute_reviews_etag(
    workspace_id: str,
    status: str | None,
    limit: int,
    offset: int,
    total: int,
    pending_count: int,
    max_created_at: str,
    max_decided_at: str,
) -> str:
    raw = f"{workspace_id}|{status or 'all'}|{limit}|{offset}|{total}|{pending_count}|{max_created_at}|{max_decided_at}"
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]
    return f'W/"{digest}"'


def _normalize_weak_etag(tag: str) -> str:
    cleaned = tag.strip()
    if cleaned.startswith(("W/", "w/")):
        cleaned = cleaned[2:].strip()
    return cleaned


def _etag_matches(if_none_match: str | None, etag: str) -> bool:
    if not if_none_match:
        return False
    target = _normalize_weak_etag(etag)
    for part in if_none_match.split(","):
        candidate = part.strip()
        if candidate == "*" or _normalize_weak_etag(candidate) == target:
            return True
    return False


@router.get("/staff/reviews", response_model=ReviewListResponse)
def list_reviews(
    request: Request,
    response: Response,
    workspace_id: Annotated[str, Depends(get_current_workspace_id)],
    _staff: Annotated[User, Depends(require_staff)],
    status: Annotated[
        str | None,
        Query(description="Lọc theo trạng thái; bỏ trống hoặc 'all' = tất cả"),
    ] = ReviewStatus.PENDING.value,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> ReviewListResponse | Response:
    raw = (status or "").strip().lower()
    if not raw or raw == "all":
        status_value: str | None = None
    else:
        try:
            status_value = ReviewStatus(raw).value
        except ValueError as exc:
            raise BadRequestError(detail=f"Trạng thái lọc không hợp lệ: {status}") from exc

    store = chat.get_orchestrator(workspace_id).reviews
    total = store.count(workspace_id, status_value)
    pending_count = (
        total if status_value == ReviewStatus.PENDING.value else store.count(workspace_id, ReviewStatus.PENDING.value)
    )
    max_created_at, max_decided_at = store.latest_timestamps(workspace_id)
    etag = _compute_reviews_etag(
        workspace_id=workspace_id,
        status=status_value,
        limit=limit,
        offset=offset,
        total=total,
        pending_count=pending_count,
        max_created_at=max_created_at,
        max_decided_at=max_decided_at,
    )

    if _etag_matches(request.headers.get("if-none-match"), etag):
        return Response(
            status_code=304,
            headers={"ETag": etag, "Cache-Control": "no-cache"},
        )

    reviews = store.list(workspace_id, status_value, limit, offset)
    response.headers["ETag"] = etag
    response.headers["Cache-Control"] = "no-cache"
    return ReviewListResponse(
        items=[ReviewOut.of(r) for r in reviews],
        total=total,
        pending_count=pending_count,
    )


@router.get("/staff/reviews/count", response_model=ReviewCountResponse)
def count_reviews(
    workspace_id: Annotated[str, Depends(get_current_workspace_id)],
    _staff: Annotated[User, Depends(require_staff)],
) -> ReviewCountResponse:
    store = chat.get_orchestrator(workspace_id).reviews
    pending = store.count(workspace_id, ReviewStatus.PENDING.value)
    total = store.count(workspace_id, None)
    return ReviewCountResponse(pending=pending, total=total)


@router.get("/staff/reviews/events", summary="Stream workspace staff review events via SSE")
async def stream_review_events(
    request: Request,
    workspace_id: Annotated[str, Depends(get_current_workspace_id)],
    _staff: Annotated[User, Depends(require_staff)],
) -> StreamingResponse:
    """Persistent workspace-scoped SSE stream pushing review creation and decision events."""

    def _load_review_counts() -> tuple[int, int]:
        store = chat.get_orchestrator(workspace_id).reviews
        return (
            store.count(workspace_id, ReviewStatus.PENDING.value),
            store.count(workspace_id, None),
        )

    pending, total = await asyncio.to_thread(_load_review_counts)

    try:
        queue, unsubscribe = get_sse_event_hub().subscribe_staff_reviews(workspace_id)
    except StreamLimitExceededError as exc:
        logger.warning(
            "Staff review SSE stream rejected due to limit (workspace_id=%s, staff_id=%s)",
            workspace_id,
            _staff.user_id,
        )
        raise AppException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            title="Too Many Requests",
            detail=str(exc),
        ) from exc

    initial = [
        SseEnvelope(
            event="snapshot",
            data={
                "type": "snapshot",
                "workspace_id": workspace_id,
                "pending": pending,
                "total": total,
            },
        )
    ]

    return StreamingResponse(
        stream_sse_queue(queue, unsubscribe, request=request, initial_envelopes=initial),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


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
        logger.warning(
            "Staff review decision failed: review not found (workspace_id=%s, review_id=%s, decision=%s, staff_id=%s)",
            workspace_id,
            review_id,
            payload.decision,
            _staff.user_id,
        )
        raise NotFoundError(detail=str(exc)) from exc
    except ValueError as exc:
        logger.warning(
            "Staff review decision rejected: invalid state or payload "
            "(workspace_id=%s, review_id=%s, decision=%s, staff_id=%s)",
            workspace_id,
            review_id,
            payload.decision,
            _staff.user_id,
        )
        raise BadRequestError(detail=str(exc)) from exc
    logger.info(
        "Staff review action recorded (workspace_id=%s, review_id=%s, decision=%s, status=%s, staff_id=%s)",
        workspace_id,
        review_id,
        payload.decision,
        review.status,
        _staff.user_id,
    )
    if conversation_channel(review.session_id) == Channel.MESSENGER:
        queue = get_messenger_queue()
        if queue.is_running:
            queue.enqueue_review_delivery(
                workspace_id,
                review.session_id,
                review_id=review.review_id,
                orchestrator_for=chat.get_orchestrator,
                trace_id=review.run_id,
            )
        else:
            messenger.deliver_review_updates(workspace_id, review.session_id, orchestrator)
            review = orchestrator.reviews.get(review_id) or review
    return ReviewOut.of(review)
