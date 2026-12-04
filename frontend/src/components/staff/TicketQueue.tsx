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
}: TicketQueueProps) {
  const totalCount = tickets.length;
  return (
    <div className="flex flex-col h-full bg-white dark:bg-zinc-900 border-r border-zinc-200 dark:border-zinc-800">
      {/* Header & Search */}
      <div className="p-3.5 border-b border-zinc-200 dark:border-zinc-800 space-y-3">
        <div className="flex items-center justify-between">
          <h2 className="text-sm font-bold text-zinc-800 dark:text-zinc-100 uppercase tracking-wide">
            Hàng đợi Ticket ({totalCount})
          </h2>
          {/* Priority filter */}
          <select
            value={priorityFilter || ""}
            onChange={(e) =>
              onPriorityFilterChange((e.target.value as TicketPriority) || null)
            }
            aria-label="Lọc theo mức độ cấp thiết"
            className="text-xs bg-zinc-50 dark:bg-zinc-800 border border-zinc-200 dark:border-zinc-700 rounded-md px-2 py-1 text-zinc-700 dark:text-zinc-300 focus:outline-none focus:ring-1 focus:ring-blue-500"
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
            type="text"
            value={searchTerm}
            onChange={(e) => onSearchChange(e.target.value)}
            placeholder="Tìm theo mã ticket, SĐT, đơn hàng, nội dung..."
            className="w-full text-xs pl-8 pr-3 py-1.5 rounded-lg bg-zinc-50 dark:bg-zinc-800 border border-zinc-200 dark:border-zinc-700 text-zinc-800 dark:text-zinc-200 placeholder-zinc-400 focus:outline-none focus:ring-1 focus:ring-blue-500"
          />
          <span className="absolute left-2.5 top-2 text-zinc-400 text-xs">
            🔍
          </span>
        </div>

        {/* Status Filter Tabs */}
        <div className="flex items-center gap-1 overflow-x-auto pb-1 no-scrollbar">
          {STATUS_TABS.map((tab) => {
            const active = statusFilter === tab.id;
            return (
              <button
                key={tab.id || "all"}
                onClick={() => onStatusFilterChange(tab.id)}
                className={`px-2.5 py-1 rounded-md text-xs font-medium whitespace-nowrap transition-colors ${
                  active
                    ? "bg-blue-600 text-white shadow-sm"
                    : "text-zinc-600 dark:text-zinc-400 hover:bg-zinc-100 dark:hover:bg-zinc-800"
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
      <div className="flex-1 overflow-y-auto divide-y divide-zinc-100 dark:divide-zinc-800/60">
        {isLoading ? (
          <div className="p-8 text-center text-xs text-zinc-500">
            Đang tải danh sách ticket...
          </div>
        ) : tickets.length === 0 ? (
          <div className="p-8 text-center text-xs text-zinc-400">
            Không tìm thấy ticket nào phù hợp với bộ lọc.
          </div>
        ) : (
          tickets.map((t) => {
            const isSelected = selectedTicketId === t.ticket_id;
            const pColor = PRIORITY_COLORS[t.priority] || PRIORITY_COLORS.normal;
            const sColor = STATUS_COLORS[t.status] || STATUS_COLORS.open;
            const channelText = t.channel
              ? CHANNEL_LABELS_VI[t.channel] || `Kênh: ${t.channel}`
              : null;

            return (
              <div
                key={t.ticket_id}
                onClick={() => onSelectTicket(t.ticket_id)}
                className={`p-3 cursor-pointer transition-colors ${
                  isSelected
                    ? "bg-blue-50/70 dark:bg-blue-950/30 border-l-4 border-l-blue-600"
                    : "hover:bg-zinc-50 dark:hover:bg-zinc-850"
                }`}
              >
                {/* Header line */}
                <div className="flex items-center justify-between gap-1 mb-1">
                  <div className="flex items-center gap-1.5">
                    <span className="font-mono text-xs font-bold text-zinc-800 dark:text-zinc-200">
                      {t.ticket_id}
                    </span>
                    <span
                      className={`text-[10px] px-1.5 py-0.2 rounded font-semibold border ${pColor.bg} ${pColor.text} ${pColor.border}`}
                    >
                      {PRIORITY_LABELS_VI[t.priority] || t.priority}
                    </span>
                  </div>

                  <span
                    className={`text-[10px] px-2 py-0.5 rounded-full font-medium border ${sColor.bg} ${sColor.text} ${sColor.border}`}
                  >
                    {STATUS_LABELS_VI[t.status] || t.status}
                  </span>
                </div>

                {/* Summary */}
                <p className="text-xs font-medium text-zinc-900 dark:text-zinc-100 line-clamp-2 mb-1.5">
                  {t.summary}
                </p>

                {/* Footer metadata */}
                <div className="flex items-center justify-between text-[11px] text-zinc-500">
                  <div className="flex items-center gap-2">
                    <span className="font-mono">{t.customer_phone}</span>
                    {channelText && (
                      <span className="px-1.5 py-0.2 rounded bg-indigo-50 dark:bg-indigo-950/50 border border-indigo-200 dark:border-indigo-800/70 text-[10px] font-medium text-indigo-700 dark:text-indigo-300">
                        {channelText}
                      </span>
                    )}
                    {t.related_order_or_booking && (
                      <span className="px-1.5 py-0.2 rounded bg-zinc-100 dark:bg-zinc-800 font-mono text-[10px] text-zinc-700 dark:text-zinc-300">
                        {t.related_order_or_booking}
                      </span>
                    )}
                  </div>
                  <span className="text-[10px] text-zinc-400">
                    {new Date(t.updated_at).toLocaleTimeString("vi-VN", {
                      hour: "2-digit",
                      minute: "2-digit",
                    })}
                  </span>
                </div>
              </div>
            );
          })
        )}
      </div>
    </div>
  );
}
