"use client";
import { AlertTriangle, ChevronDown, ChevronLeft, ChevronRight, RefreshCw, Search } from "lucide-react";

import React, { useMemo, useRef } from "react";
import {
  PRIORITY_LABELS_VI,
  STATUS_LABELS_VI,
  StaffTicketSummary,
  TicketPriority,
  TicketStatus,
} from "@/types/staffTicket";
import { SEARCH_SHORTCUT_LABEL, STAFF_UI_TEXT } from "@/config/constants";
import { Badge } from "@/components/ui/Badge";
import { iconTargetClasses, MIN_TARGET_SIZE_CLASSES } from "@/components/ui/Button";
import { EmptyState } from "@/components/ui/EmptyState";
import { LiveBanner } from "@/components/ui/LiveBanner";
import { SkeletonLine } from "@/components/ui/Skeleton";
import { SrLiveRegion } from "@/components/ui/SrLiveRegion";
import { cn } from "@/utils";

interface TicketQueueProps {
  tickets: StaffTicketSummary[];
  selectedTicketId: string | null;
  onSelectTicket: (ticketId: string) => void;
  statusFilter: TicketStatus | null;
  onStatusFilterChange: (status: TicketStatus | null) => void;
  priorityFilter: TicketPriority | null;
  onPriorityFilterChange: (priority: TicketPriority | null) => void;
  searchTerm: string;
  onSearchChange: (search: string) => void;
  isLoading: boolean;
  counts?: Partial<Record<TicketStatus, number>>;
  searchInputRef?: React.RefObject<HTMLInputElement | null>;
  onRefresh?: () => void;
  errorMessage?: string | null;
  totalCount?: number;
  offset?: number;
  pageSize?: number;
  onPageChange?: (nextOffset: number) => void;
}

const STATUS_TABS: Array<{ id: TicketStatus | null; label: string }> = [
  { id: null, label: "Tất cả" },
  { id: "open", label: "Mới" },
  { id: "in_progress", label: "Đang xử lý" },
  { id: "waiting_customer", label: "Chờ khách" },
  { id: "resolved", label: "Đã giải quyết" },
  { id: "closed", label: "Đã đóng" },
];

const PRIORITIES: Array<{ id: TicketPriority | null; label: string }> = [
  { id: null, label: "Mọi mức độ" },
  { id: "urgent", label: "Cấp thiết" },
  { id: "high", label: "Cao" },
  { id: "normal", label: "Bình thường" },
  { id: "low", label: "Thấp" },
];

/** Minimal status cue: colour the label text, no chip. */
const STATUS_TEXT_COLOR: Record<TicketStatus, string> = {
  open: "text-status-info",
  in_progress: "text-accent-ink",
  waiting_customer: "text-status-high",
  resolved: "text-status-success",
  closed: "text-ink-mute",
};

/**
 * Glanceable timestamp: "Vừa xong", "12 phút", "14:05" (today),
 * "Hôm qua", "03/01" (older).
 */
function formatQueueTime(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "";
  const now = new Date();
  const diffMs = now.getTime() - date.getTime();
  if (diffMs >= 0 && diffMs < 60_000) return "Vừa xong";
  if (diffMs >= 0 && diffMs < 60 * 60_000) {
    return `${Math.floor(diffMs / 60_000)} phút`;
  }
  const startOfDay = (d: Date) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
  const days = Math.round((startOfDay(now) - startOfDay(date)) / 86_400_000);
  if (days <= 0) {
    return date.toLocaleTimeString("vi-VN", { hour: "2-digit", minute: "2-digit" });
  }
  if (days === 1) return "Hôm qua";
  return date.toLocaleDateString("vi-VN", { day: "2-digit", month: "2-digit" });
}

const TOTAL_KEY = "__total";

