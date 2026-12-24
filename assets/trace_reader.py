#!/usr/bin/env python3
"""Read one BizCare run from a workspace trace.jsonl and print a compact report.

Why this exists: a run is not one log line. The orchestrator, the UC-03 agent and
the staff review each append their own record with the same run_id. This script
groups those records and answers the questions a reviewer actually asks:

  1. Who handled the turn, and with what intent?
  2. Which nodes ran, in what order, and how slow were they?
  3. What evidence did the agent use (tools, retrieval, ticket branch)?
  4. What did the reviewer decide?
  5. What did the customer see immediately, and what was approved later?
  6. How many tokens / how much money did the run cost?

It is a teaching tool, not part of the product. Traces are already PII-masked
before they reach disk; this script never unmasks anything.

Usage:
  python assets/trace_reader.py --workspace moc-mien-florist --run run-a85bcae4d6b0
  python assets/trace_reader.py --file traces/moc-mien-florist/trace.jsonl --run run-a85bcae4d6b0
  python assets/trace_reader.py --workspace moc-mien-florist --run run-a85bcae4d6b0 --full

Only the Python standard library is used.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any


KIND_LABELS = {
    "workflow": "workflow",
    "uc03": "uc03",
    "review_decision": "staff review",
    "channel_send": "channel send",
}


def kind_of(record: dict[str, Any]) -> str:
    node = record.get("node")
    if node == "workflow":
        return "workflow"
    if node == "review_decision":
        return "review_decision"
    if node == "channel_send":
        return "channel_send"
    return "uc03"


def load_records(path: Path) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    with path.open(encoding="utf-8", errors="replace") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(record, dict):
                records.append(record)
    return records


def select_run(records: list[dict[str, Any]], run_id: str) -> list[dict[str, Any]]:
    return [record for record in records if str(record.get("run_id") or "") == run_id]


def ordered(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Sort by timestamp, but keep file order when timestamps are absent/equal."""
    indexed = enumerate(records)
    return [
        record
        for _, record in sorted(
            indexed,
            key=lambda item: (str(item[1].get("timestamp") or ""), item[0]),
        )
    ]


def shorten(value: Any, limit: int = 120) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def number(value: Any) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def fmt_ms(value: Any) -> str:
    ms = number(value)
    if ms >= 1000:
        return f"{ms / 1000:.1f}s"
    return f"{ms:.0f}ms"


def fmt_tokens(value: Any) -> str:
    return f"{int(number(value)):,}".replace(",", ".")


def fmt_money(value: Any) -> str:
    return f"${number(value):.6f}"


def first(records: list[dict[str, Any]], kind: str) -> dict[str, Any] | None:
    for record in records:
        if kind_of(record) == kind:
            return record
    return None


def all_of(records: list[dict[str, Any]], kind: str) -> list[dict[str, Any]]:
    return [record for record in records if kind_of(record) == kind]


def print_header(run_id: str, records: list[dict[str, Any]], path: Path) -> None:
    timestamps = [str(r.get("timestamp")) for r in records if r.get("timestamp")]
    counts = {kind: len(all_of(records, kind)) for kind in KIND_LABELS}
    present = ", ".join(f"{KIND_LABELS[k]} {v}" for k, v in counts.items() if v)
    print(f"Run:        {run_id}")
    print(f"Workspace:  {records[0].get('workspace_id') or '?'}")
    print(f"File:       {path}")
    print(f"Records:    {len(records)} ({present})")
    if timestamps:
        print(f"Time:       {min(timestamps)} → {max(timestamps)}")
    print()


def print_handling(records: list[dict[str, Any]]) -> None:
    workflow = first(records, "workflow") or {}
    uc03 = first(records, "uc03") or {}
    intent = workflow.get("intent") or uc03.get("intent_classification") or {}
    print("1. AI XỬ LÝ")
    print(f"   handler:  {workflow.get('handler') or 'uc03'}")
    if intent:
        bits = [
            f"intent={intent.get('primary_intent') or '?'}",
            f"confidence={intent.get('confidence')}",
            f"route={intent.get('route')}",
        ]
        if intent.get("sentiment"):
            bits.append(f"sentiment={intent['sentiment']}")
        print(f"   intent:   {', '.join(bits)}")
        entities = intent.get("entities") or {}
        if entities:
            print(f"   entities: {shorten(entities, 180)}")
    print()


