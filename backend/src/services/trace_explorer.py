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
from urllib.parse import quote, urlsplit

from core.config import AgentConfig, ConfigError, load_agent_config
from observability.status import TraceStatus
from observability.storage import get_trace_root
from observability.trace_index import (
    query_dashboard_aggregates,
    query_run_records,
    query_runs,
    query_workspace_records,
)
from observability.tracer import run_id_to_langfuse_trace_id
from schemas.ticket import conversation_channel

logger = logging.getLogger(__name__)

TICKET_TOOLS = frozenset({"create_ticket", "update_ticket", "get_ticket", "list_tickets"})
PREVIEW_CHARS = 140


def _workspace_dir(workspace_id: str) -> Path:
    return get_trace_root() / workspace_id


def load_records(workspace_id: str) -> list[dict[str, Any]]:
    records = query_workspace_records(workspace_id, _workspace_dir(workspace_id))
    # Defence in depth: a record that claims another workspace is never shown.
    return [
        rec
        for rec in records
        if isinstance(rec, dict) and rec.get("run_id") and rec.get("workspace_id", workspace_id) == workspace_id
    ]


_DEFAULT_LOAD_RECORDS = load_records


def group_runs(records: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    runs: dict[str, list[dict[str, Any]]] = {}
    for rec in records:
        runs.setdefault(str(rec["run_id"]), []).append(rec)
    return runs


_CALLBACK_LIST_FIELDS = (
    "ticket_branch",
    "confirmations",
    "embedding_calls",
    "llm_errors",
    "llm_calls",
    "nodes_executed",
    "tool_calls",
)

_CALLBACK_PRESERVE_FIELDS = (
    "langfuse_trace_id",
    "money_guard",
    "fast_path",
    "intent_classification",
    "retrieval",
    "compaction",
    "input_message",
    "total_latency_ms",
)


def _load_langfuse_config(workspace_id: str | None = None) -> AgentConfig | None:
    try:
        return load_agent_config(workspace_id)
    except ConfigError as exc:
        logger.warning(
            "Failed to load Langfuse agent config for workspace %s; falling back to default config: %s",
            workspace_id,
            exc,
            extra={"workspace_id": workspace_id},
        )
        try:
            return load_agent_config()
        except ConfigError as fallback_exc:
            logger.error(
                "Failed to load default Langfuse agent config for workspace %s: %s",
                workspace_id,
                fallback_exc,
                extra={"workspace_id": workspace_id},
            )
            return None


_HEX_CHARS = frozenset("0123456789abcdefABCDEF")


def is_valid_langfuse_trace_id(value: Any) -> bool:
    """Return True when ``value`` is a valid 32-character hexadecimal Langfuse trace ID."""
    if not isinstance(value, str):
        return False
    candidate = value.strip()
    return len(candidate) == 32 and all(ch in _HEX_CHARS for ch in candidate)


def build_langfuse_trace_url(
    langfuse_trace_id: str | None,
    *,
    workspace_id: str | None = None,
    config: AgentConfig | None = None,
) -> str | None:
    """Build a safe http(s) deep link to a Langfuse trace when Langfuse is enabled."""
    if not isinstance(langfuse_trace_id, str):
        return None
    trace_id = langfuse_trace_id.strip()
    if not is_valid_langfuse_trace_id(trace_id):
        return None
    cfg = config if config is not None else _load_langfuse_config(workspace_id)
    if cfg is None or not cfg.langfuse_enabled:
        return None
    host = (cfg.langfuse_host or "").strip()
    if not host:
        return None
    parsed = urlsplit(host)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
        return None
    base_url = f"{parsed.scheme}://{parsed.netloc}{parsed.path.rstrip('/')}"
    safe_trace_id = quote(trace_id, safe="")
    project_id = (cfg.langfuse_project_id or "").strip() if isinstance(cfg.langfuse_project_id, str) else ""
    if project_id:
        safe_project_id = quote(project_id, safe="")
        return f"{base_url}/project/{safe_project_id}/traces/{safe_trace_id}"
    return f"{base_url}/trace/{safe_trace_id}"


def _resolve_langfuse_trace_id(run_id: str, records: list[dict[str, Any]]) -> str:
    for rec in records:
        raw = rec.get("langfuse_trace_id")
        if isinstance(raw, str):
            candidate = raw.strip()
            if is_valid_langfuse_trace_id(candidate):
                return candidate
    return run_id_to_langfuse_trace_id(run_id)


def _kind(rec: dict[str, Any]) -> str:
    node = rec.get("node")
    if node == "workflow":
        return "workflow"
    if node == "review_decision":
        return "review_decision"
    if node == "channel_send":
        return "channel_send"
    if node == "uc03":
        return "uc03"
    return "callback"


def _merge_callback_records(existing: dict[str, Any], incoming: dict[str, Any]) -> dict[str, Any]:
    merged: dict[str, Any] = dict(existing)
    for field in _CALLBACK_LIST_FIELDS:
        combined: list[Any] = []
        if isinstance(existing.get(field), list):
            combined.extend(existing[field])
        if isinstance(incoming.get(field), list):
            combined.extend(incoming[field])
        if combined or field in existing or field in incoming:
            merged[field] = combined

    for field in _CALLBACK_PRESERVE_FIELDS:
        if merged.get(field) is None and incoming.get(field) is not None:
            merged[field] = incoming[field]

    for key, value in incoming.items():
        if key in _CALLBACK_LIST_FIELDS or key in _CALLBACK_PRESERVE_FIELDS or key == "node":
            continue
        if value is not None:
            merged[key] = value
    return merged


def _by_kind(records: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for rec in records:
        kind = _kind(rec)
        if kind == "callback" and kind in out:
            out[kind] = _merge_callback_records(out[kind], rec)
        elif kind == "callback":
            out[kind] = dict(rec)
        else:
            out[kind] = rec  # last line of each non-callback kind wins
    return out


def _callback_record(kinds: dict[str, dict[str, Any]]) -> dict[str, Any]:
    return kinds.get("callback") or kinds.get("uc03") or {}


def _is_standalone_uc03(kinds: dict[str, dict[str, Any]]) -> bool:
    if "workflow" in kinds:
        return False
    if "uc03" in kinds:
        return True
    cb = kinds.get("callback")
    if not cb:
        return False
    # Legacy node-less standalone records (written before node="callback") represent UC-03 runs.
    if cb.get("node") is None:
        return True
    return any(
        bool(cb.get(field)) for field in ("tool_calls", "ticket_branch", "money_guard", "confirmations", "fast_path")
    )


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
    standalone_uc03 = _is_standalone_uc03(kinds)
    handler = wf.get("handler") or ("uc03" if standalone_uc03 else "")
    nodes = {n.get("node") for n in wf.get("nodes") or [] if isinstance(n, dict)}
    found: list[str] = []
    if (wf.get("intent") or {}).get("primary_intent") or "classify" in nodes:
        found.append("UC-01")
    if handler == "uc02" or wf.get("retrieval"):
        found.append("UC-02")
    if handler == "uc03" or standalone_uc03:
        found.append("UC-03")
    tool_names = {c.get("tool_name") for c in _tool_calls(records)}
    if tool_names & TICKET_TOOLS or any(r.get("ticket_branch") for r in records):
        found.append("UC-04")
    if (wf.get("memory") or {}).get("history_turns") or any(r.get("compaction") for r in records):
        found.append("UC-06")
    if wf.get("uc08_review"):
        found.append("UC-08")
    return found


def _embedding_totals(records: list[dict[str, Any]]) -> tuple[int, int, float, list[str]]:
    """Aggregate prompt tokens, total tokens, estimated cost, and unpriced models from embedding_calls."""
    emb_prompt = 0
    emb_total = 0
    emb_cost = 0.0
    unpriced: list[str] = []
    for rec in records:
        for call in rec.get("embedding_calls") or []:
            if not isinstance(call, dict):
                continue
            p = int(call.get("prompt_tokens") or 0)
            t = int(call.get("total_tokens") or p)
            emb_prompt += p
            emb_total += t
            emb_cost += float(call.get("estimated_cost_usd") or 0.0)
            if call.get("unpriced_model"):
                model_name = str(call.get("model_name") or "").strip()
                if model_name and model_name not in unpriced:
                    unpriced.append(model_name)
    return emb_prompt, emb_total, emb_cost, unpriced


def _tokens(records: list[dict[str, Any]]) -> dict[str, Any]:
    sources: list[dict[str, Any]] = []
    entries_by_bucket: dict[str, list[dict[str, Any]]] = defaultdict(list)
    unpriced_models: list[str] = []

    for rec in records:
        usage = rec.get("token_usage")
        if not isinstance(usage, dict):
            continue
        t = int(usage.get("total_tokens") or 0)
        p = int(usage.get("prompt_tokens") or 0)
        c = int(usage.get("completion_tokens") or 0)
        usd = float(usage.get("estimated_cost_usd") or 0.0)
        emb_t = int(usage.get("embedding_tokens") or 0)
        emb_p = int(usage.get("embedding_prompt_tokens") or emb_t)
        emb_usd = float(usage.get("embedding_cost_usd") or 0.0)
        for model_name in usage.get("unpriced_models") or []:
            m = str(model_name).strip()
            if m and m not in unpriced_models:
                unpriced_models.append(m)

        kind = _kind(rec)
        phase = rec.get("phase")
        if kind == "workflow":
            source_label = "Workflow (UC-01, UC-02, UC-08)"
            bucket = "workflow"
        elif kind == "review_decision":
            source_label = "Staff review"
            bucket = "review_decision"
        elif kind == "callback" and phase == "review_resume":
            source_label = "Callback tracer (review_resume)"
            bucket = "callback_resume"
        elif kind == "callback":
            source_label = "Callback tracer"
            bucket = "callback_turn"
        else:
            source_label = "UC-03 agent + tool"
            bucket = "callback_turn"

        entry = {
            "source": source_label,
            "total_tokens": t,
            "prompt_tokens": p,
            "completion_tokens": c,
            "estimated_cost_usd": round(usd, 6),
            "llm_calls": usage.get("llm_calls"),
            "_embedding_tokens": emb_t,
            "_embedding_prompt_tokens": emb_p,
            "_embedding_cost_usd": emb_usd,
        }
        sources.append(
            {
                "source": source_label,
                "total_tokens": t,
                "prompt_tokens": p,
                "completion_tokens": c,
                "estimated_cost_usd": round(usd, 6),
                "llm_calls": usage.get("llm_calls"),
            }
        )
        entries_by_bucket[bucket].append(entry)

    # Deduplicate overlapping workflow (workflow_v2) and turn callback/uc03 (tracer_v1)
    # token records for the same run_id instead of summing them twice.
    selected: list[dict[str, Any]] = []
    wf_entries = entries_by_bucket.get("workflow", [])
    turn_cb_entries = entries_by_bucket.get("callback_turn", [])
    if wf_entries and turn_cb_entries:
        wf_best = max(wf_entries, key=lambda e: e["total_tokens"])
        cb_best = max(turn_cb_entries, key=lambda e: e["total_tokens"])
        selected.append(wf_best if wf_best["total_tokens"] >= cb_best["total_tokens"] else cb_best)
    else:
        if wf_entries:
            selected.append(max(wf_entries, key=lambda e: e["total_tokens"]))
        if turn_cb_entries:
            selected.append(max(turn_cb_entries, key=lambda e: e["total_tokens"]))

    # Deduplicate overlapping review_decision and review_resume callback token records.
    rev_entries = entries_by_bucket.get("review_decision", [])
    resume_cb_entries = entries_by_bucket.get("callback_resume", [])
    if rev_entries and resume_cb_entries:
        rev_best = max(rev_entries, key=lambda e: e["total_tokens"])
        res_best = max(resume_cb_entries, key=lambda e: e["total_tokens"])
        selected.append(rev_best if rev_best["total_tokens"] >= res_best["total_tokens"] else res_best)
    else:
        if rev_entries:
            selected.extend(rev_entries)
        if resume_cb_entries:
            selected.extend(resume_cb_entries)

    for bucket, bucket_entries in entries_by_bucket.items():
        if bucket not in ("workflow", "callback_turn", "review_decision", "callback_resume"):
            selected.extend(bucket_entries)

    total = sum(e["total_tokens"] for e in selected)
    prompt = sum(e["prompt_tokens"] for e in selected)
    completion = sum(e["completion_tokens"] for e in selected)
    cost = sum(float(e["estimated_cost_usd"]) for e in selected)

    # Ensure embedding tokens/cost from embedding_calls are always included without double-counting.
    selected_emb_tokens = sum(int(e.get("_embedding_tokens") or 0) for e in selected)
    selected_emb_cost = sum(float(e.get("_embedding_cost_usd") or 0.0) for e in selected)
    emb_prompt, emb_total, emb_cost, emb_unpriced = _embedding_totals(records)
    for model_name in emb_unpriced:
        if model_name not in unpriced_models:
            unpriced_models.append(model_name)

    if emb_total > selected_emb_tokens:
        delta_total = emb_total - selected_emb_tokens
        delta_prompt = max(0, emb_prompt - sum(int(e.get("_embedding_prompt_tokens") or 0) for e in selected))
        delta_cost = max(0.0, emb_cost - selected_emb_cost)
        total += delta_total
        prompt += delta_prompt
        cost += delta_cost

    result: dict[str, Any] = {
        "total_tokens": total,
        "prompt_tokens": prompt,
        "completion_tokens": completion,
        "estimated_cost_usd": round(cost, 6),
        "sources": sources,
    }
    if emb_total > 0 or emb_cost > 0.0:
        result["embedding_tokens"] = emb_total
        result["embedding_cost_usd"] = round(emb_cost, 6)
    if unpriced_models:
        result["has_unpriced_model"] = True
        result["unpriced_models"] = unpriced_models
    return result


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
OK_TOOL_STATUSES = frozenset({"ok", "done", "sent", "confirmation_required", "pending_approval"})


def _tool_result_status(call: dict[str, Any]) -> str | None:
    output = call.get("output")
    return str(output.get("status")) if isinstance(output, dict) and output.get("status") else None


def _has_missing_intent(records: list[dict[str, Any]]) -> bool:
    kinds = _by_kind(records)
    wf = kinds.get("workflow")
    if wf is not None:
        if "intent" in wf or any(isinstance(n, dict) and n.get("node") == "classify" for n in wf.get("nodes") or []):
            return not bool((wf.get("intent") or {}).get("primary_intent"))
        return False
    cb = _callback_record(kinds)
    if cb and "intent_classification" in cb:
        return not bool((cb.get("intent_classification") or {}).get("primary_intent"))
    return False


def _has_retrieval_llm_error(records: list[dict[str, Any]]) -> bool:
    return any(
        isinstance(r.get("retrieval"), dict) and r["retrieval"].get("reason") in ("llm_error", "agent_error")
        for r in records
    ) or any(bool(r.get("llm_errors")) for r in records)


def _has_money_guard_replacement(records: list[dict[str, Any]]) -> bool:
    return any(isinstance(r.get("money_guard"), dict) and bool(r["money_guard"].get("reply_replaced")) for r in records)


def _has_api_unavailable(calls: list[dict[str, Any]]) -> bool:
    return any(_tool_result_status(c) == "api_unavailable" for c in calls)


def flags(records: list[dict[str, Any]], review: dict[str, Any] | None = None) -> list[str]:
    """Things worth a highlight in the Portal list and detail (warnings and degraded/error signals).

    staff_review     the turn was sent to staff for review
    uc08_blocked     the UC-08 reviewer did not approve: the safe fallback reply was sent
    uc08_revised     the UC-08 reviewer rewrote the draft before sending
    no_info          the knowledge base had no answer
    tool_failed      a tool call errored or returned a non-success status (not_found, api_unavailable...)
    retried          the Business API or the UC-02 answer step had to be tried again
    flagged          the run was flagged (e.g. ungrounded UC-03 facts)
    llm_error        retrieval or LLM invocation failed with an error
    missing_intent   intent classification produced no primary_intent
    api_unavailable  a business API tool call returned api_unavailable
    money_guard      the reply promised money/perks and was replaced by money_guard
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
    if any(r.get("status") == TraceStatus.FLAGGED.value for r in records):
        out.append("flagged")
    if _has_retrieval_llm_error(records):
        out.append("llm_error")
    if _has_missing_intent(records):
        out.append("missing_intent")
    if _has_api_unavailable(calls):
        out.append("api_unavailable")
    if _has_money_guard_replacement(records):
        out.append("money_guard")
    return out


def _status(records: list[dict[str, Any]], review: dict[str, Any]) -> str:
    calls = _tool_calls(records)
    if (
        any(r.get("status") == TraceStatus.ERROR.value or r.get("error") for r in records)
        or _has_retrieval_llm_error(records)
        or any(c.get("status") == "error" for c in calls)
        or _has_api_unavailable(calls)
    ):
        return TraceStatus.ERROR.value
    if any(r.get("status") == TraceStatus.FLAGGED.value for r in records):
        return TraceStatus.FLAGGED.value
    if (
        any(r.get("status") == TraceStatus.DEGRADED.value for r in records)
        or _has_missing_intent(records)
        or _has_money_guard_replacement(records)
        or any(r.get("workspace_unavailable") for r in records)
    ):
        return TraceStatus.DEGRADED.value
    if review.get("staff_status") == "pending" or any(
        r.get("status") == TraceStatus.PENDING_REVIEW.value for r in records
    ):
        return TraceStatus.PENDING_REVIEW.value
    return TraceStatus.SUCCESS.value


def summarize(
    run_id: str,
    records: list[dict[str, Any]],
    *,
    workspace_id: str | None = None,
    langfuse_config: AgentConfig | None = None,
) -> dict[str, Any]:
    kinds = _by_kind(records)
    wf = kinds.get("workflow", {})
    cb = _callback_record(kinds)
    standalone_uc03 = _is_standalone_uc03(kinds)
    first = records[0]
    review = _review(records)
    tokens = _tokens(records)
    intent = (wf.get("intent") or {}).get("primary_intent") or (
        (cb.get("intent_classification") or {}).get("primary_intent") if not wf else None
    )
    conversation_id = str(first.get("conversation_id") or "")
    deliveries = _deliveries(records)
    langfuse_trace_id = _resolve_langfuse_trace_id(run_id, records)
    resolved_ws = workspace_id or (str(first.get("workspace_id")) if first.get("workspace_id") else None)
    langfuse_url = build_langfuse_trace_url(
        langfuse_trace_id,
        workspace_id=resolved_ws,
        config=langfuse_config,
    )
    return {
        "run_id": run_id,
        "langfuse_trace_id": langfuse_trace_id,
        "langfuse_url": langfuse_url,
        "conversation_id": conversation_id,
        "channel": str(conversation_channel(conversation_id)),
        # Messenger only: did the last answer of the run reach the customer (sent / blocked / failed).
        "delivery": deliveries[-1].get("status") if deliveries else None,
        "timestamp": min(str(r.get("timestamp") or "") for r in records),
        "handler": wf.get("handler")
        or ("uc03" if standalone_uc03 else (kinds.get("review_decision") or {}).get("handler", "")),
        "use_cases": use_cases(records),
        "intent": intent,
        "status": _status(records, review),
        "latency_ms": wf.get("total_latency_ms") or cb.get("total_latency_ms"),
        "total_tokens": tokens["total_tokens"],
        "estimated_cost_usd": tokens["estimated_cost_usd"],
        "tool_calls_count": len(_tool_calls(records)),
        "uc08_verdict": review["uc08_verdict"],
        "staff_review": review["staff_status"],
        "flags": flags(records, review),
        "input_preview": _preview(wf.get("input_message") or cb.get("input_message")),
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
    if load_records is _DEFAULT_LOAD_RECORDS:
        return query_runs(
            workspace_id,
            _workspace_dir(workspace_id),
            conversation_id=conversation_id,
            use_case=use_case,
            query=query,
            limit=limit,
        )
    runs = group_runs(load_records(workspace_id))
    lf_cfg = _load_langfuse_config(workspace_id)
    summaries = [
        summarize(run_id, recs, workspace_id=workspace_id, langfuse_config=lf_cfg) for run_id, recs in runs.items()
    ]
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
            or q in (s.get("langfuse_trace_id") or "").lower()
            or q in s["conversation_id"].lower()
            or q in (s["input_preview"] or "").lower()
            or q in (s["intent"] or "").lower()
        ]
    total = len(summaries)
    summaries = summaries[:limit]
    return {"workspace_id": workspace_id, "total": total, "runs": summaries}


def _nodes(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    has_workflow = any(_kind(rec) == "workflow" for rec in records)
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
        elif not has_workflow:
            for n in rec.get("nodes_executed") or []:
                if isinstance(n, dict):
                    out.append({**n, "scope": "uc03"})
    return out


def run_detail(workspace_id: str, run_id: str) -> dict[str, Any] | None:
    if load_records is _DEFAULT_LOAD_RECORDS:
        records = query_run_records(workspace_id, _workspace_dir(workspace_id), run_id)
    else:
        records = group_runs(load_records(workspace_id)).get(run_id)
    if not records:
        return None
    kinds = _by_kind(records)
    wf = kinds.get("workflow", {})
    cb = _callback_record(kinds)
    classification = wf.get("intent") or cb.get("intent_classification") or None
    summary = summarize(run_id, records, workspace_id=workspace_id)
    return {
        "summary": summary,
        "langfuse_trace_id": summary["langfuse_trace_id"],
        "langfuse_url": summary["langfuse_url"],
        "workspace_id": workspace_id,
        "nodes": _nodes(records),
        # Branch taken at each fork of the turn graph and why (classify -> uc02/uc03..., check_review -> ...)
        "routing": [r for rec in records for r in rec.get("routing") or [] if isinstance(r, dict)],
        "classification": classification,
        "retrieval": wf.get("retrieval") or cb.get("retrieval"),
        "tool_calls": _tool_calls(records),
        "skills": wf.get("skills") or [],
        "reviewer": wf.get("uc08_review"),
        "review": _review(records),
        "tokens": _tokens(records),
        "memory": wf.get("memory"),
        "compaction": wf.get("compaction") or cb.get("compaction"),
        "ticket_branch": cb.get("ticket_branch") or [],
        "money_guard": cb.get("money_guard"),
        "confirmations": cb.get("confirmations") or [],
        "embedding_calls": cb.get("embedding_calls") or [],
        "llm_errors": cb.get("llm_errors") or [],
        "llm_calls": cb.get("llm_calls") or [],
        "fast_path": wf.get("fast_path") or cb.get("fast_path"),
        "deliveries": _deliveries(records),
        "errors": [str(r.get("error")) for r in records if r.get("error")],
        "input_message": wf.get("input_message") or cb.get("input_message"),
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


def dashboard(
    workspace_id: str,
    days: int,
    tickets: list[Any] | None = None,
    *,
    ticket_counts: dict[str, Any] | None = None,
) -> dict[str, Any]:
    since = (datetime.now(UTC) - timedelta(days=days)).isoformat()
    if ticket_counts is not None:
        tickets_block = {
            "total": int(ticket_counts.get("total", 0)),
            "by_status": dict(ticket_counts.get("by_status", {})),
            "by_priority": dict(ticket_counts.get("by_priority", {})),
        }
    else:
        ticket_list = tickets or []
        ticket_status = Counter(_enum_value(getattr(t, "status", "")) for t in ticket_list)
        ticket_priority = Counter(_enum_value(getattr(t, "priority", "")) for t in ticket_list)
        tickets_block = {
            "total": len(ticket_list),
            "by_status": dict(ticket_status),
            "by_priority": dict(ticket_priority),
        }

    if load_records is _DEFAULT_LOAD_RECORDS:
        agg = query_dashboard_aggregates(workspace_id, _workspace_dir(workspace_id), days=days, since=since)
        return {
            "workspace_id": workspace_id,
            "days": days,
            "totals": agg["totals"],
            "by_status": agg["by_status"],
            "by_flag": agg["by_flag"],
            "by_handler": agg["by_handler"],
            "by_use_case": agg["by_use_case"],
            "by_intent": agg["by_intent"],
            "by_channel": agg["by_channel"],
            "uc08_verdicts": agg["uc08_verdicts"],
            "staff_reviews": agg["staff_reviews"],
            "tickets": tickets_block,
            "series": agg["series"],
        }

    grouped = group_runs(load_records(workspace_id))
    recent_pairs = [(summarize(r, recs), recs) for r, recs in grouped.items()]
    recent_pairs = [(s, recs) for s, recs in recent_pairs if s["timestamp"] >= since]
    recent = [s for s, _ in recent_pairs]

    latencies = [float(s["latency_ms"]) for s in recent if isinstance(s["latency_ms"], int | float)]
    p95_val = _p95(latencies)
    tokens = [s["total_tokens"] for s in recent]
    cost = sum(s["estimated_cost_usd"] for s in recent)
    api_unavailable_tool_calls = sum(
        1 for _, recs in recent_pairs for c in _tool_calls(recs) if _tool_result_status(c) == "api_unavailable"
    )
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

    by_status = Counter(s["status"] for s in recent)
    by_flag = Counter(f for s in recent for f in s["flags"])
    return {
        "workspace_id": workspace_id,
        "days": days,
        "totals": {
            "runs": len(recent),
            "conversations": len({s["conversation_id"] for s in recent}),
            "avg_latency_ms": round(sum(latencies) / len(latencies)) if latencies else None,
            "p95_latency_ms": round(p95_val) if p95_val is not None else None,
            "total_tokens": sum(tokens),
            "avg_tokens_per_run": round(sum(tokens) / len(tokens)) if tokens else None,
            "estimated_cost_usd": round(cost, 6),
            "errors": by_status.get(TraceStatus.ERROR.value, 0),
            "flagged": by_status.get(TraceStatus.FLAGGED.value, 0),
            "degraded": by_status.get(TraceStatus.DEGRADED.value, 0),
            "pending_reviews": by_status.get(TraceStatus.PENDING_REVIEW.value, 0),
            "api_unavailable_tool_calls": api_unavailable_tool_calls,
        },
        "by_status": dict(by_status),
        "by_flag": dict(by_flag),
        "by_handler": dict(Counter(s["handler"] or "khác" for s in recent)),
        "by_use_case": dict(Counter(uc for s in recent for uc in s["use_cases"])),
        "by_intent": dict(Counter(s["intent"] for s in recent if s["intent"]).most_common(8)),
        "by_channel": dict(Counter(s["channel"] for s in recent)),
        "uc08_verdicts": dict(Counter(s["uc08_verdict"] for s in recent if s["uc08_verdict"])),
        "staff_reviews": dict(Counter(s["staff_review"] for s in recent if s["staff_review"])),
        "tickets": tickets_block,
        "series": series,
    }