export function TicketQueue({
  tickets,
  selectedTicketId,
  onSelectTicket,
  statusFilter,
  onStatusFilterChange,
  priorityFilter,
  onPriorityFilterChange,
  searchTerm,
  onSearchChange,
  isLoading,
  counts = {},
  searchInputRef,
  onRefresh,
  errorMessage,
  totalCount,
  offset = 0,
  pageSize = 50,
  onPageChange,
}: TicketQueueProps) {
  const sortedTickets = useMemo(
    () => [...tickets].sort((a, b) => new Date(b.created_at).getTime() - new Date(a.created_at).getTime()),
    [tickets]
  );
  const rowButtonRefs = useRef<Array<HTMLButtonElement | null>>([]);
  const effectiveTotalCount = totalCount ?? sortedTickets.length;
  const showPagination = effectiveTotalCount > pageSize && Boolean(onPageChange);
  const rangeStart = effectiveTotalCount === 0 ? 0 : Math.min(offset + 1, effectiveTotalCount);
  const rangeEnd = Math.min(offset + pageSize, effectiveTotalCount);
  const hasPrev = offset > 0;
  const hasNext = offset + pageSize < effectiveTotalCount;

  const handleRowKeyDown = (event: React.KeyboardEvent<HTMLButtonElement>, index: number) => {
    if (sortedTickets.length === 0) return;
    let nextIndex: number | null = null;
    if (event.key === "ArrowDown") {
      nextIndex = Math.min(index + 1, sortedTickets.length - 1);
    } else if (event.key === "ArrowUp") {
      nextIndex = Math.max(index - 1, 0);
    } else if (event.key === "Home") {
      nextIndex = 0;
    } else if (event.key === "End") {
      nextIndex = sortedTickets.length - 1;
    }
    if (nextIndex === null) return;
    event.preventDefault();
    const targetButton = rowButtonRefs.current[nextIndex];
    targetButton?.focus();
    targetButton?.scrollIntoView?.({ block: "nearest" });
    onSelectTicket(sortedTickets[nextIndex].ticket_id);
  };
  const totalInCounts = Object.values(counts).reduce((sum, n) => sum + (n ?? 0), 0);

  const filtersActive = statusFilter !== null || priorityFilter !== null || searchTerm.trim() !== "";
  const resetFilters = () => {
    onStatusFilterChange(null);
    onPriorityFilterChange(null);
    onSearchChange("");
  };

  return (
    <section
      aria-label="Hàng đợi ticket"
      className="flex h-full min-h-0 flex-1 flex-col border-r border-edgeHair bg-surface"
    >
      {/* Header: title + priority | search | status chips */}
      <div className="shrink-0 space-y-2.5 border-b border-edgeHair bg-surface px-3.5 pb-2.5 pt-3">
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-1.5">
            <h2 className="text-[13px] font-semibold tracking-tight text-ink">
              Hàng đợi Ticket ({effectiveTotalCount})
            </h2>
            {onRefresh && (
              <button
                type="button"
                onClick={onRefresh}
                disabled={isLoading}
                title="Làm mới danh sách ticket"
                aria-label="Làm mới danh sách ticket"
                className="inline-flex h-6 w-6 cursor-pointer items-center justify-center rounded-md text-ink-mute transition-colors hover:bg-surface-subtle hover:text-ink disabled:cursor-wait disabled:opacity-50"
              >
                <RefreshCw
                  className={cn("h-3.5 w-3.5", isLoading && "animate-spin")}
                  strokeWidth={2}
                  aria-hidden="true"
                />
              </button>
            )}
          </div>
          <div className="flex items-center gap-1">
            {filtersActive && (
              <button
                type="button"
                onClick={resetFilters}
                className="cursor-pointer rounded px-1.5 py-0.5 text-[11.5px] font-medium text-ink-mute motion-safe:transition-colors motion-safe:duration-150 hover:text-ink bizcare-focus"
              >
                Xoá lọc
              </button>
            )}
            <label className="relative">
              <span className="sr-only">Lọc theo mức độ cấp thiết</span>
              <select
                value={priorityFilter || ""}
                onChange={(e) =>
                  onPriorityFilterChange((e.target.value as TicketPriority) || null)
                }
                aria-label="Lọc theo mức độ cấp thiết"
                className={cn(
                  "h-7 cursor-pointer appearance-none rounded-md border py-0.5 pl-2 pr-6 text-[11.5px] font-medium motion-safe:transition-colors motion-safe:duration-150 bizcare-focus",
                  priorityFilter
                    ? "border-edgeHair bg-surface-subtle text-ink"
                    : "border-transparent bg-transparent text-ink-soft hover:border-edgeHair hover:bg-surface-subtle/60 hover:text-ink"
                )}
              >
                {PRIORITIES.map((p) => (
                  <option key={p.id || "all"} value={p.id || ""}>
                    {p.label}
                  </option>
                ))}
              </select>
              <ChevronDown className="pointer-events-none absolute right-1.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-ink-mute" aria-hidden="true" />
            </label>
          </div>
        </div>

        {/* Search */}
        <div className="relative">
          <input
            ref={searchInputRef}
            type="search"
            value={searchTerm}
            onChange={(e) => onSearchChange(e.target.value)}
            placeholder="Tìm mã ticket, SĐT, đơn hàng, nội dung..."
            aria-label="Tìm kiếm ticket"
            className="h-8 w-full cursor-text rounded-md border border-edgeControl bg-surface-subtle/50 pl-8 pr-10 text-[12.5px] text-ink placeholder:text-ink-mute motion-safe:transition-colors motion-safe:duration-150 hover:border-edgeStrong focus-visible:border-accent focus-visible:bg-surface bizcare-focus [&::-webkit-search-cancel-button]:appearance-none"
          />
          <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-ink-mute" strokeWidth={1.75} aria-hidden="true" />
          {searchTerm ? (
            <button
              type="button"
              onClick={() => onSearchChange("")}
              aria-label="Xoá từ khoá tìm kiếm"
              className={iconTargetClasses(
                "absolute right-1 top-1/2 h-6 w-6 -translate-y-1/2 cursor-pointer rounded text-ink-mute motion-safe:transition-colors motion-safe:duration-150 hover:bg-surface hover:text-ink bizcare-focus"
              )}
            >
              ×
            </button>
          ) : (
            <kbd
              aria-hidden="true"
              className="pointer-events-none absolute right-1.5 top-1/2 -translate-y-1/2 rounded border border-edgeHair bg-surface px-1 py-0.5 font-mono text-[10px] font-medium text-ink-mute"
            >
              {SEARCH_SHORTCUT_LABEL}
            </kbd>
          )}
        </div>

        {/* Status filter: quiet text chips, colour lives on the row labels */}
        <div className="flex flex-wrap items-center gap-1" role="group" aria-label="Lọc theo trạng thái">
          {STATUS_TABS.map((tab) => {
            const active = statusFilter === tab.id;
            const count =
              tab.id === null
                ? totalInCounts > 0
                  ? totalInCounts
                  : undefined
                : counts[tab.id];
            return (
              <button
                key={tab.id || TOTAL_KEY}
                type="button"
                aria-pressed={active}
                onClick={() => onStatusFilterChange(tab.id)}
                className={cn(
                  "inline-flex cursor-pointer items-center gap-1 whitespace-nowrap rounded-md px-2 py-1 text-[11.5px] leading-4 motion-safe:transition-colors motion-safe:duration-150 bizcare-focus",
                  active
                    ? "bg-surface-subtle font-semibold text-ink"
                    : "bg-transparent font-medium text-ink-mute hover:bg-surface-subtle/60 hover:text-ink"
                )}
              >
                {tab.label}
                {count !== undefined && (
                  <span
                    className={cn(
                      "tabular-nums text-[11px]",
                      active ? "text-ink-soft" : "text-ink-mute/75"
                    )}
                  >
                    ({count})
                  </span>
                )}
              </button>
            );
          })}
        </div>
      </div>

      {/* List */}
      <div
        className="bizcare-scroll min-h-0 flex-1 overflow-y-auto [scrollbar-gutter:stable]"
        aria-busy={isLoading}
      >
        <SrLiveRegion message={isLoading ? "Đang tải danh sách ticket..." : ""} />
        {isLoading ? (
          <div className="divide-y divide-edgeHair" aria-busy="true" aria-label="Đang tải danh sách ticket...">
            {[0, 1, 2, 3].map((i) => (
              <div key={i} className="space-y-2 px-4 py-3">
                <div className="flex items-center justify-between gap-3">
                  <SkeletonLine className="h-2.5 w-16" />
                  <SkeletonLine className="h-2.5 w-10" />
                </div>
                <SkeletonLine className="w-4/5" />
                <SkeletonLine className="h-2.5 w-2/3" />
              </div>
            ))}
          </div>
        ) : tickets.length === 0 && errorMessage ? (
          <div className="px-4 py-6">
            <LiveBanner tone="error" className="space-y-3 p-4">
              <div className="flex items-start gap-2.5">
                <AlertTriangle
                  className="mt-0.5 h-4 w-4 shrink-0"
                  strokeWidth={2}
                  aria-hidden="true"
                />
                <div className="min-w-0 space-y-1">
                  <p className="text-[13px] font-semibold leading-snug">
                    {STAFF_UI_TEXT.QUEUE_ERROR_TITLE}
                  </p>
                  <p className="break-words text-[12px] leading-relaxed opacity-90">
                    {errorMessage}
                  </p>
                </div>
              </div>
              {onRefresh && (
                <div>
                  <button
                    type="button"
                    onClick={onRefresh}
                    disabled={isLoading}
                    className="inline-flex h-8 cursor-pointer items-center gap-1.5 rounded-md border border-status-urgent/35 bg-surface px-3 text-[12px] font-medium text-status-urgent motion-safe:transition-colors motion-safe:duration-150 hover:bg-status-urgent/10 disabled:cursor-wait disabled:opacity-50 bizcare-focus"
                  >
                    <RefreshCw className="h-3.5 w-3.5" strokeWidth={2} aria-hidden="true" />
                    {STAFF_UI_TEXT.QUEUE_RETRY}
                  </button>
                </div>
              )}
            </LiveBanner>
          </div>
        ) : tickets.length === 0 ? (
          <EmptyState
            title="Không tìm thấy ticket nào phù hợp với bộ lọc."
            hint="Hãy thử đổi trạng thái, mức độ ưu tiên hoặc từ khóa tìm kiếm."
            action={
              filtersActive ? (
                <button
                  type="button"
                  onClick={resetFilters}
                  className="cursor-pointer rounded-md border border-edgeHair bg-surface px-3 py-1.5 text-[12px] font-medium text-ink motion-safe:transition-colors motion-safe:duration-150 hover:border-edgeStrong bizcare-focus"
                >
                  Xoá lọc
                </button>
              ) : undefined
            }
          />
        ) : (
          <>
            {errorMessage && (
              <div className="border-b border-edgeHair px-3.5 py-2.5">
                <LiveBanner
                  tone="error"
                  className="flex items-start justify-between gap-2.5 px-3 py-2 text-[12px]"
                >
                  <div className="flex min-w-0 items-start gap-2">
                    <AlertTriangle
                      className="mt-0.5 h-3.5 w-3.5 shrink-0"
                      strokeWidth={2}
                      aria-hidden="true"
                    />
                    <p className="min-w-0 break-words leading-snug">{errorMessage}</p>
                  </div>
                  {onRefresh && (
                    <button
                      type="button"
                      onClick={onRefresh}
                      disabled={isLoading}
                      className={cn(
                        "inline-flex shrink-0 cursor-pointer items-center rounded px-1.5 py-0.5 text-[12px] font-semibold underline underline-offset-2 motion-safe:transition-opacity motion-safe:duration-150 hover:opacity-80 disabled:cursor-wait disabled:opacity-50 bizcare-focus",
                        MIN_TARGET_SIZE_CLASSES
                      )}
                    >
                      {STAFF_UI_TEXT.QUEUE_RETRY}
                    </button>
                  )}
                </LiveBanner>
              </div>
            )}
            <ul aria-label="Danh sách ticket" className="divide-y divide-edgeHair">
            {sortedTickets.map((t, index) => {
              const isSelected = selectedTicketId === t.ticket_id;
              const showPriorityBadge = t.priority === "urgent" || t.priority === "high";

              return (
                <li key={t.ticket_id}>
                  <button
                    ref={(el) => {
                      rowButtonRefs.current[index] = el;
                    }}
                    type="button"
                    aria-current={isSelected ? "true" : undefined}
                    onClick={() => onSelectTicket(t.ticket_id)}
                    onKeyDown={(e) => handleRowKeyDown(e, index)}
                    className={cn(
                      "group relative block w-full cursor-pointer px-4 py-3 text-left bizcare-focus-inset motion-safe:transition-colors motion-safe:duration-150",
                      isSelected ? "bg-accent/10" : "bg-transparent hover:bg-surface-subtle/50"
                    )}
                  >
                    {/* Zero-shift selection rail: overlays, never shifts text. */}
                    <span
                      aria-hidden="true"
                      className={cn(
                        "absolute inset-y-0 left-0 w-[2px] motion-safe:transition-colors motion-safe:duration-150",
                        isSelected ? "bg-accent" : "bg-transparent"
                      )}
                    />

                    <span className="flex items-center justify-between gap-2">
                      <span className="flex min-w-0 items-center gap-1.5">
                        {showPriorityBadge && (
                          <Badge variant={t.priority === "urgent" ? "danger" : "warning"}>
                            {PRIORITY_LABELS_VI[t.priority]}
                          </Badge>
                        )}
                        <span
                          className={cn(
                            "truncate font-mono text-[11.5px] font-medium tabular-nums",
                            isSelected ? "text-ink-soft" : "text-ink-mute"
                          )}
                        >
                          {t.ticket_id}
                        </span>
                      </span>
                      <span className="shrink-0 text-[11px] tabular-nums text-ink-mute">
                        {formatQueueTime(t.updated_at)}
                      </span>
                    </span>

                    <span
                      className={cn(
                        "mt-1 block line-clamp-2 text-[13px] leading-[1.4]",
                        isSelected ? "font-semibold text-ink" : "font-medium text-ink"
                      )}
                    >
                      {t.summary}
                    </span>

                    <span className="mt-1.5 flex min-w-0 items-center gap-1.5 text-[11.5px] text-ink-mute">
                      <span
                        className={cn(
                          "shrink-0 font-medium",
                          STATUS_TEXT_COLOR[t.status] ?? "text-ink-soft"
                        )}
                      >
                        {STATUS_LABELS_VI[t.status] || t.status}
                      </span>
                      <span aria-hidden="true">·</span>
                      <span className="truncate tabular-nums text-ink-soft">{t.customer_phone}</span>
                      {t.related_order_or_booking && (
                        <>
                          <span aria-hidden="true">·</span>
                          <span className="shrink-0 font-mono text-[11px] text-ink-mute">
                            {t.related_order_or_booking}
                          </span>
                        </>
                      )}
                    </span>
                  </button>
                </li>
              );
            })}
            </ul>
          </>
        )}
      </div>

      {showPagination && onPageChange && (
        <nav
          aria-label="Phân trang hàng đợi ticket"
          className="flex shrink-0 items-center justify-between gap-2 border-t border-edgeHair bg-surface px-3.5 py-2 text-[11.5px] text-ink-soft"
        >
          <span className="tabular-nums">
            {rangeStart}–{rangeEnd} / {effectiveTotalCount}
          </span>
          <div className="flex items-center gap-1">
            <button
              type="button"
              disabled={isLoading || !hasPrev}
              onClick={() => onPageChange(Math.max(0, offset - pageSize))}
              aria-label="Trang trước"
              className="inline-flex h-7 cursor-pointer items-center gap-0.5 rounded-md border border-edgeHair bg-surface px-2 text-[11.5px] font-medium text-ink motion-safe:transition-colors motion-safe:duration-150 hover:border-edgeStrong hover:bg-surface-subtle disabled:cursor-not-allowed disabled:opacity-45 bizcare-focus"
            >
              <ChevronLeft className="h-3.5 w-3.5" strokeWidth={1.8} aria-hidden="true" />
              <span>Trước</span>
            </button>
            <button
              type="button"
              disabled={isLoading || !hasNext}
              onClick={() => onPageChange(offset + pageSize)}
              aria-label="Trang sau"
              className="inline-flex h-7 cursor-pointer items-center gap-0.5 rounded-md border border-edgeHair bg-surface px-2 text-[11.5px] font-medium text-ink motion-safe:transition-colors motion-safe:duration-150 hover:border-edgeStrong hover:bg-surface-subtle disabled:cursor-not-allowed disabled:opacity-45 bizcare-focus"
            >
              <span>Sau</span>
              <ChevronRight className="h-3.5 w-3.5" strokeWidth={1.8} aria-hidden="true" />
            </button>
          </div>
        </nav>
      )}
    </section>
  );
}

/** Kept for callers that would otherwise import an unused type. */
export type { TicketQueueProps };
