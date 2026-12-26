"use client";
import { ChevronLeft, ChevronRight, Download, MessageSquare } from "lucide-react";

import React, { useCallback, useEffect, useId, useMemo, useRef, useState } from "react";
import { Button } from "@/components/ui/Button";
import { USE_CASE_LABELS } from "@/config/labels";
import { getRunStatusMeta } from "@/config/portalLabels";
import { portalConfigService } from "@/services/portalConfigService";
import {
  ReadinessResponse,
  TraceExportParams,
  TraceExportResult,
  TraceListResponse,
  TraceRunDetail as Detail,
  TraceRunSummary,
} from "@/types/portalConfig";
import { ReadinessStatusBadge, ReadinessStatusBanner, useReadinessStatus } from "./ReadinessStatusBadge";
import { TraceRunDetail, TraceFlagBadges } from "./TraceRunDetail";
import { ErrorRetryState, LoadingRow, Notice, NoticeKind, Panel, StatusPill, formatNumber, formatUsd, inputClass } from "./shared";
import { cn } from "@/utils";

function parseTs(iso: string): number {
  const t = new Date(iso).getTime();
  return Number.isNaN(t) ? 0 : t;
}

function localDate(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso.slice(0, 10);
  return d.toLocaleDateString("vi-VN", { weekday: "short", day: "2-digit", month: "2-digit", year: "numeric" });
}

function localDateKey(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso.slice(0, 10);
  const yyyy = String(d.getFullYear()).padStart(4, "0");
  const mm = String(d.getMonth() + 1).padStart(2, "0");
  const dd = String(d.getDate()).padStart(2, "0");
  return `${yyyy}-${mm}-${dd}`;
}

function localDateToStartUtcIso(ymd: string): string | undefined {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(ymd.trim());
  if (!match) return undefined;
  const d = new Date(Number(match[1]), Number(match[2]) - 1, Number(match[3]), 0, 0, 0, 0);
  return Number.isNaN(d.getTime()) ? undefined : d.toISOString();
}

function localDateToEndUtcIso(ymd: string): string | undefined {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(ymd.trim());
  if (!match) return undefined;
  const d = new Date(Number(match[1]), Number(match[2]) - 1, Number(match[3]), 23, 59, 59, 999);
  return Number.isNaN(d.getTime()) ? undefined : d.toISOString();
}

function localTime(iso: string): string {
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? "" : d.toLocaleTimeString("vi-VN", { hour: "2-digit", minute: "2-digit", second: "2-digit" });
}

function shortTime(iso: string): string {
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? "—" : d.toLocaleTimeString("vi-VN", { hour: "2-digit", minute: "2-digit" });
}

/** 450 → "450ms", 1830 → "1.8s". */
function formatLatency(ms: number | null | undefined): string {
  if (ms === null || ms === undefined) return "—";
  if (ms < 1000) return `${Math.round(ms)}ms`;
  return `${(ms / 1000).toFixed(1)}s`;
}

/** One conversation group: its runs sorted oldest → newest, plus the aggregates shown per row. */
interface ConversationGroup {
  conversationId: string;
  runs: TraceRunSummary[]; // oldest first
  channel: TraceRunSummary["channel"];
  avgLatencyMs: number | null;
  totalTokens: number;
  totalCostUsd: number;
  latestTimestamp: string;
  preview: string;
}

function summarize(conversationId: string, items: TraceRunSummary[]): ConversationGroup {
  const runs = [...items].sort((a, b) => parseTs(a.timestamp) - parseTs(b.timestamp));
  const latencies = runs.map((r) => r.latency_ms).filter((v): v is number => v !== null && v !== undefined);
  const latest = runs[runs.length - 1];
  const first = runs[0];
  return {
    conversationId,
    runs,
    channel: latest?.channel ?? first?.channel ?? "widget",
    avgLatencyMs: latencies.length > 0 ? latencies.reduce((s, v) => s + v, 0) / latencies.length : null,
    totalTokens: runs.reduce((s, r) => s + (r.total_tokens ?? 0), 0),
    totalCostUsd: runs.reduce((s, r) => s + (r.estimated_cost_usd ?? 0), 0),
    latestTimestamp: latest?.timestamp ?? "",
    preview: (first?.input_preview || latest?.input_preview || "").trim(),
  };
}

