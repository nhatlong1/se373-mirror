"use client";

import React from "react";
import {
  CHANNEL_LABELS_VI,
  PRIORITY_COLORS,
  PRIORITY_LABELS_VI,
  STATUS_COLORS,
  STATUS_LABELS_VI,
  StaffTicketSummary,
  TicketPriority,
  TicketStatus,
} from "@/types/staffTicket";
import { SEARCH_SHORTCUT_LABEL } from "@/config/constants";
import { EmptyState } from "@/components/ui/EmptyState";
import { SkeletonCard } from "@/components/ui/Skeleton";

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
}: TicketQueueProps) {
  const totalCount = tickets.length;
  return (
    <div className="flex h-full flex-col border-r border-slate-900/[0.08] bg-white/70 backdrop-blur-md dark:border-white/[0.08] dark:bg-ink-900/60">
      {/* Header & Search */}
      <div className="space-y-3 border-b border-slate-900/[0.06] p-3.5 dark:border-white/[0.06]">
        <div className="flex items-center justify-between gap-2">
          <h2 className="text-sm font-bold uppercase tracking-wide text-slate-800 dark:text-slate-100">
            Hàng đợi Ticket ({totalCount})
          </h2>
          {/* Priority filter */}
          <select
            value={priorityFilter || ""}
            onChange={(e) =>
              onPriorityFilterChange((e.target.value as TicketPriority) || null)
            }
            aria-label="Lọc theo mức độ cấp thiết"
            className="cursor-pointer rounded-lg border border-slate-200 bg-white/90 px-2 py-1 text-xs text-slate-700 motion-safe:transition-[border-color,box-shadow] motion-safe:duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500/80 dark:border-white/10 dark:bg-ink-850/90 dark:text-slate-300"
          >
            {PRIORITIES.map((p) => (
              <option key={p.id || "all"} value={p.id || ""}>
                {p.label}
              </option>
            ))}
          </select>
        </div>

        {/* Search input */}
        <div className="relative">
          <input
            ref={searchInputRef}
            type="text"
            value={searchTerm}
            onChange={(e) => onSearchChange(e.target.value)}
            placeholder="Tìm theo mã ticket, SĐT, đơn hàng, nội dung..."
            className="w-full cursor-text rounded-xl border border-slate-200 bg-white/90 py-1.5 pl-8 pr-14 text-xs text-slate-800 placeholder:text-slate-400 motion-safe:transition-[border-color,box-shadow] motion-safe:duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500/80 dark:border-white/10 dark:bg-ink-850/90 dark:text-slate-200"
          />
          <svg
            aria-hidden="true"
            fill="none"
            viewBox="0 0 24 24"
            stroke="currentColor"
            strokeWidth={2}
            className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-slate-400"
          >
            <path strokeLinecap="round" strokeLinejoin="round" d="M21 21l-4.35-4.35m1.6-5.4a7 7 0 11-14 0 7 7 0 0114 0z" />
          </svg>
          <kbd
            aria-hidden="true"
            className="pointer-events-none absolute right-2 top-1/2 -translate-y-1/2 rounded border border-slate-300/80 bg-white/80 px-1.5 py-0.5 font-mono text-[10px] font-semibold text-slate-500 dark:border-white/15 dark:bg-ink-850 dark:text-slate-400"
          >
            {SEARCH_SHORTCUT_LABEL}
          </kbd>
        </div>

        {/* Status Filter Tabs */}
        <div className="no-scrollbar flex items-center gap-1 overflow-x-auto pb-1">
          {STATUS_TABS.map((tab) => {
            const active = statusFilter === tab.id;
            return (
              <button
                key={tab.id || "all"}
                type="button"
                onClick={() => onStatusFilterChange(tab.id)}
                className={`cursor-pointer whitespace-nowrap rounded-lg px-2.5 py-1 text-xs font-medium motion-safe:transition-colors motion-safe:duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500/80 ${
                  active
                    ? "bg-indigo-500 text-white shadow-sm"
                    : "text-slate-600 hover:bg-slate-900/5 dark:text-slate-400 dark:hover:bg-white/5"
                }`}
              >
                {tab.label}
                {tab.id
                  ? counts[tab.id] !== undefined && (
                      <span className="ml-1 opacity-75"> ({counts[tab.id]})</span>
                    )
                  : Object.keys(counts).length > 0 && (
                      <span className="ml-1 opacity-75">
                        {" "}({Object.values(counts).reduce((sum, n) => sum + (n ?? 0), 0)})
                      </span>
                    )}
              </button>
            );
          })}
        </div>
      </div>

      {/* Ticket List */}
      <div className="flex-1 overflow-y-auto">
        {isLoading ? (
          <div className="space-y-2 p-3" aria-busy="true" aria-label="Đang tải danh sách ticket...">
            {[0, 1, 2].map((i) => (
              <SkeletonCard key={i} />
            ))}
          </div>
        ) : tickets.length === 0 ? (
          <EmptyState
            title="Không tìm thấy ticket nào phù hợp với bộ lọc."
            hint="Hãy thử đổi trạng thái, mức độ ưu tiên hoặc từ khóa tìm kiếm."
          />
        ) : (
          <div className="divide-y divide-slate-900/[0.05] dark:divide-white/[0.06]" role="listbox" aria-label="Danh sách ticket">
            {tickets.map((t, index) => {
              const isSelected = selectedTicketId === t.ticket_id;
              const pColor = PRIORITY_COLORS[t.priority] || PRIORITY_COLORS.normal;
              const sColor = STATUS_COLORS[t.status] || STATUS_COLORS.open;
              const channelText = t.channel
                ? CHANNEL_LABELS_VI[t.channel] || `Kênh: ${t.channel}`
                : null;

              return (
                <div
                  key={t.ticket_id}
                  role="option"
                  aria-selected={isSelected}
                  tabIndex={0}
                  onClick={() => onSelectTicket(t.ticket_id)}
                  onKeyDown={(event) => {
                    if (event.key === "Enter" || event.key === " ") {
                      event.preventDefault();
                      onSelectTicket(t.ticket_id);
                    }
                  }}
                  style={{ animationDelay: `${index * 40}ms` }}
                  className={`cursor-pointer p-3 motion-safe:animate-enter motion-safe:transition-colors motion-safe:duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-indigo-500/80 ${
                    isSelected
                      ? "border-l-2 border-l-indigo-500 bg-indigo-500/10"
                      : "border-l-2 border-l-transparent hover:bg-slate-900/[0.03] dark:hover:bg-white/[0.04]"
                  }`}
                >
                  {/* Header line */}
                  <div className="mb-1 flex items-center justify-between gap-1">
                    <div className="flex items-center gap-1.5">
                      <span className="font-mono text-xs font-bold text-slate-800 dark:text-slate-200">
                        {t.ticket_id}
                      </span>
                      <span
                        className={`rounded border px-1.5 py-0.5 text-[10px] font-semibold ${pColor.bg} ${pColor.text} ${pColor.border}`}
                      >
                        {PRIORITY_LABELS_VI[t.priority] || t.priority}
                      </span>
                    </div>

                    <span
                      className={`rounded-full border px-2 py-0.5 text-[10px] font-medium ${sColor.bg} ${sColor.text} ${sColor.border}`}
                    >
                      {STATUS_LABELS_VI[t.status] || t.status}
                    </span>
                  </div>

                  {/* Summary */}
                  <p className="mb-1.5 line-clamp-2 text-xs font-medium text-slate-900 dark:text-slate-100">
                    {t.summary}
                  </p>

                  {/* Footer metadata */}
                  <div className="flex items-center justify-between text-[11px] text-slate-600 dark:text-slate-400">
                    <div className="flex items-center gap-2 overflow-hidden">
                      <span className="font-mono">{t.customer_phone}</span>
                      {channelText && (
                        <span className="rounded border border-indigo-500/20 bg-indigo-500/10 px-1.5 py-0.5 text-[10px] font-medium text-indigo-700 dark:text-indigo-300">
                          {channelText}
                        </span>
                      )}
                      {t.related_order_or_booking && (
                        <span className="truncate rounded bg-slate-900/5 px-1.5 py-0.5 font-mono text-[10px] text-slate-700 dark:bg-white/10 dark:text-slate-300">
                          {t.related_order_or_booking}
                        </span>
                      )}
                    </div>
                    <span className="shrink-0 text-[10px] text-slate-500 dark:text-slate-400">
                      {new Date(t.updated_at).toLocaleTimeString("vi-VN", {
                        hour: "2-digit",
                        minute: "2-digit",
                      })}
                    </span>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
}
