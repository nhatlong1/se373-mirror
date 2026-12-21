"""Read side of the agent traces for the portal (P3-T11 S10 dashboard, S11 trace explorer).

One customer message = one run_id. A run can have several JSONL lines in traces/<workspace>/trace.jsonl:
- the workflow line written by the orchestrator (node "workflow": nodes, UC-01 result, UC-02 retrieval,
  UC-08 review, skills, workflow token usage),
- the UC-03 line written by its tracer (tool calls with arguments/result/latency, ticket branch, UC-03 tokens),
- a "review_decision" line when staff approve / edit / reject the turn later,
- a "channel_send" line per Messenger send of the run (P3-T12: send_message sent / blocked / failed).
This module merges them per run. It only ever opens the file of the workspace it is given; the endpoint
decides which workspace the caller may read (de_tai_03 §4.4). Lines were PII-masked before being written.

STRICT CONSTRAINT: No regular expressions are used in this module.
"""

from __future__ import annotations

import json
import logging
import math
from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from observability.storage import get_trace_root
from schemas.ticket import conversation_channel

logger = logging.getLogger("bizcare.trace_explorer")

TRACE_FILE = "trace.jsonl"
TICKET_TOOLS = frozenset({"create_ticket", "update_ticket", "get_ticket", "list_tickets"})
PREVIEW_CHARS = 140


def _workspace_file(workspace_id: str) -> Path:
    return get_trace_root() / workspace_id / TRACE_FILE


def load_records(workspace_id: str) -> list[dict[str, Any]]:
    path = _workspace_file(workspace_id)
    if not path.is_file():
        return []
    records: list[dict[str, Any]] = []
    with path.open(encoding="utf-8", errors="replace") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            # Defence in depth: a line that claims another workspace is never shown.
            if isinstance(rec, dict) and rec.get("run_id") and rec.get("workspace_id", workspace_id) == workspace_id:
                records.append(rec)
    return records