export interface TraceExplorerClient {
  listTraces: (
    workspaceId: string,
    params: { conversationId?: string; useCase?: string; q?: string; limit?: number }
  ) => Promise<TraceListResponse>;
  getTrace: (workspaceId: string, runId: string) => Promise<Detail>;
  exportTraces?: (
    workspaceId: string,
    params?: TraceExportParams
  ) => Promise<TraceExportResult>;
  getReadiness?: () => Promise<ReadinessResponse>;
}

interface TraceExplorerPanelProps {
  workspaceId: string;
  client?: TraceExplorerClient;
  title?: string;
  description?: string;
  initialConversation?: string | null;
  initialRunId?: string | null;
}

function Chevron({ expanded }: { expanded: boolean }) {
  return (
    <ChevronRight className={cn(
        "h-3.5 w-3.5 text-ink-mute motion-safe:transition-transform motion-safe:duration-150",
        expanded && "rotate-90"
      )} strokeWidth={1.8} aria-hidden="true" />
  );
}

function ChannelPill({ channel }: { channel: TraceRunSummary["channel"] }) {
  return (
    <span className="inline-flex items-center rounded-full border border-edgeHair bg-surface-subtle px-2 py-0.5 text-[11px] font-medium text-ink-soft">
      {channel === "messenger" ? "Messenger" : "Widget"}
    </span>
  );
}

function ChatCount({ count }: { count: number }) {
  return (
    <span className="inline-flex items-center justify-end gap-1.5 tabular-nums text-ink">
      {formatNumber(count)}
      <MessageSquare className="h-3.5 w-3.5 text-status-success" strokeWidth={1.6} aria-hidden="true" />
    </span>
  );
}

function RunStatusPill({ status }: { status: TraceRunSummary["status"] }) {
  const meta = getRunStatusMeta(status);
  return <StatusPill state={meta.tone} label={meta.label} />;
}

const PAGE_SIZE_OPTIONS = [8, 15, 30] as const;
const TRACE_LIMIT_OPTIONS = [100, 300, 500, 1000] as const;
const DEFAULT_TRACE_LIMIT = 300;
const EXPORT_LIMIT_OPTIONS = [0, 1000, 5000, 10000, 50000] as const;

