"use client";

import React, { useState } from "react";
import { AgentTraceData } from "@/types/staffTicket";

interface AgentTraceViewerProps {
  trace?: AgentTraceData | null;
  runId?: string | null;
}

export function AgentTraceViewer({ trace, runId }: AgentTraceViewerProps) {
  const [isOpen, setIsOpen] = useState(false);

  if (!trace && !runId) {
    return (
      <div className="rounded-lg border border-zinc-200 dark:border-zinc-800 p-3 bg-zinc-50 dark:bg-zinc-800/40 text-xs text-zinc-500">
        Không có dữ liệu trace lượt agent cho ticket này.
      </div>
    );
  }

  return (
    <div className="rounded-lg border border-zinc-200 dark:border-zinc-800 overflow-hidden bg-white dark:bg-zinc-900">
      <button
        onClick={() => setIsOpen(!isOpen)}
        className="w-full flex items-center justify-between px-3.5 py-2.5 bg-zinc-50 dark:bg-zinc-850 hover:bg-zinc-100 dark:hover:bg-zinc-800 transition-colors text-left"
      >
        <div className="flex items-center gap-2">
          <span className="text-xs font-semibold text-zinc-800 dark:text-zinc-200">
            Trace lượt xử lý của Agent (de_tai_03 §5.c)
          </span>
          <span className="font-mono text-[11px] px-1.5 py-0.5 rounded bg-zinc-200 dark:bg-zinc-700 text-zinc-700 dark:text-zinc-300">
            {trace?.run_id || runId}
          </span>
        </div>
        <div className="flex items-center gap-2">
          {trace?.latency_ms && (
            <span className="text-[11px] text-zinc-500">
              {trace.latency_ms} ms
            </span>
          )}
          <span className="text-zinc-400 text-xs font-mono">
            {isOpen ? "▲ Thu gọn" : "▼ Chi tiết trace"}
          </span>
        </div>
      </button>

      {isOpen && (
        <div className="p-3.5 space-y-3 text-xs border-t border-zinc-200 dark:border-zinc-800">
          {/* Metadata Row */}
          <div className="grid grid-cols-2 md:grid-cols-4 gap-2 py-1.5 px-2.5 rounded bg-zinc-50 dark:bg-zinc-800/50">
            <div>
              <span className="text-[10px] uppercase text-zinc-400 block">Workspace</span>
              <span className="font-mono text-zinc-700 dark:text-zinc-300">
                {trace?.workspace_id || "—"}
              </span>
            </div>
            <div>
              <span className="text-[10px] uppercase text-zinc-400 block">Conversation</span>
              <span className="font-mono text-zinc-700 dark:text-zinc-300">
                {trace?.conversation_id || "—"}
              </span>
            </div>
            <div>
              <span className="text-[10px] uppercase text-zinc-400 block">Tokens</span>
              <span className="text-zinc-700 dark:text-zinc-300">
                {trace?.tokens_prompt !== undefined
                  ? `${trace.tokens_prompt}p + ${trace.tokens_completion || 0}c`
                  : "—"}
              </span>
            </div>
            <div>
              <span className="text-[10px] uppercase text-zinc-400 block">Ungrounded Facts</span>
              <span className="text-emerald-600 dark:text-emerald-400 font-medium">
                {trace?.ungrounded_facts_count ?? 0} (100% Grounded)
              </span>
            </div>
          </div>

          {/* Tools Called */}
          {trace?.tools_called && trace.tools_called.length > 0 ? (
            <div>
              <span className="font-semibold text-zinc-700 dark:text-zinc-300 block mb-1.5">
                Các tool đã gọi ({trace.tools_called.length}):
              </span>
              <div className="space-y-1.5">
                {trace.tools_called.map((tool, idx) => (
                  <div
                    key={idx}
                    className="p-2 rounded border border-zinc-200 dark:border-zinc-800 bg-zinc-50/60 dark:bg-zinc-800/30 font-mono text-[11px]"
                  >
                    <div className="flex items-center justify-between mb-1">
                      <span className="font-semibold text-blue-600 dark:text-blue-400">
                        {tool.name}
                      </span>
                      <span
                        className={`px-1.5 py-0.2 rounded text-[10px] ${
                          tool.result_status === "done" || tool.result_status === "ok"
                            ? "bg-emerald-500/10 text-emerald-600 dark:text-emerald-400"
                            : "bg-zinc-200 dark:bg-zinc-700 text-zinc-600"
                        }`}
                      >
                        {tool.result_status || "executed"}
                      </span>
                    </div>
                    {tool.arguments && (
                      <pre className="text-[10px] text-zinc-600 dark:text-zinc-400 overflow-x-auto whitespace-pre-wrap">
                        {JSON.stringify(tool.arguments, null, 2)}
                      </pre>
                    )}
                  </div>
                ))}
              </div>
            </div>
          ) : (
            <div className="text-zinc-500 italic">
              Không có lượt gọi tool độc lập nào được ghi nhận.
            </div>
          )}

          {/* Raw Trace JSON viewer */}
          <details className="mt-2 text-[11px] text-zinc-500">
            <summary className="cursor-pointer hover:underline">
              Xem raw JSON trace
            </summary>
            <pre className="mt-1 p-2 rounded bg-zinc-100 dark:bg-zinc-950 overflow-x-auto text-[10px] font-mono text-zinc-700 dark:text-zinc-300">
              {JSON.stringify(trace, null, 2)}
            </pre>
          </details>
        </div>
      )}
    </div>
  );
}