def print_timeline(records: list[dict[str, Any]]) -> None:
    print("2. TIMELINE (theo timestamp)")
    for record in ordered(records):
        kind = kind_of(record)
        stamp = str(record.get("timestamp") or "?")[11:19]
        latency = record.get("total_latency_ms")
        status = record.get("status")
        if not status and kind in ("workflow", "uc03"):
            status = "error" if record.get("error") else "success"
        status = status or "-"
        print(f"   {stamp}  {KIND_LABELS[kind]:<12} {fmt_ms(latency):>7}  {status}")
        nodes = record.get("nodes") or record.get("nodes_executed") or []
        for node in nodes:
            if not isinstance(node, dict):
                continue
            print(
                f"             - {str(node.get('node') or '?'):<20}"
                f"{fmt_ms(node.get('latency_ms')):>7}  {node.get('status') or '-'}"
            )
    print()


def tool_calls(records: list[dict[str, Any]]) -> list[tuple[str, dict[str, Any]]]:
    calls: list[tuple[str, dict[str, Any]]] = []
    for record in records:
        for call in record.get("tool_calls") or []:
            if isinstance(call, dict):
                calls.append((kind_of(record), call))
    return calls


def print_evidence(records: list[dict[str, Any]]) -> None:
    print("3. BẰNG CHỨNG")
    calls = tool_calls(records)
    if calls:
        for source, call in calls:
            output = call.get("output")
            if isinstance(output, dict):
                outcome = output.get("message") or output.get("status") or "ok"
            else:
                outcome = output
            print(
                f"   tool: {str(call.get('tool_name') or '?'):<18}"
                f"{str(call.get('status') or '-'):<9}"
                f"{fmt_ms(call.get('latency_ms')):>7}  [{source}]"
            )
            print(f"         args: {shorten(call.get('arguments'), 160)}")
            print(f"         out:  {shorten(outcome, 160)}")
    else:
        print("   tools: (không có)")

    workflow = first(records, "workflow") or {}
    retrieval = workflow.get("retrieval")
    if isinstance(retrieval, dict):
        docs = retrieval.get("documents") or []
        citations = retrieval.get("citations") or []
        print(f"   retrieval: no_info={retrieval.get('no_info')} docs={len(docs)} citations={len(citations)}")
        for doc in docs[:3]:
            if isinstance(doc, dict):
                score = doc.get("score")
                score_text = f"{number(score):.3f}" if score is not None else "-"
                print(f"         - {str(doc.get('doc_id') or '?'):<40} score={score_text}")
        for citation in citations[:3]:
            if isinstance(citation, dict):
                print(f"         cite: {shorten(citation.get('title'), 90)}")

    for record in records:
        branch = record.get("ticket_branch") or []
        for event in branch:
            if isinstance(event, dict):
                print(
                    f"   ticket: {event.get('event')} {event.get('ticket_id') or ''}"
                    f" ({event.get('category') or '-'}, {event.get('priority') or '-'})"
                )
    print()


def print_review(records: list[dict[str, Any]], full: bool) -> None:
    workflow = first(records, "workflow") or {}
    review = workflow.get("uc08_review") or {}
    print("4. REVIEWER")
    if not review:
        print("   (không có UC-08 review)")
        print()
        return
    print(
        f"   verdict={review.get('final_verdict') or '?'}"
        f"  reviews={len(review.get('rounds') or [])}"
        f"  revisions={review.get('rounds_used')}"
        f"  fallback={review.get('used_fallback')}"
    )
    for round_info in review.get("rounds") or []:
        if not isinstance(round_info, dict):
            continue
        verdict = (round_info.get("review") or {}).get("verdict")
        findings = (round_info.get("review") or {}).get("findings") or []
        print(
            f"   round {round_info.get('round_index')}: {verdict or '?'}"
            f"  findings={len(findings)}"
            f"  latency={fmt_ms(round_info.get('reviewer_latency_ms'))}"
        )
        for finding in findings[:3]:
            if isinstance(finding, dict):
                print(f"      - [{finding.get('severity')}] {shorten(finding.get('message'), 140)}")
    reply = review.get("final_reply")
    if reply:
        print("   final_reply:")
        print(_block(reply, full))
    print()


def _block(text: str, full: bool, limit: int = 600) -> str:
    text = str(text).strip()
    if full or len(text) <= limit:
        return "\n".join(f"      {line}" for line in text.splitlines())
    return "\n".join(f"      {line}" for line in text[:limit].splitlines()) + "\n      …"