def group_runs(records: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    runs: dict[str, list[dict[str, Any]]] = {}
    for rec in records:
        runs.setdefault(str(rec["run_id"]), []).append(rec)
    return runs


def _kind(rec: dict[str, Any]) -> str:
    node = rec.get("node")
    if node == "workflow":
        return "workflow"
    if node == "review_decision":
        return "review_decision"
    if node == "channel_send":
        return "channel_send"
    return "uc03"


def _by_kind(records: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for rec in records:
        out[_kind(rec)] = rec  # last line of each kind wins
    return out


def _preview(value: Any) -> str:
    text = value if isinstance(value, str) else ("" if value is None else json.dumps(value, ensure_ascii=False))
    return text if len(text) <= PREVIEW_CHARS else text[: PREVIEW_CHARS - 1] + "…"


def _tool_calls(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []
    for rec in records:
        calls.extend(c for c in rec.get("tool_calls") or [] if isinstance(c, dict))
    return calls


def use_cases(records: list[dict[str, Any]]) -> list[str]:
    kinds = _by_kind(records)
    wf = kinds.get("workflow", {})
    handler = wf.get("handler") or ("uc03" if "uc03" in kinds else "")
    nodes = {n.get("node") for n in wf.get("nodes") or [] if isinstance(n, dict)}
    found: list[str] = []
    if (wf.get("intent") or {}).get("primary_intent") or "classify" in nodes:
        found.append("UC-01")
    if handler == "uc02" or wf.get("retrieval"):
        found.append("UC-02")
    if handler == "uc03" or "uc03" in kinds:
        found.append("UC-03")
    tool_names = {c.get("tool_name") for c in _tool_calls(records)}
    if tool_names & TICKET_TOOLS or any(r.get("ticket_branch") for r in records):
        found.append("UC-04")
    if (wf.get("memory") or {}).get("history_turns") or any(r.get("compaction") for r in records):
        found.append("UC-06")
    if wf.get("uc08_review"):
        found.append("UC-08")
    return found


def _tokens(records: list[dict[str, Any]]) -> dict[str, Any]:
    total = prompt = completion = 0
    cost = 0.0
    sources: list[dict[str, Any]] = []
    for rec in records:
        usage = rec.get("token_usage")
        if not isinstance(usage, dict):
            continue
        t = int(usage.get("total_tokens") or 0)
        p = int(usage.get("prompt_tokens") or 0)
        c = int(usage.get("completion_tokens") or 0)
        usd = float(usage.get("estimated_cost_usd") or 0.0)
        total, prompt, completion, cost = (
            total + t,
            prompt + p,
            completion + c,
            cost + usd,
        )
        kind = _kind(rec)
        sources.append(
            {
                "source": "Workflow (UC-01, UC-02, UC-08)" if kind == "workflow" else "UC-03 agent + tool",
                "total_tokens": t,
                "prompt_tokens": p,
                "completion_tokens": c,
                "estimated_cost_usd": round(usd, 6),
                "llm_calls": usage.get("llm_calls"),
            }
        )
    return {
        "total_tokens": total,
        "prompt_tokens": prompt,
        "completion_tokens": completion,
        "estimated_cost_usd": round(cost, 6),
        "sources": sources,
    }


def _review(records: list[dict[str, Any]]) -> dict[str, Any]:
    kinds = _by_kind(records)
    wf = kinds.get("workflow", {})
    decision = kinds.get("review_decision")
    staff = (decision or {}).get("review") or wf.get("review") or {}
    return {
        "uc08_verdict": (wf.get("uc08_review") or {}).get("final_verdict") or wf.get("review_verdict"),
        "staff_status": staff.get("status"),
        "staff_reason": staff.get("reason"),
        "review_id": staff.get("review_id"),
    }


def _deliveries(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """What each Messenger send of the run did (send_message output: status, reason, detail)."""
    out: list[dict[str, Any]] = []
    for rec in records:
        if _kind(rec) != "channel_send":
            continue
        for call in rec.get("tool_calls") or []:
            if isinstance(call, dict) and isinstance(call.get("output"), dict):
                out.append(
                    {
                        "timestamp": rec.get("timestamp"),
                        "kind": (call.get("arguments") or {}).get("kind"),
                        **call["output"],
                    }
                )
    return out


# Tool result statuses that mean the tool did its job (tools/result.py); anything else is shown as a warning.
OK_TOOL_STATUSES = frozenset({"ok", "done", "confirmation_required", "pending_approval"})


def _tool_result_status(call: dict[str, Any]) -> str | None:
    output = call.get("output")
    return str(output.get("status")) if isinstance(output, dict) and output.get("status") else None


def flags(records: list[dict[str, Any]], review: dict[str, Any] | None = None) -> list[str]:
    """Things worth a highlight in the Portal list and detail (warnings, not failures).

    staff_review   the turn was sent to staff for review
    uc08_blocked   the UC-08 reviewer did not approve: the safe fallback reply was sent
    uc08_revised   the UC-08 reviewer rewrote the draft before sending
    no_info        the knowledge base had no answer
    tool_failed    a tool call errored or returned a non-success status (not_found, api_unavailable...)
    retried        the Business API or the UC-02 answer step had to be tried again
    """
    kinds = _by_kind(records)
    wf = kinds.get("workflow", {})
    review = review or _review(records)
    out: list[str] = []
    if review.get("staff_status"):
        out.append("staff_review")
    reviewer = wf.get("uc08_review") or {}
    if reviewer:
        rounds = reviewer.get("rounds") or []
        first_draft = (rounds[0] or {}).get("draft") if rounds else None
        if reviewer.get("final_verdict") not in (None, "approve"):
            out.append("uc08_blocked")
        elif first_draft is not None and reviewer.get("final_reply") != first_draft:
            out.append("uc08_revised")
    retrieval = wf.get("retrieval") or {}
    if retrieval.get("no_info"):
        out.append("no_info")
    calls = _tool_calls(records)
    if any(c.get("status") == "error" or (_tool_result_status(c) or "ok") not in OK_TOOL_STATUSES for c in calls):
        out.append("tool_failed")
    attempts = [(c.get("output") or {}).get("attempts") for c in calls if isinstance(c.get("output"), dict)]
    if any(isinstance(a, int) and a > 1 for a in attempts) or (retrieval.get("attempts") or 0) > 1:
        out.append("retried")
    return out


def _status(records: list[dict[str, Any]], review: dict[str, Any]) -> str:
    if any(r.get("status") == "error" or r.get("error") for r in records):
        return "error"
    if review.get("staff_status") == "pending":
        return "pending_review"
    return "success"


def summarize(run_id: str, records: list[dict[str, Any]]) -> dict[str, Any]:
    kinds = _by_kind(records)
    wf = kinds.get("workflow", {})
    uc03 = kinds.get("uc03", {})
    first = records[0]
    review = _review(records)
    tokens = _tokens(records)
    intent = (wf.get("intent") or {}).get("primary_intent") or (
        (uc03.get("intent_classification") or {}).get("primary_intent") if not wf else None
    )
    conversation_id = str(first.get("conversation_id") or "")
    deliveries = _deliveries(records)
    return {
        "run_id": run_id,
        "conversation_id": conversation_id,
        "channel": str(conversation_channel(conversation_id)),
        # Messenger only: did the last answer of the run reach the customer (sent / blocked / failed).
        "delivery": deliveries[-1].get("status") if deliveries else None,
        "timestamp": min(str(r.get("timestamp") or "") for r in records),
        "handler": wf.get("handler") or ("uc03" if uc03 else (kinds.get("review_decision") or {}).get("handler", "")),
        "use_cases": use_cases(records),
        "intent": intent,
        "status": _status(records, review),
        "latency_ms": wf.get("total_latency_ms") or uc03.get("total_latency_ms"),
        "total_tokens": tokens["total_tokens"],
        "estimated_cost_usd": tokens["estimated_cost_usd"],
        "tool_calls_count": len(_tool_calls(records)),
        "uc08_verdict": review["uc08_verdict"],
        "staff_review": review["staff_status"],
        "flags": flags(records, review),
        "input_preview": _preview(wf.get("input_message") or uc03.get("input_message")),
        "reply_preview": _preview(
            (kinds.get("review_decision") or {}).get("final_response") or wf.get("final_response")
        ),
    }


def list_runs(
    workspace_id: str,
    *,
    conversation_id: str | None = None,
    use_case: str | None = None,
    query: str | None = None,
    limit: int = 300,
) -> dict[str, Any]:
    runs = group_runs(load_records(workspace_id))
    summaries = [summarize(run_id, recs) for run_id, recs in runs.items()]
    summaries.sort(key=lambda s: s["timestamp"], reverse=True)
    if conversation_id:
        summaries = [s for s in summaries if s["conversation_id"] == conversation_id]
    if use_case:
        summaries = [s for s in summaries if use_case in s["use_cases"]]
    if query and query.strip():
        q = query.strip().lower()
        summaries = [
            s
            for s in summaries
            if q in s["run_id"].lower()
            or q in s["conversation_id"].lower()
            or q in (s["input_preview"] or "").lower()
            or q in (s["intent"] or "").lower()
        ]
    total = len(summaries)
    summaries = summaries[:limit]
    return {"workspace_id": workspace_id, "total": total, "runs": summaries}


def _nodes(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for rec in records:
        kind = _kind(rec)
        if kind == "channel_send":
            continue  # shown as the send_message tool call
        if kind in ("workflow", "review_decision"):
            for n in rec.get("nodes") or []:
                if isinstance(n, dict):
                    out.append(
                        {
                            **n,
                            "scope": "workflow" if kind == "workflow" else "staff_review",
                        }
                    )
        else:
            for n in rec.get("nodes_executed") or []:
                if isinstance(n, dict):
                    out.append({**n, "scope": "uc03"})
    return out


def run_detail(workspace_id: str, run_id: str) -> dict[str, Any] | None:
    records = group_runs(load_records(workspace_id)).get(run_id)
    if not records:
        return None
    kinds = _by_kind(records)
    wf = kinds.get("workflow", {})
    uc03 = kinds.get("uc03", {})
    classification = wf.get("intent") or uc03.get("intent_classification") or None
    return {
        "summary": summarize(run_id, records),
        "workspace_id": workspace_id,
        "nodes": _nodes(records),
        # Branch taken at each fork of the turn graph and why (classify -> uc02/uc03..., check_review -> ...)
        "routing": [r for rec in records for r in rec.get("routing") or [] if isinstance(r, dict)],
        "classification": classification,
        "retrieval": wf.get("retrieval") or uc03.get("retrieval"),
        "tool_calls": _tool_calls(records),
        "skills": wf.get("skills") or [],
        "reviewer": wf.get("uc08_review"),
        "review": _review(records),
        "tokens": _tokens(records),
        "memory": wf.get("memory"),
        "compaction": wf.get("compaction") or uc03.get("compaction"),
        "ticket_branch": uc03.get("ticket_branch") or [],
        "money_guard": uc03.get("money_guard"),
        "confirmations": uc03.get("confirmations") or [],
        "deliveries": _deliveries(records),
        "errors": [str(r.get("error")) for r in records if r.get("error")],
        "input_message": wf.get("input_message") or uc03.get("input_message"),
        "final_response": (kinds.get("review_decision") or {}).get("final_response") or wf.get("final_response"),
        "raw": records,
    }


# ---------------------------------------------------------------------------------------------- dashboard (S10)
def _p95(values: list[float]) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    return ordered[max(0, math.ceil(0.95 * len(ordered)) - 1)]  # nearest-rank p95


def _enum_value(value: Any) -> str:
    return str(getattr(value, "value", value))


def dashboard(workspace_id: str, days: int, tickets: list[Any]) -> dict[str, Any]:
    summaries = [summarize(r, recs) for r, recs in group_runs(load_records(workspace_id)).items()]
    since = (datetime.now(UTC) - timedelta(days=days)).isoformat()
    recent = [s for s in summaries if s["timestamp"] >= since]

    latencies = [float(s["latency_ms"]) for s in recent if isinstance(s["latency_ms"], int | float)]
    tokens = [s["total_tokens"] for s in recent]
    cost = sum(s["estimated_cost_usd"] for s in recent)
    daily: dict[str, dict[str, Any]] = defaultdict(lambda: {"runs": 0, "conversations": set(), "cost": 0.0})
    for s in recent:
        day = s["timestamp"][:10]
        daily[day]["runs"] += 1
        daily[day]["conversations"].add(s["conversation_id"])
        daily[day]["cost"] += s["estimated_cost_usd"]

    start = (datetime.now(UTC) - timedelta(days=days - 1)).date()
    series = []
    for i in range(days):
        day = (start + timedelta(days=i)).isoformat()
        d = daily.get(day)
        series.append(
            {
                "date": day,
                "runs": d["runs"] if d else 0,
                "conversations": len(d["conversations"]) if d else 0,
                "cost_usd": round(d["cost"], 6) if d else 0.0,
            }
        )

    ticket_status = Counter(_enum_value(getattr(t, "status", "")) for t in tickets)
    ticket_priority = Counter(_enum_value(getattr(t, "priority", "")) for t in tickets)
    return {
        "workspace_id": workspace_id,
        "days": days,
        "totals": {
            "runs": len(recent),
            "conversations": len({s["conversation_id"] for s in recent}),
            "avg_latency_ms": round(sum(latencies) / len(latencies)) if latencies else None,
            "p95_latency_ms": round(_p95(latencies)) if latencies else None,
            "total_tokens": sum(tokens),
            "avg_tokens_per_run": round(sum(tokens) / len(tokens)) if tokens else None,
            "estimated_cost_usd": round(cost, 6),
            "errors": sum(1 for s in recent if s["status"] == "error"),
            "pending_reviews": sum(1 for s in recent if s["status"] == "pending_review"),
        },
        "by_handler": dict(Counter(s["handler"] or "khác" for s in recent)),
        "by_use_case": dict(Counter(uc for s in recent for uc in s["use_cases"])),
        "by_intent": dict(Counter(s["intent"] for s in recent if s["intent"]).most_common(8)),
        "by_channel": dict(Counter(s["channel"] for s in recent)),
        "uc08_verdicts": dict(Counter(s["uc08_verdict"] for s in recent if s["uc08_verdict"])),
        "staff_reviews": dict(Counter(s["staff_review"] for s in recent if s["staff_review"])),
        "tickets": {
            "total": len(tickets),
            "by_status": dict(ticket_status),
            "by_priority": dict(ticket_priority),
        },
        "series": series,
    }
