"""CLI utility to view and monitor agent execution traces in real time."""

import argparse
import json
import sqlite3
import sys
import time
from pathlib import Path

# Fix Windows console UTF-8 output
if sys.platform == "win32":
    sys.stdout.reconfigure(encoding="utf-8")


HANDLER_LABEL = {
    "uc01": "UC-01 (trả lời trực tiếp: chặn injection / phân loại thất bại)",
    "uc02": "UC-02 (FAQ / chính sách, RAG có trích dẫn)",
    "uc03": "UC-03 + UC-04 (tool tra cứu / lịch / ticket)",
    "staff_review": "Nhân viên duyệt",
}


def format_workflow(trace: dict) -> list[str]:
    """Trace line of the main workflow (agents/orchestrator): handling branch, UC-01 result, review status."""
    out = []
    handler = trace.get("handler") or ""
    out.append(f"🧭 Workflow:    {HANDLER_LABEL.get(handler, handler)}")
    intent = trace.get("intent") or {}
    if intent:
        out.append(
            f"🧠 UC-01:       intent={intent.get('primary_intent')} route={intent.get('route')}"
            f" sentiment={intent.get('sentiment')} confidence={intent.get('confidence')}"
        )
        if intent.get("intents") and len(intent["intents"]) > 1:
            out.append(f"               intents={intent['intents']}")
        if intent.get("entities"):
            out.append(f"               entities={json.dumps(intent['entities'], ensure_ascii=False)}")
        if intent.get("missing_fields"):
            out.append(f"               missing_fields={intent['missing_fields']}")
    compaction = trace.get("compaction") or {}
    if compaction.get("compacted"):
        out.append(
            f"🗜️  UC-06 nén context ở lượt {compaction.get('turn')}: "
            f"{compaction.get('messages_before')} -> {compaction.get('messages_after')} tin nhắn"
        )
        for line in (compaction.get("summary") or "").splitlines():
            if line.strip():
                out.append(f"               {line}")
    elif compaction.get("rejected"):
        out.append(f"🗜️  UC-06 nén context BỊ TỪ CHỐI (giữ nguyên lịch sử): {compaction['rejected']}")
    review = trace.get("review") or {}
    if review.get("status"):
        reason = f" — {review.get('reason')}" if review.get("reason") else ""
        out.append(f"✋ Staff review: {review['status']} ({review.get('review_id')}){reason}")
    return out