/** Runs of this workspace only, grouped into an expandable, paginated table by conversation. */
export function TraceExplorerPanel({
  workspaceId,
  client = portalConfigService,
  title = "Tiến trình & kết quả",
  description = "Mỗi tin nhắn của khách là một lượt trả lời. Bấm vào một hội thoại để xem từng lượt, rồi chọn một lượt để xem chi tiết. Chỉ hiện hội thoại của không gian đang chọn; nội dung đã được che thông tin cá nhân.",
  initialConversation,
  initialRunId,
}: TraceExplorerPanelProps) {
  const [runs, setRuns] = useState<TraceRunSummary[] | null>(null);
  const [total, setTotal] = useState(0);
  const [loadingList, setLoadingList] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [q, setQ] = useState("");
  const [query, setQuery] = useState("");
  const [day, setDay] = useState("");
  const [useCase, setUseCase] = useState("");
  const [limit, setLimit] = useState<number>(DEFAULT_TRACE_LIMIT);
  const [conversation, setConversation] = useState(initialConversation ?? "");
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState<number>(PAGE_SIZE_OPTIONS[0]);
  const [expandedIds, setExpandedIds] = useState<Set<string>>(() => new Set());
  const [selected, setSelected] = useState<string | null>(initialRunId ?? null);
  const [detail, setDetail] = useState<Detail | null>(null);
  const [detailError, setDetailError] = useState<string | null>(null);
  const [loadingDetail, setLoadingDetail] = useState(Boolean(initialRunId));
  const [exportOpen, setExportOpen] = useState(false);
  const [exportSince, setExportSince] = useState("");
  const [exportUntil, setExportUntil] = useState("");
  const [exportLimit, setExportLimit] = useState<number>(0);
  const [exporting, setExporting] = useState(false);
  const [exportFeedback, setExportFeedback] = useState<{ kind: NoticeKind; message: string } | null>(null);
  const exportSinceId = useId();
  const exportUntilId = useId();
  const exportLimitId = useId();
  const detailRef = useRef<HTMLDivElement | null>(null);
  const listReqRef = useRef(0);
  const detailReqRef = useRef(0);
  const exportReqRef = useRef(0);
  const [readinessReload, setReadinessReload] = useState(0);
  const fetchReadiness = useMemo(
    () => (client.getReadiness ? () => client.getReadiness!() : undefined),
    [client]
  );
  const readinessStatus = useReadinessStatus(fetchReadiness, readinessReload);

  const [prevWorkspaceId, setPrevWorkspaceId] = useState(workspaceId);
  if (prevWorkspaceId !== workspaceId) {
    setPrevWorkspaceId(workspaceId);
    setSelected(null);
    setDetail(null);
    setDetailError(null);
    setConversation("");
    setDay("");
    setUseCase("");
    setLimit(DEFAULT_TRACE_LIMIT);
    setPage(1);
    setExpandedIds(new Set());
    setExportOpen(false);
    setExportSince("");
    setExportUntil("");
    setExportLimit(0);
    setExporting(false);
    setExportFeedback(null);
  }

  const [prevInitialConversation, setPrevInitialConversation] = useState(initialConversation);
  if (prevInitialConversation !== initialConversation) {
    setPrevInitialConversation(initialConversation);
    setConversation(initialConversation ?? "");
    if (initialConversation) {
      setExpandedIds((prev) => (prev.has(initialConversation) ? prev : new Set(prev).add(initialConversation)));
    }
  }

  const [prevInitialRunId, setPrevInitialRunId] = useState(initialRunId);
  if (prevInitialRunId !== initialRunId) {
    setPrevInitialRunId(initialRunId);
    if (initialRunId) {
      setSelected(initialRunId);
    }
  }

  const filterPageKey = `${query}\0${day}\0${conversation}\0${useCase}\0${limit}\0${pageSize}`;
  const [prevFilterPageKey, setPrevFilterPageKey] = useState(filterPageKey);
  if (prevFilterPageKey !== filterPageKey) {
    setPrevFilterPageKey(filterPageKey);
    setPage(1);
  }

  const listQueryKey = `${workspaceId}\0${query}\0${conversation}\0${useCase}\0${limit}`;
  const [prevListQueryKey, setPrevListQueryKey] = useState(listQueryKey);
  if (prevListQueryKey !== listQueryKey) {
    setPrevListQueryKey(listQueryKey);
    setRuns(null);
    setError(null);
    setLoadingList(true);
  }

  const detailQueryKey = selected ? `${workspaceId}\0${selected}` : "";
  const [prevDetailQueryKey, setPrevDetailQueryKey] = useState(detailQueryKey);
  if (prevDetailQueryKey !== detailQueryKey) {
    setPrevDetailQueryKey(detailQueryKey);
    if (selected) {
      setDetail(null);
      setDetailError(null);
      setLoadingDetail(true);
    }
  }

  const fetchList = useCallback(() => {
    const reqId = ++listReqRef.current;
    client
      .listTraces(workspaceId, {
        q: query || undefined,
        conversationId: conversation || undefined,
        useCase: useCase || undefined,
        limit,
      })
      .then((res) => {
        if (reqId !== listReqRef.current) return;
        setRuns(res.runs);
        setTotal(res.total);
        setError(null);
        const visible = res.runs.filter((r) => !day || localDate(r.timestamp) === day);
        const convIds = [...new Set(visible.map((r) => r.conversation_id))];
        if (convIds.length === 1) {
          setExpandedIds(new Set([convIds[0]]));
        } else if (initialConversation && convIds.includes(initialConversation)) {
          setExpandedIds((prev) =>
            prev.has(initialConversation) ? prev : new Set(prev).add(initialConversation)
          );
        } else if (initialRunId) {
          const matched = visible.find((r) => r.run_id === initialRunId);
          if (matched) {
            setExpandedIds((prev) =>
              prev.has(matched.conversation_id) ? prev : new Set(prev).add(matched.conversation_id)
            );
          }
        }
      })
      .catch((e: unknown) => {
        if (reqId !== listReqRef.current) return;
        setError(e instanceof Error ? e.message : String(e));
      })
      .finally(() => {
        if (reqId === listReqRef.current) {
          setLoadingList(false);
        }
      });
  }, [workspaceId, query, conversation, useCase, limit, client, day, initialConversation, initialRunId]);

  const load = useCallback(() => {
    setLoadingList(true);
    setReadinessReload((x) => x + 1);
    fetchList();
  }, [fetchList]);

  useEffect(() => {
    fetchList();
    return () => {
      listReqRef.current += 1;
    };
  }, [fetchList]);

  const fetchDetail = useCallback(() => {
    if (!selected) return;
    const reqId = ++detailReqRef.current;
    client
      .getTrace(workspaceId, selected)
      .then((d) => {
        if (reqId !== detailReqRef.current) return;
        setDetail(d);
        setDetailError(null);
      })
      .catch((e: unknown) => {
        if (reqId !== detailReqRef.current) return;
        setDetailError(e instanceof Error ? e.message : String(e));
      })
      .finally(() => {
        if (reqId === detailReqRef.current) {
          setLoadingDetail(false);
        }
      });
  }, [workspaceId, selected, client]);

  const loadDetail = useCallback(() => {
    if (!selected) return;
    setLoadingDetail(true);
    fetchDetail();
  }, [selected, fetchDetail]);

  useEffect(() => {
    if (!selected) return;
    fetchDetail();
    return () => {
      detailReqRef.current += 1;
    };
  }, [selected, fetchDetail]);

  useEffect(() => {
    return () => {
      exportReqRef.current += 1;
    };
  }, [workspaceId]);

  const { days, dayKeyMap } = useMemo(() => {
    const map = new Map<string, string>();
    for (const r of runs ?? []) {
      const label = localDate(r.timestamp);
      if (!map.has(label)) {
        map.set(label, localDateKey(r.timestamp));
      }
    }
    return { days: [...map.keys()], dayKeyMap: map };
  }, [runs]);

  const conversations = useMemo<ConversationGroup[]>(() => {
    const visible = (runs ?? []).filter((r) => !day || localDate(r.timestamp) === day);
    const byConv = new Map<string, TraceRunSummary[]>();
    for (const r of visible) {
      if (!byConv.has(r.conversation_id)) byConv.set(r.conversation_id, []);
      byConv.get(r.conversation_id)!.push(r);
    }
    return [...byConv.entries()]
      .map(([id, items]) => summarize(id, items))
      .sort((a, b) => parseTs(b.latestTimestamp) - parseTs(a.latestTimestamp));
  }, [runs, day]);

  const toggleConversation = (id: string) => {
    setExpandedIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const visibleRuns = conversations.reduce((s, c) => s + c.runs.length, 0);
  const totalPages = Math.max(1, Math.ceil(conversations.length / pageSize));
  const currentPage = Math.min(page, totalPages);
  const startIdx = (currentPage - 1) * pageSize;
  const paginatedConversations = conversations.slice(startIdx, startIdx + pageSize);
  const rangeStart = conversations.length === 0 ? 0 : startIdx + 1;
  const rangeEnd = Math.min(startIdx + pageSize, conversations.length);
  const selectedInList = selected && (runs ?? []).some((r) => r.run_id === selected);

  const hasActiveFilters = Boolean(query || q.trim() || day || conversation || useCase);
  const resetFilters = () => {
    setQ("");
    setQuery("");
    setDay("");
    setUseCase("");
    setConversation("");
  };

  const handleDayChange = (nextDay: string) => {
    setDay(nextDay);
    if (nextDay) {
      const ymd = dayKeyMap.get(nextDay) ?? "";
      if (ymd) {
        setExportSince(ymd);
        setExportUntil(ymd);
        setExportFeedback(null);
      }
    }
  };

  const handleToggleExport = () => {
    setExportOpen((prev) => {
      const next = !prev;
      if (next && day && !exportSince && !exportUntil) {
        const ymd = dayKeyMap.get(day) ?? "";
        if (ymd) {
          setExportSince(ymd);
          setExportUntil(ymd);
        }
      }
      return next;
    });
  };

  const handleExport = async () => {
    setExportFeedback(null);
    if (exportSince && exportUntil && exportSince > exportUntil) {
      setExportFeedback({
        kind: "error",
        message: "Từ ngày không được sau đến ngày. Vui lòng chọn lại khoảng thời gian hợp lệ.",
      });
      return;
    }
    if (!client.exportTraces) {
      setExportFeedback({
        kind: "error",
        message: "Xuất file trace thất bại: chức năng xuất chưa được cấu hình.",
      });
      return;
    }

    const since = exportSince ? localDateToStartUtcIso(exportSince) : undefined;
    const until = exportUntil ? localDateToEndUtcIso(exportUntil) : undefined;
    const reqId = ++exportReqRef.current;
    setExporting(true);
    try {
      const result = await client.exportTraces(workspaceId, {
        since,
        until,
        limit: exportLimit,
      });
      if (reqId !== exportReqRef.current) return;
      if (result.blob.size === 0) {
        setExportFeedback({
          kind: "info",
          message: "Không có lượt trace nào trong khoảng thời gian đã chọn để xuất.",
        });
        return;
      }

      const url = URL.createObjectURL(result.blob);
      const anchor = document.createElement("a");
      try {
        anchor.href = url;
        anchor.download = result.filename;
        anchor.style.display = "none";
        document.body.appendChild(anchor);
        anchor.click();
      } finally {
        anchor.remove();
        URL.revokeObjectURL(url);
      }
      setExportFeedback({
        kind: "success",
        message: `Đã tải xuống ${result.filename}.`,
      });
    } catch (e: unknown) {
      if (reqId !== exportReqRef.current) return;
      setExportFeedback({
        kind: "error",
        message: e instanceof Error ? e.message : "Xuất file trace thất bại",
      });
    } finally {
      if (reqId === exportReqRef.current) {
        setExporting(false);
      }
    }
  };

  const handleSelectRun = (runId: string) => {
    setSelected(runId);
    requestAnimationFrame(() => {
      detailRef.current?.scrollIntoView({ behavior: "smooth", block: "nearest" });
    });
  };

  return (
    <Panel
      title={title}
      description={description}
      actions={
        <>
          <ReadinessStatusBadge status={readinessStatus} />
          <Button
            variant="outline"
            size="sm"
            onClick={handleToggleExport}
            aria-expanded={exportOpen}
          >
            <Download className="h-3.5 w-3.5" strokeWidth={1.8} aria-hidden="true" />
            Xuất JSONL
          </Button>
          <Button variant="ghost" size="sm" onClick={load}>
            Làm mới
          </Button>
        </>
      }
    >
      <ReadinessStatusBanner status={readinessStatus} />

      {exportOpen && (
        <div
          aria-label="Cấu hình xuất JSONL"
          className="mb-4 space-y-3 rounded-xl border border-edgeHair bg-surface-subtle/60 p-3.5"
        >
          <div className="flex flex-wrap items-end gap-3">
            <div className="min-w-[150px] flex-1">
              <label htmlFor={exportSinceId} className="mb-1 block text-xs font-medium text-ink-soft">
                Từ ngày
              </label>
              <input
                id={exportSinceId}
                type="date"
                className={inputClass}
                value={exportSince}
                onChange={(e) => {
                  setExportSince(e.target.value);
                  setExportFeedback(null);
                }}
              />
            </div>
            <div className="min-w-[150px] flex-1">
              <label htmlFor={exportUntilId} className="mb-1 block text-xs font-medium text-ink-soft">
                Đến ngày
              </label>
              <input
                id={exportUntilId}
                type="date"
                className={inputClass}
                value={exportUntil}
                onChange={(e) => {
                  setExportUntil(e.target.value);
                  setExportFeedback(null);
                }}
              />
            </div>
            <div className="min-w-[150px] flex-1">
              <label htmlFor={exportLimitId} className="mb-1 block text-xs font-medium text-ink-soft">
                Số lượt tối đa
              </label>
              <select
                id={exportLimitId}
                className={inputClass}
                value={exportLimit}
                onChange={(e) => setExportLimit(Number(e.target.value))}
              >
                {EXPORT_LIMIT_OPTIONS.map((opt) => (
                  <option key={opt} value={opt}>
                    {opt === 0 ? "Tất cả" : formatNumber(opt)}
                  </option>
                ))}
              </select>
            </div>
            <div className="flex items-center gap-2">
              <Button
                variant="primary"
                size="sm"
                className="h-[38px] px-3.5"
                disabled={exporting}
                aria-busy={exporting || undefined}
                onClick={handleExport}
              >
                <Download className="h-3.5 w-3.5" strokeWidth={1.8} aria-hidden="true" />
                {exporting ? "Đang xuất..." : "Tải xuống JSONL"}
              </Button>
            </div>
          </div>
          {exportFeedback && (
            <Notice kind={exportFeedback.kind} onClose={() => setExportFeedback(null)}>
              {exportFeedback.message}
            </Notice>
          )}
        </div>
      )}
      <div className="mb-4 flex flex-wrap items-center gap-2">
        <input
          className={`${inputClass} min-w-[200px] flex-1`}
          placeholder="Tìm hội thoại, nội dung khách hỏi..."
          aria-label="Tìm hội thoại, nội dung khách hỏi"
          value={q}
          onChange={(e) => setQ(e.target.value)}
          onKeyDown={(e) => e.key === "Enter" && setQuery(q.trim())}
        />
        <Button variant="outline" onClick={() => setQuery(q.trim())}>
          Tìm
        </Button>
        <select
          className={`${inputClass} max-w-[220px]`}
          value={useCase}
          onChange={(e) => setUseCase(e.target.value)}
          aria-label="Lọc theo chức năng"
        >
          <option value="">Mọi chức năng</option>
          {Object.entries(USE_CASE_LABELS).map(([code, label]) => (
            <option key={code} value={code}>
              {label}
            </option>
          ))}
        </select>
        <select
          className={`${inputClass} max-w-[170px]`}
          value={limit}
          onChange={(e) => setLimit(Number(e.target.value))}
          aria-label="Giới hạn số lượt tải"
        >
          {TRACE_LIMIT_OPTIONS.map((opt) => (
            <option key={opt} value={opt}>
              Tối đa {formatNumber(opt)} lượt
            </option>
          ))}
        </select>
        <select
          className={`${inputClass} max-w-[220px]`}
          value={day}
          onChange={(e) => handleDayChange(e.target.value)}
          aria-label="Lọc theo ngày"
        >
          <option value="">Mọi ngày</option>
          {days.map((d) => (
            <option key={d} value={d}>
              {d}
            </option>
          ))}
        </select>
      </div>

      {runs !== null && total > runs.length && limit < 1000 && (
        <div className="mb-3">
          <Notice kind="info">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span>
                Đang hiển thị {formatNumber(runs.length)} / {formatNumber(total)} lượt gần nhất. Tăng giới hạn tải để xem thêm lịch sử cũ hơn.
              </span>
              <button
                type="button"
                onClick={() => setLimit(1000)}
                className="cursor-pointer rounded font-semibold text-accent-ink hover:text-accent-hover hover:underline bizcare-focus"
              >
                Tải tối đa 1.000 lượt
              </button>
            </div>
          </Notice>
        </div>
      )}

      {conversation && (
        <div className="mb-3 flex items-center gap-2 text-xs text-ink-soft">
          Đang lọc theo một hội thoại đã chọn
          <button
            className="cursor-pointer rounded font-medium text-accent-ink hover:text-accent-hover hover:underline bizcare-focus"
            onClick={() => setConversation("")}
          >
            ✕ bỏ lọc
          </button>
        </div>
      )}

      {error && (
        <ErrorRetryState
          title="Không thể tải danh sách tiến trình"
          message={error}
          onRetry={load}
          retrying={loadingList}
          className={runs !== null ? "mb-4" : undefined}
        />
      )}

      {!error && runs === null ? (
        <LoadingRow />
      ) : runs !== null && conversations.length === 0 ? (
        <div className="space-y-3 py-10 text-center text-xs text-ink-mute">
          <div>Chưa có hội thoại nào khớp.</div>
          {hasActiveFilters && (
            <div>
              <Button variant="outline" size="sm" onClick={resetFilters}>
                Xóa bộ lọc
              </Button>
            </div>
          )}
        </div>
      ) : runs !== null ? (
        <>
          <div className="mb-2 text-[11px] text-ink-mute tabular-nums">
            {formatNumber(conversations.length)} hội thoại · {formatNumber(visibleRuns)} / {formatNumber(total)} lượt
          </div>
          <div className="overflow-x-auto rounded-xl border border-edgeHair bg-surface">
            <table className="w-full border-collapse text-left text-xs">
              <caption className="sr-only">Danh sách hội thoại và tiến trình xử lý</caption>
              <thead className="border-b border-edgeHair bg-surface-subtle text-[10px] font-semibold uppercase tracking-wider text-ink-soft">
                <tr>
                  <th scope="col" className="w-8 py-2.5 pl-3 pr-1" aria-label="Mở rộng" />
                  <th scope="col" className="py-2.5 px-3">Hội thoại</th>
                  <th scope="col" className="py-2.5 px-3">Kênh</th>
                  <th scope="col" className="py-2.5 px-3 text-right">Lượt</th>
                  <th scope="col" className="py-2.5 px-3 text-right">Độ trễ TB</th>
                  <th scope="col" className="py-2.5 px-3 text-right">Lượng xử lý</th>
                  <th scope="col" className="py-2.5 px-3 text-right">Chi phí</th>
                  <th scope="col" className="py-2.5 pl-3 pr-4 text-right">Hoạt động gần nhất</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-edgeHair">
                {paginatedConversations.map((conv) => {
                  const expanded = expandedIds.has(conv.conversationId);
                  const selectedHere = selectedInList && conv.runs.some((r) => r.run_id === selected);
                  return (
                    <React.Fragment key={conv.conversationId}>
                      <tr
                        onClick={() => toggleConversation(conv.conversationId)}
                        className={cn(
                          "cursor-pointer motion-safe:transition-colors motion-safe:duration-150",
                          selectedHere ? "bg-accent-soft/60" : "hover:bg-surface-subtle/60"
                        )}
                      >
                        <td className="py-2.5 pl-3 pr-1 align-middle">
                          <button
                            type="button"
                            aria-expanded={expanded}
                            aria-label={`${expanded ? "Thu gọn" : "Mở rộng"} hội thoại: ${conv.preview || conv.conversationId}`}
                            onClick={(e) => {
                              e.stopPropagation();
                              toggleConversation(conv.conversationId);
                            }}
                            className="inline-flex h-6 w-6 cursor-pointer items-center justify-center rounded bizcare-focus"
                          >
                            <Chevron expanded={expanded} />
                          </button>
                        </td>
                        <td className="py-2.5 px-3">
                          <div
                            className="max-w-[320px] truncate text-xs font-medium text-ink"
                            title={conv.conversationId}
                          >
                            {conv.preview || "Hội thoại chưa có nội dung"}
                          </div>
                        </td>
                        <td className="py-2.5 px-3">
                          <ChannelPill channel={conv.channel} />
                        </td>
                        <td className="py-2.5 px-3 text-right">
                          <ChatCount count={conv.runs.length} />
                        </td>
                        <td className="py-2.5 px-3 text-right tabular-nums text-ink-soft">
                          {formatLatency(conv.avgLatencyMs)}
                        </td>
                        <td className="py-2.5 px-3 text-right tabular-nums text-ink-soft">
                          {formatNumber(conv.totalTokens)}
                        </td>
                        <td className="py-2.5 px-3 text-right tabular-nums text-ink-soft">
                          {formatUsd(conv.totalCostUsd)}
                        </td>
                        <td className="py-2.5 pl-3 pr-4 text-right tabular-nums text-ink-mute">
                          <div>{localDate(conv.latestTimestamp)}</div>
                          <div className="text-[11px]">{localTime(conv.latestTimestamp)}</div>
                        </td>
                      </tr>

                      {expanded && (
                        <tr>
                          <td colSpan={8} className="border-t border-edgeHair bg-surface-subtle/50 p-0">
                            <ul className="divide-y divide-edgeHair">
                              {conv.runs.map((r) => (
                                <li key={r.run_id}>
                                  <button
                                    type="button"
                                    aria-current={selected === r.run_id ? "true" : undefined}
                                    onClick={() => handleSelectRun(r.run_id)}
                                    className={cn(
                                      "flex w-full items-center gap-3 border-l-2 px-4 py-2 pl-10 text-left motion-safe:transition-colors motion-safe:duration-150 bizcare-focus-inset",
                                      selected === r.run_id
                                        ? "border-accent bg-accent-soft"
                                        : "border-transparent hover:bg-surface-subtle"
                                    )}
                                  >
                                    <span className="shrink-0 tabular-nums text-[11px] text-ink-mute">
                                      {shortTime(r.timestamp)}
                                    </span>
                                    <span className="min-w-0 flex-1">
                                      <span className="block truncate text-ink">
                                        {r.input_preview || <i className="text-ink-mute">(khách chưa gửi nội dung)</i>}
                                      </span>
                                      <span className="mt-0.5 block truncate text-[11px] text-ink-mute">
                                        ↳ {r.reply_preview || "(chưa có câu trả lời)"}
                                      </span>
                                    </span>
                                    <span className="flex shrink-0 flex-wrap justify-end gap-1">
                                      <RunStatusPill status={r.status} />
                                      <TraceFlagBadges flags={r.flags} />
                                    </span>
                                    <span className="w-14 shrink-0 text-right tabular-nums text-[11px] text-ink-soft">
                                      {formatLatency(r.latency_ms)}
                                    </span>
                                    <span className="w-16 shrink-0 text-right tabular-nums text-[11px] text-ink-soft">
                                      {formatNumber(r.total_tokens)}
                                    </span>
                                    <span className="w-20 shrink-0 text-right tabular-nums text-[11px] text-ink-soft">
                                      {formatUsd(r.estimated_cost_usd)}
                                    </span>
                                  </button>
                                </li>
                              ))}
                            </ul>
                          </td>
                        </tr>
                      )}
                    </React.Fragment>
                  );
                })}
              </tbody>
            </table>
          </div>

          <div className="mt-3 flex flex-wrap items-center justify-between gap-2 text-xs text-ink-soft">
            <div className="tabular-nums text-[11px] text-ink-mute">
              Hiển thị {formatNumber(rangeStart)}–{formatNumber(rangeEnd)} / {formatNumber(conversations.length)} hội thoại
            </div>
            <div className="flex items-center gap-2">
              <label className="inline-flex items-center gap-1.5 text-[11px] text-ink-mute">
                <span>Mỗi trang</span>
                <select
                  aria-label="Số hội thoại mỗi trang"
                  className={`${inputClass} h-7 py-0 pl-2 pr-6 text-xs`}
                  value={pageSize}
                  onChange={(e) => setPageSize(Number(e.target.value))}
                >
                  {PAGE_SIZE_OPTIONS.map((size) => (
                    <option key={size} value={size}>
                      {size}
                    </option>
                  ))}
                </select>
              </label>
              <div className="inline-flex items-center gap-1">
                <Button
                  variant="outline"
                  size="sm"
                  disabled={currentPage <= 1}
                  onClick={() => setPage((p) => Math.max(1, p - 1))}
                  aria-label="Trang trước"
                >
                  <ChevronLeft className="h-3.5 w-3.5" strokeWidth={1.8} aria-hidden="true" />
                  Trước
                </Button>
                <span className="px-2 tabular-nums text-[11px] font-medium text-ink">
                  Trang {currentPage} / {totalPages}
                </span>
                <Button
                  variant="outline"
                  size="sm"
                  disabled={currentPage >= totalPages}
                  onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
                  aria-label="Trang sau"
                >
                  Sau
                  <ChevronRight className="h-3.5 w-3.5" strokeWidth={1.8} aria-hidden="true" />
                </Button>
              </div>
            </div>
          </div>
        </>
      ) : null}

      {selected && (
        <div ref={detailRef} className="mt-4 min-w-0 rounded-xl border border-edgeHair bg-surface p-4">
          <div className="mb-3 flex items-center justify-between gap-2">
            <h3 className="text-[13px] font-semibold tracking-tight text-ink">Chi tiết lượt trả lời</h3>
            <button
              type="button"
              onClick={() => setSelected(null)}
              className="cursor-pointer rounded text-xs font-medium text-ink-mute hover:text-ink bizcare-focus"
            >
              Đóng
            </button>
          </div>
          {detailError ? (
            <ErrorRetryState
              title="Không thể tải chi tiết lượt trả lời"
              message={detailError}
              onRetry={loadDetail}
              retrying={loadingDetail}
            />
          ) : loadingDetail && !detail ? (
            <LoadingRow />
          ) : detail ? (
            <TraceRunDetail detail={detail} />
          ) : null}
        </div>
      )}
    </Panel>
  );
}
