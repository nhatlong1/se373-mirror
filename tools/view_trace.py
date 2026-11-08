"""CLI utility to view and monitor agent execution traces in real time."""

import argparse
import json
import sys
import time
from pathlib import Path

# Fix Windows console UTF-8 output
if sys.platform == "win32":
    sys.stdout.reconfigure(encoding="utf-8")


def format_trace(trace: dict) -> str:
    lines = []
    lines.append("=" * 70)
    lines.append(f"⏱  Run ID:      {trace.get('run_id')}")
    lines.append(f"🏢 Workspace:   {trace.get('workspace_id')}")
    lines.append(f"💬 Session ID:  {trace.get('conversation_id')}")
    lines.append(f"📅 Timestamp:   {trace.get('timestamp')}")
    lines.append(f"⚡ Latency:     {trace.get('total_latency_ms')} ms")

    tokens = trace.get("token_usage", {})
    cost = tokens.get("estimated_cost_usd", 0)
    lines.append(
        f"💰 Tokens:      {tokens.get('total_tokens', 0)} total "
        f"({tokens.get('prompt_tokens', 0)} prompt + {tokens.get('completion_tokens', 0)} completion) ~ ${cost:.6f}"
    )
    lines.append("-" * 70)
    lines.append(f"👤 Customer:    {trace.get('input_message', '')}")

    tool_calls = trace.get("tool_calls", [])
    if tool_calls:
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
    trace_file = repo_root / "traces" / args.workspace / "trace.jsonl"

    if not trace_file.exists():
        print(f"❌ Trace file not found at: {trace_file}")
        return

    with open(trace_file, encoding="utf-8") as f:
        lines = [line.strip() for line in f if line.strip()]

    if not lines:
        print(f"ℹ️ Trace file is currently empty: {trace_file}")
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
                with open(trace_file, encoding="utf-8") as f:
                    current_lines = [item.strip() for item in f if item.strip()]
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