def format_trace(trace: dict) -> str:
    lines = []
    lines.append("=" * 70)
    lines.append(f"⏱  Run ID:      {trace.get('run_id')}")
    lines.append(f"🏢 Workspace:   {trace.get('workspace_id')}")
    lines.append(f"💬 Session ID:  {trace.get('conversation_id')}")
    lines.append(f"📅 Timestamp:   {trace.get('timestamp')}")
    lines.append(f"⚡ Latency:     {trace.get('total_latency_ms')} ms")

    tokens = trace.get("token_usage")
    if tokens:
        cost = tokens.get("estimated_cost_usd", 0)
        lines.append(
            f"💰 Tokens:      {tokens.get('total_tokens', 0)} total "
            f"({tokens.get('prompt_tokens', 0)} prompt + {tokens.get('completion_tokens', 0)} completion) "
            f"~ ${cost:.6f}"
        )
    lines.append("-" * 70)
    node = trace.get("node")
    if trace.get("input_message"):
        lines.append(f"👤 Customer:    {trace.get('input_message', '')}")
    if node in ("workflow", "review_decision"):
        lines.extend(format_workflow(trace))

    tool_calls = trace.get("tool_calls", [])
    if node == "review_decision":
        pass
    elif node == "workflow" and trace.get("handler") == "uc03":
        lines.append(
            f"🛠  Tool Calls:   {trace.get('tool_calls_count', 0)} (chi tiết ở trace UC-03 cùng Run ID ngay trên)"
        )
    elif node == "workflow" and not tool_calls:
        pass
    elif tool_calls:
        lines.append(f"🛠  Tool Calls ({len(tool_calls)}):")
        for i, tc in enumerate(tool_calls, 1):
            name = tc.get("tool_name", "unknown")
            latency = tc.get("latency_ms", 0)
            status = tc.get("status", "ok")
            lines.append(f"   [{i}] {name} ({status}, {latency} ms)")
            lines.append(f"       Args:   {json.dumps(tc.get('arguments', {}), ensure_ascii=False)}")
            out = tc.get("output", {})
            out_str = json.dumps(out, ensure_ascii=False)
            if len(out_str) > 200:
                out_str = out_str[:197] + "..."
            lines.append(f"       Result: {out_str}")
    else:
        lines.append("🛠  Tool Calls:   None (Direct LLM or Knowledge Answer)")

    confirmations = trace.get("confirmations", [])
    if confirmations:
        lines.append(f"✋ Confirmations ({len(confirmations)}):")
        for c in confirmations:
            lines.append(
                f"   - {c.get('event')}: {c.get('tool_name')} [{c.get('status')}] "
                f"action={c.get('action_id')} customer={c.get('customer_message')!r}"
            )

    retrieval = trace.get("retrieval")
    if retrieval:
        docs = retrieval.get("documents", [])
        lines.append(f"📚 RAG Retrieval: {len(docs)} documents found")
        for doc in docs:
            lines.append(f"   - [{doc.get('doc_id')}] {doc.get('title')} (score: {doc.get('score')})")
        if retrieval.get("no_info"):
            lines.append(f"   => Không trả lời từ kho: {retrieval.get('reason')}")
        for i, c in enumerate(retrieval.get("citations") or [], 1):
            where = " · ".join(x for x in (c.get("title") or c.get("doc_id"), c.get("section")) if x)
            lines.append(f'   📎 Nguồn [{i}] {where}: "{(c.get("quote") or "")[:120]}"')
        if retrieval.get("flagged_injection"):
            lines.append(f"   ⚠ Đoạn chỉ dẫn ẩn bị loại khỏi ngữ cảnh: {retrieval.get('flagged_injection')}")

    if trace.get("final_response"):
        lines.append(f"🤖 Reply:       {trace['final_response']}")

    lines.append("=" * 70)
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description="View BizCare agent execution traces")
    parser.add_argument(
        "--workspace",
        "-w",
        default="moc-mien-florist",
        help="Workspace ID (default: moc-mien-florist)",
    )
    parser.add_argument(
        "--follow",
        "-f",
        action="store_true",
        help="Continuously monitor and stream new traces (tail -f)",
    )
    parser.add_argument(
        "--last",
        "-n",
        type=int,
        default=1,
        help="Number of latest traces to display (default: 1)",
    )
    args = parser.parse_args()

    repo_root = Path(__file__).resolve().parent.parent
    ws_dir = repo_root / "traces" / args.workspace
    db_file = ws_dir / "trace_index.db"
    trace_file = ws_dir / "trace.jsonl"

    def _read_lines() -> list[str]:
        if db_file.exists():
            with sqlite3.connect(str(db_file)) as conn:
                rows = conn.execute("SELECT record_json FROM trace_records ORDER BY seq ASC").fetchall()
                return [str(row[0]).strip() for row in rows if row and str(row[0]).strip()]
        if trace_file.exists():
            with open(trace_file, encoding="utf-8") as f:
                return [line.strip() for line in f if line.strip()]
        return []

    if not db_file.exists() and not trace_file.exists():
        print(f"❌ Trace store not found at: {db_file} (or legacy {trace_file})")
        return

    lines = _read_lines()
    if not lines:
        print(f"ℹ️ Trace store is currently empty in: {ws_dir}")
        return

    show_lines = lines[-args.last :]
    for line in show_lines:
        try:
            data = json.loads(line)
            print(format_trace(data))
        except (json.JSONDecodeError, ValueError) as err:
            print(f"Error parsing line: {err}")

    if args.follow:
        print(f"\n👀 Listening for new traces in {args.workspace}... (Press Ctrl+C to stop)")
        last_count = len(lines)
        try:
            while True:
                time.sleep(1)
                current_lines = _read_lines()
                if len(current_lines) > last_count:
                    new_lines = current_lines[last_count:]
                    for line in new_lines:
                        try:
                            data = json.loads(line)
                            print(format_trace(data))
                        except (json.JSONDecodeError, ValueError) as err:
                            print(f"Error parsing line: {err}")
                    last_count = len(current_lines)
        except KeyboardInterrupt:
            print("\nStopped monitoring.")


if __name__ == "__main__":
    main()
