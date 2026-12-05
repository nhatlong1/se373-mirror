"use client";

import React, { useState } from "react";
import { AgentTraceData } from "@/types/staffTicket";
import { toolLabel, workspaceLabel } from "@/config/labels";
import { cn } from "@/utils";

interface AgentTraceViewerProps {
  trace?: AgentTraceData | null;
  runId?: string | null;
}

function Meta({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="min-w-0">
      <dt className="text-[11px] text-ink-mute">{label}</dt>
      <dd className="truncate font-mono text-[12px] text-ink-soft">{children}</dd>
    </div>
  );
}

/** What the agent did on this ticket, folded behind one quiet row until asked. */
export function AgentTraceViewer({ trace, runId }: AgentTraceViewerProps) {
  const [isOpen, setIsOpen] = useState(false);
  const traceId = trace?.run_id || runId;

  if (!trace && !runId) {
    return (
      <p className="text-[12px] text-ink-mute">Chưa có dữ liệu xử lý AI cho ticket này.</p>
    );
  }

  const panelId = `agent-trace-${traceId ?? "run"}`;

  return (
    <div className="overflow-hidden rounded-lg border border-edgeHair/80 bg-surface/50">
      <button
        type="button"
        onClick={() => setIsOpen((open) => !open)}
        aria-expanded={isOpen}
        aria-controls={panelId}
        className="flex w-full cursor-pointer items-center justify-between gap-3 px-3.5 py-2.5 text-left motion-safe:transition-colors motion-safe:duration-150 hover:bg-surface-subtle/60 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-accent/35"
      >
        <span className="flex min-w-0 items-center gap-2">
          <span className="text-[12.5px] font-medium text-ink-soft">Chi tiết xử lý AI</span>
        </span>
        <span className="flex shrink-0 items-center gap-3 text-[11px] text-ink-mute">
          {typeof trace?.latency_ms === "number" && (
            <span className="tabular-nums">{trace.latency_ms} ms</span>
          )}
          <svg
            aria-hidden="true"
            fill="none"
            viewBox="0 0 24 24"
            stroke="currentColor"
            strokeWidth={1.75}
            className={cn(
              "h-3.5 w-3.5 motion-safe:transition-transform motion-safe:duration-150",
              isOpen && "rotate-180"
            )}
          >
            <path strokeLinecap="round" strokeLinejoin="round" d="m6 9 6 6 6-6" />
          </svg>
        </span>
      </button>

      {isOpen && (
        <div
          id={panelId}
          className="space-y-4 border-t border-edgeHair/80 bg-surface px-4 py-3.5"
        >
          <dl className="grid grid-cols-2 gap-x-4 gap-y-3 sm:grid-cols-4">
            <Meta label="Doanh nghiệp">{workspaceLabel(trace?.workspace_id)}</Meta>
            <Meta label="Lượng xử lý">
              {trace?.tokens_prompt !== undefined
                ? `${trace.tokens_prompt} vào / ${trace.tokens_completion || 0} ra`
                : "—"}
            </Meta>
            <div className="min-w-0">
              <dt className="text-[11px] text-ink-mute">Bám tài liệu</dt>
              <dd className="text-[12px] text-ink-soft">
                {(trace?.ungrounded_facts_count ?? 0) === 0 ? (
                  <span className="text-accent-ink">Đủ căn cứ</span>
                ) : (
                  <span className="text-status-high">{trace?.ungrounded_facts_count} ý chưa có căn cứ</span>
                )}
              </dd>
            </div>
          </dl>

          {trace?.tools_called && trace.tools_called.length > 0 ? (
            <div>
              <h3 className="mb-2 text-[12px] font-medium text-ink-soft">
                Công cụ đã dùng ({trace.tools_called.length})
              </h3>
              <ul className="space-y-1.5">
                {trace.tools_called.map((tool, idx) => {
                  const ok = tool.result_status === "done" || tool.result_status === "ok";
                  return (
                    <li key={idx} className="rounded-md border border-edgeHair bg-surface-subtle/40 px-3 py-2">
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-[12px] font-medium text-ink" title={tool.name}>{toolLabel(tool.name)}</span>
                        <span
                          className={cn(
                            "rounded px-1.5 py-px text-[10px] font-medium",
                            ok ? "bg-accent/10 text-accent-ink" : "bg-surface-subtle text-status-neutral"
                          )}
                        >
                          {ok ? "Thành công" : "Đã chạy"}
                        </span>
                      </div>
                      {tool.arguments && (
                        <pre className="bizcare-scroll mt-1.5 overflow-x-auto whitespace-pre-wrap font-mono text-[11px] leading-relaxed text-ink-soft">
                          {JSON.stringify(tool.arguments, null, 2)}
                        </pre>
                      )}
                    </li>
                  );
                })}
              </ul>
            </div>
          ) : (
            <p className="text-[12px] italic text-ink-mute">Không có lượt gọi công cụ nào.</p>
          )}

          <details className="text-[12px] text-ink-mute">
            <summary className="cursor-pointer rounded-sm hover:text-ink-soft focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/35">
              Dữ liệu gốc (JSON)
            </summary>
            <pre className="bizcare-scroll mt-2 overflow-x-auto rounded-md border border-edgeHair bg-surface-subtle/50 p-3 font-mono text-[11px] leading-relaxed text-ink-soft">
              {JSON.stringify(trace, null, 2)}
            </pre>
          </details>
        </div>
      )}
    </div>
  );
}
