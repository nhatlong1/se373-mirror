"use client";

import React, { useCallback, useEffect, useMemo, useState } from "react";
import { Button } from "@/components/ui/Button";
import { portalConfigService } from "@/services/portalConfigService";
import {
  TraceListResponse,
  TraceRunDetail as Detail,
  TraceRunSummary,
} from "@/types/portalConfig";
import { TraceRunDetail } from "./TraceRunDetail";
import { LoadingRow, Notice, Panel, StatusPill, inputClass } from "./shared";

const USE_CASES = ["UC-01", "UC-02", "UC-03", "UC-04", "UC-06", "UC-08"];

function localDate(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso.slice(0, 10);
  return d.toLocaleDateString("vi-VN", { weekday: "short", day: "2-digit", month: "2-digit", year: "numeric" });
}

function localTime(iso: string): string {
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? "" : d.toLocaleTimeString("vi-VN", { hour: "2-digit", minute: "2-digit", second: "2-digit" });
}

export interface TraceExplorerClient {
  listTraces: (
    workspaceId: string,
    params: { conversationId?: string; useCase?: string; q?: string }
  ) => Promise<TraceListResponse>;
  getTrace: (workspaceId: string, runId: string) => Promise<Detail>;
}

interface TraceExplorerPanelProps {
  workspaceId: string;
  client?: TraceExplorerClient;
  code?: string;
  title?: string;
  description?: string;
  initialConversation?: string | null;
}

