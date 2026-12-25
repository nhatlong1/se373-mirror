"""Per-step summaries for the Portal trace ("Tiến trình"): what each workflow node received and produced.

Every node of the turn graph gets a small `summary` dict ({"input": ..., "output": ...}) next to its name,
latency and status, so the owner can follow a turn step by step when debugging or demoing. Summaries are
deliberately short (previews, counts, labels): the full data already lives in other trace fields
(intent, retrieval, tool_calls, uc08_review). The whole record is PII-masked when written
(observability.storage.save_run_trace -> security.hook).

`route_reason` explains why the graph took a branch; it mirrors BizCareOrchestrator._route.
"""

from __future__ import annotations

from typing import Any

PREVIEW_CHARS = 200


def preview(text: Any, limit: int = PREVIEW_CHARS) -> str:
    value = "" if text is None else str(text)
    return value if len(value) <= limit else value[: limit - 1] + "…"


def _drop_empty(data: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in data.items() if v not in (None, "", [], {})}


def _tool_statuses(outputs: list[Any]) -> list[str]:
    return [str(o.get("status")) for o in outputs if isinstance(o, dict) and o.get("status")]


def step_summary(node: str, state: dict[str, Any], update: dict[str, Any] | None) -> dict[str, Any]:
    """Short input/output of one node. `state` is what the node received, `update` what it returned."""
    update = update or {}
    raw_details = update.get("details")
    raw_state_details = state.get("details")
    details: dict[str, Any] = (
        raw_details
        if isinstance(raw_details, dict)
        else (raw_state_details if isinstance(raw_state_details, dict) else {})
    )
    out: dict[str, Any] = {}
    inp: dict[str, Any] = {}

    if node == "load_context":
        out = {"awaiting_confirmation": bool(update.get("awaiting_confirmation"))}
    elif node == "classify":
        inp = {"message": preview(state.get("message_masked"))}
        intent = update.get("intent") or {}
        out = {
            "primary_intent": intent.get("primary_intent"),
            "intents": intent.get("intents"),
            "route": intent.get("route"),
            "missing_fields": intent.get("missing_fields"),
            "sentiment": intent.get("sentiment"),
            "confidence": intent.get("confidence"),
            "plan_steps": len(update.get("plan") or []),
            # UC-01 answered by itself: blocked message or classification failure
            "direct_reply": preview(update.get("uc01_reply")) if update.get("uc01_reply") else None,
        }
    elif node in ("uc01_reply", "fast_reply"):
        out = {"draft": preview(update.get("draft")), "fast_path": details.get("fast_path")}
    elif node == "uc02":
        rag = details.get("rag") or {}
        out = {
            "query": preview(rag.get("query")),
            "no_info": rag.get("no_info"),
            "reason": rag.get("reason"),
            "attempts": rag.get("attempts"),
            "retrieval_rounds": rag.get("retrieval_rounds"),
            "read_chunks_used": rag.get("read_chunks_used"),
            "table_queries": len(rag.get("table_queries") or []) if rag.get("table_queries") else None,
            "preseeded": True if rag.get("preseeded") else None,
            "chunks": len(rag.get("retrieved") or []),
            "citations": len(details.get("citations") or []),
            "draft": preview(update.get("draft")),
        }
    elif node == "uc03":
        outputs = details.get("tool_outputs") or []
        out = {
            "tool_calls": details.get("tool_calls_count", 0),
            "tool_statuses": _tool_statuses(outputs),
            "awaiting_confirmation": details.get("awaiting_confirmation"),
            "ungrounded_facts": details.get("ungrounded_facts"),
            "workspace_unavailable": details.get("workspace_unavailable"),
            "draft": preview(update.get("draft")),
        }
    elif node == "multi_intent":
        out = {
            "groups_executed": details.get("groups_executed"),
            "tool_calls": details.get("tool_calls_count"),
            "draft": preview(update.get("draft")),
        }
    elif node == "uc08_review":
        inp = {"draft": preview(state.get("draft"))}
        review = details.get("uc08_review") or {}
        rounds = review.get("rounds") or []
        findings = sum(len(((r or {}).get("review") or {}).get("findings") or []) for r in rounds)
        out = {
            "verdict": review.get("final_verdict"),
            "rounds_used": review.get("rounds_used"),
            "findings": findings,
            "revised": bool(review) and (review.get("final_reply") or "") != (state.get("draft") or ""),
            "used_fallback": review.get("used_fallback"),
            "draft": preview(update.get("draft")),
        }
    elif node == "check_review":
        reason = update.get("review_reason")
        out = {
            "needs_staff_review": bool(reason),
            "reason": reason,
            "agent_halted": state.get("agent_halted"),
            "ungrounded_facts": details.get("ungrounded_facts"),
        }
    elif node == "open_review":
        out = {"review_id": update.get("review_id"), "reason": state.get("review_reason")}
    elif node == "await_review":
        decision = update.get("decision") or {}
        out = {"decision": decision.get("decision"), "note": preview(decision.get("note"))}
    elif node == "deliver":
        decision = state.get("decision") or {}
        out = {"reply": preview(update.get("reply")), "staff_decision": decision.get("decision")}

    summary = _drop_empty({"input": _drop_empty(inp), "output": _drop_empty(out)})
    return summary


def route_reason(state: dict[str, Any], route: str, *, fast_path: bool) -> str:
    """Why `BizCareOrchestrator._route` chose `route` after classification (Vietnamese, for the portal)."""
    intent = state.get("intent") or {}
    primary = intent.get("primary_intent") or "?"
    if route == "uc01_reply":
        return "Bước phân loại tự trả lời (tin nhắn bị chặn hoặc không phân loại được)"
    if route == "fast_reply" and fast_path:
        return f"Ý định '{primary}' trả lời nhanh bằng mẫu, không cần tra cứu"
    if route == "multi_intent":
        return "Tin nhắn có ý định thuộc từ 2 nhóm trở lên: xử lý lần lượt từng nhóm"
    if route == "uc02":
        return f"Ý định chính '{primary}' là hỏi đáp/chính sách: tra cứu kho tri thức"
    return f"Ý định chính '{primary}' cần tra cứu hệ thống của tiệm hoặc tạo ticket"
