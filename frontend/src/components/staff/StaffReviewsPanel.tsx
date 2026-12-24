"use client";
import {
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  Clock,
  ExternalLink,
  FileText,
  Pencil,
  RefreshCw,
  Search,
} from "lucide-react";

import React, { useCallback, useEffect, useId, useMemo, useRef, useState } from "react";
import { Badge } from "@/components/ui/Badge";
import { EmptyState } from "@/components/ui/EmptyState";
import { Spinner } from "@/components/ui/Spinner";
import { Button, iconTargetClasses } from "@/components/ui/Button";
import { TechnicalDetailsDisclosure } from "@/components/ui/TechnicalDetailsDisclosure";
import { SEARCH_SHORTCUT_LABEL } from "@/config/constants";
import {
  getReviewIntentLabel,
  getReviewReasonLabel,
  getReviewStatusLabel,
} from "@/config/portalLabels";
import { staffReviewService } from "@/services/staffReviewService";
import {
  ReviewDecision,
  ReviewStatus,
  StaffReview,
  StaffReviewCitation,
} from "@/types/staffReview";
import { cn } from "@/utils";
import { startVisibilityGuardedPoll } from "@/utils/visibilityPoll";
import { ConversationContextPanel } from "./ConversationContextPanel";

export interface StaffReviewsPanelProps {
  workspaceId: string;
  /** True when the parent workspace review SSE stream is healthy (pauses 5s fallback polling). */
  sseConnected?: boolean;
  /** Monotonically incremented by the parent whenever a workspace review SSE event arrives. */
  sseEventVersion?: number;
  onNotify?: (tone: "success" | "error", message: string) => void;
  onPendingCountChange?: (count: number) => void;
  emptyAction?: React.ReactNode;
  searchInputRef?: React.RefObject<HTMLInputElement | null>;
}

type ReviewFilter = ReviewStatus | "all";

const STATUS_BADGE_VARIANT: Record<
  ReviewStatus,
  "warning" | "success" | "info" | "danger"
> = {
  pending: "warning",
  approved: "success",
  edited: "info",
  rejected: "danger",
};

const CARD = "overflow-hidden rounded-xl border border-edgeHair bg-surface shadow-card";

const FILTERS: { id: ReviewFilter; label: string }[] = [
  { id: "pending", label: "Chờ duyệt" },
  { id: "approved", label: "Đã duyệt" },
  { id: "edited", label: "Đã sửa" },
  { id: "rejected", label: "Đã từ chối" },
  { id: "all", label: "Tất cả" },
];

const LIMIT_OPTIONS = [10, 50, 100, 200] as const;
type ReviewLimit = (typeof LIMIT_OPTIONS)[number];
const DEFAULT_PAGE_SIZE: ReviewLimit = 10;

function isSafeExternalUrl(url: string | null | undefined): url is string {
  if (!url) return false;
  return /^https?:\/\/\S+$/i.test(url.trim());
}

function formatWaitDuration(createdAt: string, decidedAt?: string): string {
  const created = new Date(createdAt);
  if (Number.isNaN(created.getTime())) return "Chờ —";
  const end = decidedAt ? new Date(decidedAt) : new Date();
  const endMs = Number.isNaN(end.getTime()) ? Date.now() : end.getTime();
  const diffMs = Math.max(0, endMs - created.getTime());
  const mins = Math.floor(diffMs / 60_000);
  if (mins < 1) return "Chờ vừa xong";
  if (mins < 60) return `Chờ ${mins} phút`;
  const hours = Math.floor(mins / 60);
  if (hours < 24) return `Chờ ${hours} giờ`;
  const days = Math.floor(hours / 24);
  return `Chờ ${days} ngày`;
}