/** S11/I5: runs of this workspace only, grouped by day then conversation; the backend refuses other workspaces (403). */
export function TraceExplorerPanel({
  workspaceId,
  client = portalConfigService,
  code = "S11",
  title = "Trace explorer",
  description = "Mỗi tin nhắn của khách là một run: node, phân loại, đoạn truy xuất (doc_id + phiên bản), tool call, skill, review, token và chi phí (de_tai_03 §4.4). Chỉ hiện trace của workspace đang chọn; trace đã che PII trước khi ghi.",
  initialConversation,
}: TraceExplorerPanelProps) {
  const [runs, setRuns] = useState<TraceRunSummary[] | null>(null);
  const [total, setTotal] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [q, setQ] = useState("");
  const [query, setQuery] = useState("");
  const [useCase, setUseCase] = useState("");
  const [day, setDay] = useState("");
  const [conversation, setConversation] = useState(initialConversation ?? "");
  const [selected, setSelected] = useState<string | null>(null);
  const [detail, setDetail] = useState<Detail | null>(null);
  const [detailError, setDetailError] = useState<string | null>(null);
  const [loadingDetail, setLoadingDetail] = useState(false);

  const load = useCallback(() => {
    setError(null);
    client
      .listTraces(workspaceId, { useCase: useCase || undefined, q: query || undefined, conversationId: conversation || undefined })
      .then((res) => {
        setRuns(res.runs);
        setTotal(res.total);
      })
      .catch((e: unknown) => setError(e instanceof Error ? e.message : String(e)));
  }, [workspaceId, useCase, query, conversation, client]);

  useEffect(() => {
    setRuns(null);
    load();
  }, [load]);

  useEffect(() => {
    setConversation(initialConversation ?? "");
  }, [initialConversation]);

  useEffect(() => {
    setSelected(null);
    setDetail(null);
    setConversation("");
    setDay("");
  }, [workspaceId]);

  useEffect(() => {
    if (!selected) return;
    let cancelled = false;
    setLoadingDetail(true);
    setDetailError(null);
    setDetail(null);
    client
      .getTrace(workspaceId, selected)
      .then((d) => !cancelled && setDetail(d))
      .catch((e: unknown) => !cancelled && setDetailError(e instanceof Error ? e.message : String(e)))
      .finally(() => !cancelled && setLoadingDetail(false));
    return () => {
      cancelled = true;
    };
  }, [workspaceId, selected, client]);

  const days = useMemo(() => [...new Set((runs ?? []).map((r) => localDate(r.timestamp)))], [runs]);
  const grouped = useMemo(() => {
    const visible = (runs ?? []).filter((r) => !day || localDate(r.timestamp) === day);
    const byDay = new Map<string, Map<string, TraceRunSummary[]>>();
    for (const r of visible) {
      const d = localDate(r.timestamp);
      if (!byDay.has(d)) byDay.set(d, new Map());
      const convs = byDay.get(d)!;
      if (!convs.has(r.conversation_id)) convs.set(r.conversation_id, []);
      convs.get(r.conversation_id)!.push(r);
    }
    return byDay;
  }, [runs, day]);

  return (
    <Panel
      code={code}
      title={title}
      description={description}
      actions={
        <Button variant="ghost" size="sm" onClick={load}>
          ↻ Làm mới
        </Button>
      }
    >
      <div className="grid xl:grid-cols-[380px_1fr] gap-5">
        <div className="space-y-3 min-w-0">
          <div className="flex gap-2">
            <input
              className={inputClass}
              placeholder="Tìm run_id, hội thoại, nội dung, ý định"
              value={q}
              onChange={(e) => setQ(e.target.value)}
              onKeyDown={(e) => e.key === "Enter" && setQuery(q.trim())}
            />
            <Button variant="outline" onClick={() => setQuery(q.trim())}>
              Tìm
            </Button>
          </div>
          <div className="grid grid-cols-2 gap-2">
            <select className={inputClass} value={useCase} onChange={(e) => setUseCase(e.target.value)} aria-label="Lọc theo use case">
              <option value="">Mọi use case</option>
              {USE_CASES.map((uc) => (
                <option key={uc} value={uc}>
                  {uc}
                </option>
              ))}
            </select>
            <select className={inputClass} value={day} onChange={(e) => setDay(e.target.value)} aria-label="Lọc theo ngày">
              <option value="">Mọi ngày</option>
              {days.map((d) => (
                <option key={d} value={d}>
                  {d}
                </option>
              ))}
            </select>
          </div>
          {conversation && (
            <div className="text-xs flex items-center gap-2">
              Hội thoại <code>{conversation}</code>
              <button className="text-blue-600 hover:underline" onClick={() => setConversation("")}>
                ✕ bỏ lọc
              </button>
            </div>
          )}
          {error && <Notice kind="error">{error}</Notice>}
          {runs === null ? (
            <LoadingRow />
          ) : runs.length === 0 ? (
            <div className="text-xs text-zinc-500 py-6 text-center">Chưa có trace nào khớp.</div>
          ) : (
            <div className="max-h-[70vh] overflow-y-auto pr-1 space-y-4">
              <div className="text-[11px] text-zinc-500">
                {runs.length} / {total} run
              </div>
              {[...grouped.entries()].map(([d, convs]) => (
                <div key={d}>
                  <div className="text-[11px] font-bold uppercase tracking-wide text-zinc-500 mb-1 sticky top-0 bg-white dark:bg-zinc-900 py-1">{d}</div>
                  <div className="space-y-2">
                    {[...convs.entries()].map(([conv, items]) => (
                      <div key={conv} className="rounded-xl border border-zinc-200 dark:border-zinc-800">
                        <button
                          className="w-full text-left px-3 py-1.5 text-[11px] text-zinc-500 border-b border-zinc-100 dark:border-zinc-800 hover:text-blue-600"
                          onClick={() => setConversation(conv)}
                          title="Lọc theo hội thoại này"
                        >
                          💬 <code>{conv}</code> · {items.length} lượt · {items[0].channel}
                        </button>
                        <ul>
                          {items.map((r) => (
                            <li key={r.run_id}>
                              <button
                                onClick={() => setSelected(r.run_id)}
                                className={`w-full text-left px-3 py-2 text-xs border-b last:border-0 border-zinc-100 dark:border-zinc-800 ${
                                  selected === r.run_id ? "bg-blue-50 dark:bg-blue-950/40" : "hover:bg-zinc-50 dark:hover:bg-zinc-800/50"
                                }`}
                              >
                                <div className="flex items-center gap-2">
                                  <span className="tabular-nums text-zinc-500">{localTime(r.timestamp)}</span>
                                  {r.status !== "success" && (
                                    <StatusPill state={r.status === "error" ? "fail" : "warn"} label={r.status === "error" ? "lỗi" : "chờ duyệt"} />
                                  )}
                                  <span className="ml-auto flex gap-1">
                                    {r.use_cases.map((uc) => (
                                      <span key={uc} className="text-[9px] font-mono px-1 rounded bg-zinc-100 dark:bg-zinc-800">
                                        {uc.replace("UC-", "")}
                                      </span>
                                    ))}
                                  </span>
                                </div>
                                <div className="truncate mt-0.5">{r.input_preview || <i className="text-zinc-400">(không có nội dung)</i>}</div>
                                <div className="text-[10px] text-zinc-400 mt-0.5">
                                  {r.intent ?? r.handler} · {r.tool_calls_count} tool · {r.total_tokens} token
                                </div>
                              </button>
                            </li>
                          ))}
                        </ul>
                      </div>
                    ))}
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>

        <div className="min-w-0 rounded-2xl border border-zinc-200 dark:border-zinc-800 p-4">
          {!selected ? (
            <div className="text-xs text-zinc-500 py-16 text-center">Chọn một run bên trái để xem chi tiết.</div>
          ) : loadingDetail && !detail ? (
            <LoadingRow />
          ) : detailError ? (
            <Notice kind="error">{detailError}</Notice>
          ) : detail ? (
            <TraceRunDetail detail={detail} />
          ) : null}
        </div>
      </div>
    </Panel>
  );
}