def print_customer_view(records: list[dict[str, Any]], full: bool) -> None:
    workflow = first(records, "workflow") or {}
    decision = first(records, "review_decision") or {}
    print("5. KHÁCH THẤY GÌ")
    immediate = workflow.get("final_response")
    if immediate:
        print("   immediate final_response:")
        print(_block(immediate, full))
    else:
        print("   immediate final_response: (không có)")

    status = (workflow.get("review") or {}).get("status")
    if status:
        print(f"   staff gate: status={status} reason={(workflow.get('review') or {}).get('reason')}")
    if decision:
        staff = decision.get("review") or {}
        print(f"   staff decision: {staff.get('status')} reason={staff.get('reason')}")
    print(f"   send_permitted: {workflow.get('send_permitted')}")
    print()


def print_tokens(records: list[dict[str, Any]]) -> None:
    print("6. TOKEN & COST")
    total = 0
    cost = 0.0
    for record in records:
        usage = record.get("token_usage")
        if not isinstance(usage, dict):
            continue
        tokens = int(number(usage.get("total_tokens")))
        usd = number(usage.get("estimated_cost_usd"))
        total += tokens
        cost += usd
        print(
            f"   {KIND_LABELS[kind_of(record)]:<12}"
            f"{fmt_tokens(tokens):>10} tokens"
            f"  {fmt_money(usd):>12}"
            f"  llm_calls={usage.get('llm_calls')}"
        )
    print(f"   {'TOTAL':<12}{fmt_tokens(total):>10} tokens  {fmt_money(cost):>12}")
    print()


def print_warnings(records: list[dict[str, Any]]) -> None:
    warnings: list[str] = []
    workflow = first(records, "workflow")
    decision = first(records, "review_decision")
    if not workflow:
        warnings.append("Không có dòng workflow: run có thể mới ghi một phần hoặc lỗi trước khi finalize.")
    if workflow:
        review_status = (workflow.get("review") or {}).get("status")
        if review_status == "pending" and not decision:
            warnings.append("Đang chờ nhân viên: khách đã thấy holding reply, chưa có review_decision.")
        if (
            workflow.get("final_response")
            and (workflow.get("uc08_review") or {}).get("final_reply")
            and workflow.get("final_response") != (workflow.get("uc08_review") or {}).get("final_reply")
        ):
            warnings.append("final_response khác final_reply: kiểm tra cổng review trước khi kết luận khách thấy gì.")
        intents = {
            str((r.get("intent") or {}).get("primary_intent"))
            for r in records
            if (r.get("intent") or {}).get("primary_intent")
        }
        intents |= {
            str((r.get("intent_classification") or {}).get("primary_intent"))
            for r in records
            if (r.get("intent_classification") or {}).get("primary_intent")
        }
        if len(intents) > 1:
            warnings.append(
                f"Nhiều intent khác nhau trong cùng run: {', '.join(sorted(intents))}; workflow line là nguồn route."
            )
    total_tokens = sum(
        int(number((r.get("token_usage") or {}).get("total_tokens")))
        for r in records
        if isinstance(r.get("token_usage"), dict)
    )
    if total_tokens == 0:
        warnings.append("Tổng token = 0: không kết luận là không có LLM; callback có thể bỏ sót usage.")
    if warnings:
        print("CẢNH BÁO")
        for warning in warnings:
            print(f"   - {warning}")
        print()


def report(path: Path, run_id: str, full: bool) -> int:
    records = select_run(load_records(path), run_id)
    if not records:
        print(f"Không tìm thấy run {run_id} trong {path}", file=sys.stderr)
        return 1
    print_header(run_id, records, path)
    print_handling(records)
    print_timeline(records)
    print_evidence(records)
    print_review(records, full)
    print_customer_view(records, full)
    print_tokens(records)
    print_warnings(records)
    return 0


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    parser = argparse.ArgumentParser(description="Đọc một run trong trace.jsonl của BizCare.")
    parser.add_argument("--workspace", help="Workspace ID, ví dụ moc-mien-florist.")
    parser.add_argument("--run", required=True, help="run_id cần đọc, ví dụ run-a85bcae4d6b0.")
    parser.add_argument("--root", default="traces", help="Thư mục gốc chứa traces (mặc định: traces).")
    parser.add_argument("--file", help="Đường dẫn trực tiếp tới trace.jsonl (thay cho --workspace/--root).")
    parser.add_argument("--full", action="store_true", help="In đầy đủ final_reply/final_response, không cắt.")
    args = parser.parse_args()

    if args.file:
        path = Path(args.file)
    elif args.workspace:
        path = Path(args.root) / args.workspace / "trace.jsonl"
    else:
        parser.error("Cần --workspace hoặc --file.")

    if not path.is_file():
        print(f"Không thấy file trace: {path}", file=sys.stderr)
        return 1
    return report(path, args.run, args.full)


if __name__ == "__main__":
    raise SystemExit(main())
