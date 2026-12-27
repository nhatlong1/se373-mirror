"use client";
import {
  ChevronLeft,
  ChevronRight,
  RefreshCw,
  Search,
} from "lucide-react";

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { EmptyState } from "@/components/ui/EmptyState";
import { Spinner } from "@/components/ui/Spinner";
import { Button, iconTargetClasses } from "@/components/ui/Button";
import { SEARCH_SHORTCUT_LABEL } from "@/config/constants";
import { getReviewStatusLabel } from "@/config/portalLabels";
import { staffReviewService } from "@/services/staffReviewService";
import {
  ReviewDecision,
  ReviewStatus,
  StaffReview,
} from "@/types/staffReview";
import { cn } from "@/utils";
import { startVisibilityGuardedPoll } from "@/utils/visibilityPoll";
import { StaffReviewCard } from "./StaffReviewCard";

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
  const [busy, setBusy] = useState<string | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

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

  const decide = useCallback(
    async (
      review: StaffReview,
      decision: ReviewDecision,
      draftText: string,
      noteText: string
    ): Promise<boolean> => {
      const note = noteText.trim();
      // Nội dung đã đổi khác bản nháp thì "Duyệt" được hiểu là gửi bản đã sửa
      const changed = draftText.trim() !== review.draft_reply.trim();
      const effective: ReviewDecision = decision === "approve" && changed ? "edit" : decision;
      // Từ chối luôn bỏ qua bản nháp/nội dung đã sửa (reply = undefined -> null) để không bao giờ gửi nhầm cho khách
      const reply = effective === "edit" ? draftText : undefined;

      setBusy(review.review_id);
      setError(null);
      try {
        await staffReviewService.decide(workspaceId, review.review_id, effective, reply, note);
        onNotify?.(
          "success",
          effective === "reject"
            ? "Đã từ chối bản nháp."
            : effective === "edit"
            ? "Đã gửi phản hồi đã chỉnh sửa cho khách."
            : "Đã duyệt và gửi phản hồi cho khách."
        );
        await load({ ignoreEtag: true });
        return true;
      } catch (err: unknown) {
        const message = err instanceof Error ? err.message : String(err);
        setError(message);
        onNotify?.("error", message);
        return false;
      } finally {
        setBusy(null);
      }
    },
    [workspaceId, onNotify, load]
  );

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
            {visibleItems.map((r, index) => (
              <StaffReviewCard
                key={`${workspaceId}::${tab}::${r.review_id}`}
                review={r}
                workspaceId={workspaceId}
                displayNumber={pageStart + index + 1}
                isBusy={busy === r.review_id}
                onDecide={decide}
              />
            ))}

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