function formatDecidedAt(iso: string): string | null {
  if (!iso) return null;
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return null;
  const now = new Date();
  const isSameDay =
    date.getFullYear() === now.getFullYear() &&
    date.getMonth() === now.getMonth() &&
    date.getDate() === now.getDate();
  if (isSameDay) {
    return date.toLocaleTimeString("vi-VN", { hour: "2-digit", minute: "2-digit" });
  }
  return date.toLocaleString("vi-VN", {
    day: "2-digit",
    month: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function formatFullTimestamp(iso: string): string | undefined {
  if (!iso) return undefined;
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return undefined;
  return date.toLocaleString("vi-VN", {
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

/**
 * Staff review queue: reads, edits or rejects an agent's draft reply before it
 * reaches the customer. Lives inside the unified Staff Console (`/staff/inbox`),
 * so it owns no chrome (no header, no auth gate) and only scrolls its own pane.
 */
export function StaffReviewsPanel({
  workspaceId,
  sseConnected = false,
  sseEventVersion = 0,
  onNotify,
  onPendingCountChange,
  emptyAction,
  searchInputRef,
}: StaffReviewsPanelProps) {
  const [tab, setTab] = useState<ReviewFilter>("pending");
  const [limit, setLimit] = useState<ReviewLimit>(DEFAULT_PAGE_SIZE);
  const [searchTerm, setSearchTerm] = useState("");
  const [page, setPage] = useState(1);
  const [total, setTotal] = useState(0);
  const [items, setItems] = useState<StaffReview[]>([]);
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const [notes, setNotes] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState<string | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const baseId = useId();

  // Guards against a stale response landing after a workspace/tab/page switch.
  const reqSeqRef = useRef(0);
  const etagRef = useRef<string | null>(null);
  const hasErrorRef = useRef(false);
  const prevWorkspaceRef = useRef(workspaceId);

  const status: ReviewStatus | "" = tab === "all" ? "" : tab;

  const [prevWorkspaceId, setPrevWorkspaceId] = useState(workspaceId);
  if (prevWorkspaceId !== workspaceId) {
    setPrevWorkspaceId(workspaceId);
    setPage(1);
    setItems([]);
    setTotal(0);
    setDrafts({});
    setNotes({});
    setError(null);
    setIsLoading(true);
  }

  const handleTabChange = (nextTab: ReviewFilter) => {
    if (nextTab === tab) return;
    reqSeqRef.current += 1;
    etagRef.current = null;
    hasErrorRef.current = false;
    setTab(nextTab);
    setPage(1);
    setItems([]);
    setTotal(0);
    setDrafts({});
    setNotes({});
    setError(null);
    setIsLoading(true);
  };

  const handleLimitChange = (nextLimit: ReviewLimit) => {
    if (nextLimit === limit) return;
    reqSeqRef.current += 1;
    etagRef.current = null;
    hasErrorRef.current = false;
    setLimit(nextLimit);
    setPage(1);
    setError(null);
    setIsLoading(true);
  };

  useEffect(() => {
    if (prevWorkspaceRef.current === workspaceId) return;
    prevWorkspaceRef.current = workspaceId;
    reqSeqRef.current += 1;
    etagRef.current = null;
    hasErrorRef.current = false;
  }, [workspaceId]);

  const load = useCallback(
    (options?: { ignoreEtag?: boolean }) => {
      const seq = ++reqSeqRef.current;
      const offset = (page - 1) * limit;
      const ifNoneMatch = options?.ignoreEtag ? null : etagRef.current;
      const shouldSyncPendingCount = tab === "pending" || tab === "all";
      return staffReviewService
        .list(workspaceId, status, {
          limit,
          offset,
          ifNoneMatch,
        })
        .then((result) => {
          if (seq !== reqSeqRef.current) return;
          if (result.notModified) {
            if (result.etag) {
              etagRef.current = result.etag;
            }
            if (hasErrorRef.current) {
              hasErrorRef.current = false;
              setError(null);
            }
            return;
          }
          etagRef.current = result.etag;
          const serverTotalPages = Math.max(1, Math.ceil(result.total / limit));
          if (page > serverTotalPages) {
            etagRef.current = null;
            setTotal(result.total);
            if (shouldSyncPendingCount) {
              onPendingCountChange?.(result.pendingCount);
            }
            setPage(serverTotalPages);
            return;
          }
          if (hasErrorRef.current) {
            hasErrorRef.current = false;
            setError(null);
          }
          setItems(result.items);
          setTotal(result.total);
          setDrafts((prev) => {
            let needsUpdate = false;
            for (const r of result.items) {
              if (prev[r.review_id] === undefined) {
                needsUpdate = true;
                break;
              }
            }
            if (!needsUpdate) return prev;
            const next = { ...prev };
            for (const r of result.items) {
              if (next[r.review_id] === undefined) next[r.review_id] = r.draft_reply;
            }
            return next;
          });
          if (shouldSyncPendingCount) {
            onPendingCountChange?.(result.pendingCount);
          }
          setIsLoading((prev) => (prev ? false : prev));
        })
        .catch((err: unknown) => {
          if (seq !== reqSeqRef.current) return;
          hasErrorRef.current = true;
          setError(err instanceof Error ? err.message : String(err));
          setIsLoading((prev) => (prev ? false : prev));
        });
    },
    [workspaceId, status, tab, page, limit, onPendingCountChange]
  );

  // Load current page immediately whenever workspace/tab/page changes.
  useEffect(() => {
    reqSeqRef.current += 1;
    etagRef.current = null;
    void load();
    return () => {
      reqSeqRef.current += 1;
    };
  }, [load]);

  // Refresh immediately when the shared workspace SSE stream delivers a review event.
  const lastSeenEventVersionRef = useRef(sseEventVersion);
  useEffect(() => {
    if (sseEventVersion === lastSeenEventVersionRef.current) return;
    lastSeenEventVersionRef.current = sseEventVersion;
    void load({ ignoreEtag: true });
  }, [sseEventVersion, load]);

  // Fallback polling every 5s with ETag ONLY when the workspace SSE stream is disconnected.
  useEffect(() => {
    if (sseConnected) return;
    return startVisibilityGuardedPoll(() => load(), 5000);
  }, [sseConnected, load]);

  const filteredItems = useMemo(() => {
    const query = searchTerm.trim().toLowerCase();
    if (!query) return items;
    return items.filter((r) =>
      [
        r.review_id,
        r.session_id,
        r.customer_message,
        r.draft_reply,
        r.final_reply,
        r.reason,
        r.intent,
        r.staff_note,
        ...(r.citations ?? []).flatMap((c) => [c.title, c.section, c.doc_id]),
      ]
        .filter((field): field is string => Boolean(field))
        .some((field) => field.toLowerCase().includes(query))
    );
  }, [items, searchTerm]);

  const totalPages = Math.max(1, Math.ceil(total / limit));
  const currentPage = Math.min(page, totalPages);
  const pageStart = (currentPage - 1) * limit;
  const visibleItems = filteredItems;

  const decide = async (review: StaffReview, decision: ReviewDecision) => {
    const text = drafts[review.review_id] ?? review.draft_reply;
    const note = (notes[review.review_id] ?? "").trim();
    // Nội dung đã đổi khác bản nháp thì "Duyệt" được hiểu là gửi bản đã sửa
    const changed = text.trim() !== review.draft_reply.trim();
    const effective: ReviewDecision = decision === "approve" && changed ? "edit" : decision;
    // Từ chối luôn bỏ qua bản nháp/nội dung đã sửa (reply = undefined -> null) để không bao giờ gửi nhầm cho khách
    const reply = effective === "edit" ? text : undefined;

    setBusy(review.review_id);
    setError(null);
    try {
      await staffReviewService.decide(workspaceId, review.review_id, effective, reply, note);
      setNotes((prev) => {
        if (!(review.review_id in prev)) return prev;
        const next = { ...prev };
        delete next[review.review_id];
        return next;
      });
      onNotify?.(
        "success",
        effective === "reject"
          ? "Đã từ chối bản nháp."
          : effective === "edit"
          ? "Đã gửi phản hồi đã chỉnh sửa cho khách."
          : "Đã duyệt và gửi phản hồi cho khách."
      );
      await load({ ignoreEtag: true });
    } catch (err: unknown) {
      const message = err instanceof Error ? err.message : String(err);
      setError(message);
      onNotify?.("error", message);
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="bizcare-scroll min-h-0 flex-1 overflow-y-auto [scrollbar-gutter:stable]">
      <div className="mx-auto w-full max-w-5xl px-5 py-6 sm:px-6">
        {/* Panel header */}
        <div className="mb-4 flex flex-wrap items-end justify-between gap-3">
          <div>
            <h1 className="text-[15px] font-semibold tracking-tight text-ink">Duyệt phản hồi</h1>
            <p className="mt-0.5 text-xs text-ink-soft">
              Đọc, sửa hoặc từ chối câu trả lời của agent trước khi gửi khách.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            {/* Search input */}
            <div className="relative">
              <input
                ref={searchInputRef}
                type="search"
                value={searchTerm}
                onChange={(e) => {
                  setSearchTerm(e.target.value);
                  setPage(1);
                }}
                placeholder="Tìm theo nội dung, mã phiên..."
                aria-label="Tìm kiếm phản hồi chờ duyệt"
                className="h-8 w-60 cursor-text rounded-lg border border-edgeControl bg-surface pl-8 pr-10 text-xs text-ink placeholder:text-ink-mute motion-safe:transition-colors motion-safe:duration-150 hover:border-edgeStrong focus-visible:border-accent bizcare-focus [&::-webkit-search-cancel-button]:appearance-none"
              />
              <Search
                className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-ink-mute"
                strokeWidth={1.75}
                aria-hidden="true"
              />
              {searchTerm ? (
                <button
                  type="button"
                  onClick={() => {
                    setSearchTerm("");
                    setPage(1);
                  }}
                  aria-label="Xoá từ khoá tìm kiếm phản hồi"
                  className={iconTargetClasses(
                    "absolute right-1 top-1/2 h-6 w-6 -translate-y-1/2 cursor-pointer rounded text-ink-mute motion-safe:transition-colors motion-safe:duration-150 hover:bg-surface-subtle hover:text-ink bizcare-focus"
                  )}
                >
                  ×
                </button>
              ) : (
                <kbd
                  aria-hidden="true"
                  className="pointer-events-none absolute right-2 top-1/2 -translate-y-1/2 rounded border border-edgeHair bg-surface-subtle px-1 py-0.5 font-mono text-[10px] font-medium text-ink-mute"
                >
                  {SEARCH_SHORTCUT_LABEL}
                </kbd>
              )}
            </div>

            <div
              className="inline-flex flex-wrap items-center rounded-lg border border-edgeHair bg-surface-subtle p-0.5 text-xs"
              role="group"
              aria-label="Lọc trạng thái duyệt"
            >
              {FILTERS.map((filter) => {
                const active = tab === filter.id;
                return (
                  <button
                    key={filter.id}
                    type="button"
                    aria-pressed={active}
                    onClick={() => handleTabChange(filter.id)}
                    className={cn(
                      "cursor-pointer rounded-md px-2.5 py-1 font-medium motion-safe:transition-colors motion-safe:duration-150 bizcare-focus",
                      active ? "bg-surface text-ink shadow-lift" : "text-ink-mute hover:text-ink"
                    )}
                  >
                    {filter.label}
                  </button>
                );
              })}
            </div>
            <select
              aria-label="Số mục mỗi trang"
              value={limit}
              onChange={(e) => {
                const parsed = Number(e.target.value) as ReviewLimit;
                if (LIMIT_OPTIONS.includes(parsed)) {
                  handleLimitChange(parsed);
                }
              }}
              className="h-8 cursor-pointer rounded-lg border border-edgeControl bg-surface px-2.5 text-xs font-medium text-ink motion-safe:transition-colors motion-safe:duration-150 hover:border-edgeStrong focus-visible:border-accent bizcare-focus"
            >
              {LIMIT_OPTIONS.map((opt) => (
                <option key={opt} value={opt}>
                  {opt} mục
                </option>
              ))}
            </select>
            <Button variant="ghost" size="sm" onClick={() => void load({ ignoreEtag: true })}>
              <span className="inline-flex items-center gap-1.5">
                <RefreshCw className="h-3.5 w-3.5" strokeWidth={1.8} aria-hidden="true" />
                Làm mới
              </span>
            </Button>
          </div>
        </div>

        {/* Compact 3-step workflow banner */}
        <div className="mb-5 flex flex-wrap items-center gap-2 rounded-xl border border-edgeHair bg-surface-subtle/60 px-4 py-2.5 text-[11px] text-ink-soft">
          <span className="flex items-center gap-2">
            <span className="flex h-5 w-5 items-center justify-center rounded-full bg-accent-soft text-[10px] font-bold text-accent-ink">
              1
            </span>
            Agent soạn nháp
          </span>
          <span className="h-px w-4 bg-edgeHair" aria-hidden="true" />
          <span className="flex items-center gap-2 font-semibold text-ink">
            <span className="flex h-5 w-5 items-center justify-center rounded-full bg-accent-soft text-[10px] font-bold text-accent-ink">
              2
            </span>
            Bạn duyệt
          </span>
          <span className="h-px w-4 bg-edgeHair" aria-hidden="true" />
          <span className="flex items-center gap-2">
            <span className="flex h-5 w-5 items-center justify-center rounded-full bg-accent-soft text-[10px] font-bold text-accent-ink">
              3
            </span>
            Khách nhận
          </span>
        </div>

        {error && (
          <p
            role="alert"
            className="mb-4 rounded-xl border border-status-urgent/30 bg-status-urgent/[0.08] px-3.5 py-2.5 text-xs text-status-urgent"
          >
            {error}
          </p>
        )}

        {isLoading ? (
          <div className="flex items-center justify-center py-16">
            <div
              role="status"
              aria-live="polite"
              className="flex items-center gap-2 rounded-xl border border-edgeHair bg-surface px-4 py-3 text-xs font-medium text-ink-soft shadow-card"
            >
              <Spinner size="sm" decorative />
              Đang tải hàng đợi duyệt...
            </div>
          </div>
        ) : items.length === 0 ? (
          <EmptyState
            title={
              tab === "pending"
                ? "Không có câu trả lời nào đang chờ duyệt."
                : tab === "all"
                ? "Chưa có lịch sử duyệt phản hồi nào."
                : `Không có phản hồi nào ở trạng thái "${getReviewStatusLabel(tab)}".`
            }
            hint={
              tab === "pending"
                ? "Khi agent soạn xong một câu trả lời cần người kiểm tra, yêu cầu sẽ xuất hiện ở đây. Bạn có thể chuyển sang tab Tất cả để xem lịch sử."
                : "Mọi lần duyệt, sửa hoặc từ chối của nhân viên sẽ được lưu lại tại đây."
            }
            action={
              emptyAction ??
              (tab === "pending" ? (
                <Button variant="outline" size="sm" onClick={() => handleTabChange("all")}>
                  Xem lịch sử duyệt →
                </Button>
              ) : undefined)
            }
            className="rounded-xl border border-edgeHair bg-surface shadow-card"
          />
        ) : filteredItems.length === 0 ? (
          <EmptyState
            title="Không tìm thấy yêu cầu duyệt phù hợp."
            hint="Thử tìm với từ khoá khác theo nội dung tin nhắn, mã phiên hoặc mã yêu cầu duyệt."
            action={
              <Button variant="outline" size="sm" onClick={() => setSearchTerm("")}>
                Xoá từ khoá tìm kiếm
              </Button>
            }
            className="rounded-xl border border-edgeHair bg-surface shadow-card"
          />
        ) : (
          <section className="space-y-4">
            {visibleItems.map((r, index) => {
              const pending = r.status === "pending";
              const safeReviewId = r.review_id.replace(/\s+/g, "-");
              const draftId = `${baseId}-draft-${safeReviewId}`;
              const hintId = `${baseId}-hint-${safeReviewId}`;
              const noteId = `${baseId}-note-${safeReviewId}`;
              const currentDraft = drafts[r.review_id] ?? r.draft_reply;
              const isDirty = pending && currentDraft.trim() !== r.draft_reply.trim();
              const waitLabel = formatWaitDuration(r.created_at, pending ? undefined : r.decided_at);
              const decidedLabel = !pending ? formatDecidedAt(r.decided_at) : null;
              const reasonLabel = getReviewReasonLabel(r.reason);
              const intentLabel = r.intent ? getReviewIntentLabel(r.intent) : null;
              const citations: StaffReviewCitation[] = r.citations ?? [];

              return (
                <article key={r.review_id} className={CARD}>
                  {/* Top metadata bar */}
                  <div className="flex flex-wrap items-center justify-between gap-2.5 border-b border-edgeHair px-5 py-3">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="text-xs font-semibold text-ink">
                        Yêu cầu duyệt #{pageStart + index + 1}
                      </span>
                      <Badge variant="warning">{reasonLabel}</Badge>
                      {intentLabel && intentLabel !== reasonLabel && (
                        <Badge variant="neutral">{intentLabel}</Badge>
                      )}
                      <span
                        title={formatFullTimestamp(r.created_at)}
                        className="inline-flex items-center gap-1 text-[11px] font-medium tabular-nums text-ink-soft"
                      >
                        <Clock className="h-3.5 w-3.5 text-ink-mute" strokeWidth={1.8} aria-hidden="true" />
                        {waitLabel}
                      </span>
                      <Badge variant={r.delivered ? "info" : "neutral"}>
                        {r.delivered && (
                          <CheckCircle2 className="h-3 w-3 shrink-0" strokeWidth={2} aria-hidden="true" />
                        )}
                        {r.delivered ? "Đã gửi khách" : "Chưa gửi khách"}
                      </Badge>
                    </div>

                    <div className="flex items-center gap-2">
                      {decidedLabel && (
                        <span
                          title={formatFullTimestamp(r.decided_at)}
                          className="font-mono text-[11px] tabular-nums text-ink-mute"
                        >
                          Duyệt lúc {decidedLabel}
                        </span>
                      )}
                      <Badge variant={STATUS_BADGE_VARIANT[r.status]}>
                        {getReviewStatusLabel(r.status)}
                      </Badge>
                    </div>
                  </div>

                  {/* Card body */}
                  <div className="grid gap-4 p-5">
                    {/* Collapsible conversation context */}
                    <ConversationContextPanel
                      workspaceId={workspaceId}
                      sessionId={r.session_id}
                    />

                    {/* Current customer message */}
                    <div className="rounded-r-lg border border-edgeHair/70 border-l-2 border-l-accent bg-accent-soft/25 px-3.5 py-2.5">
                      <p className="text-[10.5px] font-semibold uppercase tracking-wide text-accent-ink">
                        Khách nhắn
                      </p>
                      <p className="mt-1 whitespace-pre-wrap text-sm leading-relaxed text-ink">
                        {r.customer_message}
                      </p>
                    </div>

                    <TechnicalDetailsDisclosure>
                      <dl className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                        <div>
                          <dt className="text-ink-mute">Mã yêu cầu duyệt (review_id)</dt>
                          <dd className="break-all font-mono text-ink">{r.review_id}</dd>
                        </div>
                        <div>
                          <dt className="text-ink-mute">Mã phiên hội thoại (session_id)</dt>
                          <dd className="break-all font-mono text-ink">{r.session_id}</dd>
                        </div>
                        {r.run_id && (
                          <div>
                            <dt className="text-ink-mute">Mã lượt xử lý (run_id)</dt>
                            <dd className="break-all font-mono text-ink">{r.run_id}</dd>
                          </div>
                        )}
                        {r.intent && (
                          <div>
                            <dt className="text-ink-mute">Mã ý định (intent)</dt>
                            <dd className="font-mono text-ink">{r.intent}</dd>
                          </div>
                        )}
                      </dl>
                    </TechnicalDetailsDisclosure>

                    {/* Agent draft / final reply */}
                    <div>
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        {pending ? (
                          <label
                            htmlFor={draftId}
                            className="text-[11px] font-semibold uppercase tracking-wide text-ink-soft"
                          >
                            Bản nháp của agent
                          </label>
                        ) : (
                          <p className="text-[11px] font-semibold uppercase tracking-wide text-ink-mute">
                            Nội dung phản hồi
                          </p>
                        )}
                        {pending && (
                          <div className="flex items-center gap-2">
                            {isDirty && (
                              <Badge variant="info">
                                <Pencil className="h-3 w-3" strokeWidth={2} aria-hidden="true" />
                                Đã chỉnh sửa
                              </Badge>
                            )}
                            <p id={hintId} className="text-[10.5px] text-ink-mute">
                              Sửa trực tiếp nếu cần
                            </p>
                          </div>
                        )}
                      </div>
                      {pending ? (
                        <textarea
                          id={draftId}
                          aria-describedby={hintId}
                          value={currentDraft}
                          onChange={(e) =>
                            setDrafts((prev) => ({ ...prev, [r.review_id]: e.target.value }))
                          }
                          rows={4}
                          className="mt-1.5 w-full resize-y rounded-lg border border-edgeControl bg-surface p-3 text-sm leading-relaxed text-ink motion-safe:transition-[border-color,box-shadow] motion-safe:duration-150 hover:border-ink-soft focus-visible:border-accent bizcare-focus"
                        />
                      ) : (
                        <p className="mt-1.5 whitespace-pre-wrap rounded-lg border border-edgeHair bg-surface-subtle/60 p-3 text-sm leading-relaxed text-ink-soft">
                          {r.final_reply || "—"}
                        </p>
                      )}
                    </div>

                    {/* Grounded citations */}
                    {citations.length > 0 && (
                      <div className="rounded-lg border border-edgeHair bg-surface-subtle/50 px-3.5 py-2.5">
                        <p className="text-[10.5px] font-semibold uppercase tracking-wide text-ink-mute">
                          Nguồn tham khảo ({citations.length})
                        </p>
                        <ul className="mt-2 space-y-2">
                          {citations.map((citation, cIdx) => {
                            const displayIndex = citation.index ?? cIdx + 1;
                            const label =
                              citation.title?.trim() ||
                              citation.doc_id?.trim() ||
                              `Tài liệu #${displayIndex}`;
                            const hasSafeUrl = isSafeExternalUrl(citation.source_url);
                            const quoteText =
                              citation.show_quote !== false ? citation.quote?.trim() : "";

                            return (
                              <li
                                key={`${r.review_id}-cit-${citation.doc_id ?? cIdx}-${displayIndex}`}
                                className="rounded-lg border border-edgeHair/80 bg-surface px-3 py-2 text-xs text-ink"
                              >
                                <div className="flex min-w-0 items-start gap-2">
                                  <span className="mt-0.5 inline-flex h-4 min-w-[18px] shrink-0 items-center justify-center rounded bg-accent-soft px-1 font-mono text-[10px] font-semibold tabular-nums text-accent-ink">
                                    {displayIndex}
                                  </span>
                                  <div className="min-w-0 flex-1">
                                    <div className="flex flex-wrap items-center gap-1.5">
                                      {hasSafeUrl ? (
                                        <a
                                          href={citation.source_url!.trim()}
                                          target="_blank"
                                          rel="noopener noreferrer"
                                          title={label}
                                          className="inline-flex max-w-full items-center gap-1 font-medium text-accent-ink underline-offset-2 hover:underline"
                                        >
                                          <span className="min-w-0 truncate">{label}</span>
                                          <ExternalLink
                                            className="h-3 w-3 shrink-0"
                                            strokeWidth={2}
                                            aria-hidden="true"
                                          />
                                        </a>
                                      ) : (
                                        <span
                                          title={label}
                                          className="inline-flex max-w-full items-center gap-1 font-medium text-ink"
                                        >
                                          <FileText
                                            className="h-3 w-3 shrink-0 text-ink-mute"
                                            strokeWidth={2}
                                            aria-hidden="true"
                                          />
                                          <span className="min-w-0 truncate">{label}</span>
                                        </span>
                                      )}
                                      {!hasSafeUrl && (
                                        <span className="rounded-full border border-edgeHair bg-surface-subtle px-1.5 py-0.5 text-[10px] font-medium text-ink-mute">
                                          Tài liệu nội bộ
                                        </span>
                                      )}
                                    </div>
                                    {citation.section?.trim() && (
                                      <p className="mt-0.5 text-[11px] text-ink-mute">
                                        {citation.section.trim()}
                                      </p>
                                    )}
                                    {quoteText && (
                                      <blockquote className="mt-1.5 border-l-2 border-edgeStrong pl-2.5 text-[11.5px] italic leading-relaxed text-ink-soft">
                                        {quoteText}
                                      </blockquote>
                                    )}
                                  </div>
                                </div>
                              </li>
                            );
                          })}
                        </ul>
                      </div>
                    )}

                    {/* Optional internal note input on pending cards */}
                    {pending ? (
                      <div>
                        <label
                          htmlFor={noteId}
                          className="block text-[11px] font-medium text-ink-soft"
                        >
                          Ghi chú nội bộ (tuỳ chọn)
                        </label>
                        <input
                          id={noteId}
                          type="text"
                          value={notes[r.review_id] ?? ""}
                          onChange={(e) =>
                            setNotes((prev) => ({ ...prev, [r.review_id]: e.target.value }))
                          }
                          placeholder="Thêm ghi chú nội bộ cho đội CSKH..."
                          className="mt-1.5 w-full rounded-lg border border-edgeControl bg-surface px-3 py-2 text-xs text-ink placeholder:text-ink-mute motion-safe:transition-[border-color,box-shadow] motion-safe:duration-150 hover:border-ink-soft focus-visible:border-accent bizcare-focus"
                        />
                      </div>
                    ) : (
                      r.staff_note?.trim() && (
                        <div className="rounded-lg border border-edgeHair bg-surface-subtle/50 px-3.5 py-2.5">
                          <p className="text-[10.5px] font-semibold uppercase tracking-wide text-ink-mute">
                            Ghi chú nội bộ
                          </p>
                          <p className="mt-1 whitespace-pre-wrap text-xs leading-relaxed text-ink-soft">
                            {r.staff_note}
                          </p>
                        </div>
                      )
                    )}
                  </div>

                  {/* Bottom action bar */}
                  {pending && (
                    <div className="flex flex-wrap items-center justify-between gap-3 border-t border-edgeHair bg-surface-subtle/40 px-5 py-3">
                      <p className="max-w-lg text-[11px] leading-relaxed text-ink-soft">
                        Từ chối sẽ không gửi bản nháp; khách nhận thông báo nhân viên sẽ liên hệ trực tiếp.
                      </p>
                      <div className="flex items-center gap-2">
                        <Button
                          variant="danger"
                          size="sm"
                          disabled={busy === r.review_id}
                          onClick={() => decide(r, "reject")}
                          title="Không gửi bản nháp; khách nhận câu báo nhân viên sẽ liên hệ trực tiếp"
                        >
                          Từ chối
                        </Button>
                        <Button
                          variant="primary"
                          size="sm"
                          disabled={busy === r.review_id}
                          onClick={() => decide(r, "approve")}
                        >
                          {busy === r.review_id
                            ? "Đang gửi..."
                            : isDirty
                            ? "Gửi bản đã sửa"
                            : "Duyệt & gửi"}
                        </Button>
                      </div>
                    </div>
                  )}
                </article>
              );
            })}

            {totalPages > 1 && (
              <nav
                aria-label="Phân trang danh sách duyệt phản hồi"
                className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-edgeHair bg-surface px-4 py-2.5 text-xs text-ink-soft"
              >
                <span className="tabular-nums">
                  Hiển thị {pageStart + 1}–{Math.min(pageStart + limit, total)} / {total} mục
                </span>
                <div className="flex items-center gap-1.5">
                  <Button
                    variant="outline"
                    size="sm"
                    disabled={currentPage <= 1}
                    onClick={() => setPage((p) => Math.max(1, p - 1))}
                  >
                    <span className="inline-flex items-center gap-1">
                      <ChevronLeft className="h-3.5 w-3.5" aria-hidden="true" />
                      Trước
                    </span>
                  </Button>
                  <span className="px-2 font-medium tabular-nums text-ink">
                    Trang {currentPage} / {totalPages}
                  </span>
                  <Button
                    variant="outline"
                    size="sm"
                    disabled={currentPage >= totalPages}
                    onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
                  >
                    <span className="inline-flex items-center gap-1">
                      Sau
                      <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
                    </span>
                  </Button>
                </div>
              </nav>
            )}
          </section>
        )}
      </div>
    </div>
  );
}
