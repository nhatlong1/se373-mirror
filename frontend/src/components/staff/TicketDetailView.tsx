"use client";

import React from "react";
import { STAFF_UI_TEXT } from "@/config/constants";
import {
  CHANNEL_LABELS_VI,
  PRIORITY_COLORS,
  PRIORITY_LABELS_VI,
  STATUS_COLORS,
  STATUS_LABELS_VI,
  StaffTicketDetailResponse,
  TicketStatus,
} from "@/types/staffTicket";
import { AgentTraceViewer } from "./AgentTraceViewer";
import { StateActionControls } from "./StateActionControls";
import { StaffReplyComposer } from "./StaffReplyComposer";
import { EmptyState } from "@/components/ui/EmptyState";
import { SkeletonCard } from "@/components/ui/Skeleton";

interface TicketDetailViewProps {
  detailResponse: StaffTicketDetailResponse | null;
  isLoading: boolean;
  isSubmitting: boolean;
  onTransition: (targetStatus: TicketStatus, note: string, notifyCustomer: boolean) => Promise<void>;
  onReply: (message: string, notifyCustomer: boolean) => Promise<void>;
  onOpenTrace?: () => void;
}

const CARD =
  "rounded-2xl border border-slate-900/[0.08] bg-white/80 p-4 shadow-glass backdrop-blur-md dark:border-white/[0.08] dark:bg-ink-900/85";

export function TicketDetailView({
  detailResponse,
  isLoading,
  isSubmitting,
  onTransition,
  onReply,
  onOpenTrace,
}: TicketDetailViewProps) {
  if (isLoading) {
    return (
      <div className="flex-1 space-y-4 overflow-y-auto p-4" aria-busy="true">
        <SkeletonCard />
        <SkeletonCard />
      </div>
    );
  }

  if (!detailResponse) {
    return (
      <div className="flex flex-1 items-center justify-center">
        <EmptyState
          title="Chọn một ticket ở danh sách bên trái để xem chi tiết và xử lý."
          hint="Ticket đang chọn sẽ hiển thị thông tin khách hàng, tiến trình xử lý và lịch sử vòng đời."
          className="motion-safe:animate-enter"
        />
      </div>
    );
  }

  const { ticket, agent_trace } = detailResponse;
  const pColor = PRIORITY_COLORS[ticket.priority] || PRIORITY_COLORS.normal;
  const sColor = STATUS_COLORS[ticket.status] || STATUS_COLORS.open;
  const channelText = ticket.channel
    ? CHANNEL_LABELS_VI[ticket.channel] || `Kênh: ${ticket.channel}`
    : null;

  return (
    <div className="flex h-full flex-1 flex-col space-y-4 overflow-y-auto p-4 motion-safe:animate-enter">
      {/* 1. Header Card */}
      <div className={CARD}>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2">
            <h1 className="font-mono text-base font-bold text-slate-900 dark:text-slate-100">
              {ticket.ticket_id}
            </h1>
            <span
              className={`rounded border px-2 py-0.5 text-xs font-semibold ${pColor.bg} ${pColor.text} ${pColor.border}`}
            >
              Mức độ: {PRIORITY_LABELS_VI[ticket.priority]}
            </span>
            <span className="rounded bg-slate-900/5 px-2 py-0.5 text-xs font-medium text-slate-600 dark:bg-white/10 dark:text-slate-300">
              {ticket.category}
            </span>
            {channelText && (
              <span className="rounded border border-indigo-500/20 bg-indigo-500/10 px-2 py-0.5 text-xs font-medium text-indigo-700 dark:text-indigo-300">
                {channelText}
              </span>
            )}
          </div>

          <span
            className={`rounded-full border px-2.5 py-1 text-xs font-semibold ${sColor.bg} ${sColor.text} ${sColor.border}`}
          >
            {STATUS_LABELS_VI[ticket.status]}
          </span>
        </div>

        {/* Priority Reason */}
        {ticket.priority_reason && (
          <div className="mt-3 text-xs italic text-slate-600 dark:text-slate-400">
            Lý do đánh giá ưu tiên: {ticket.priority_reason}
          </div>
        )}

        {/* Summary & Details */}
        <div className="space-y-1.5 pt-3">
          <h3 className="text-xs font-bold uppercase tracking-wider text-slate-600 dark:text-slate-400">
            Tóm tắt &amp; Chi tiết vấn đề
          </h3>
          <p className="text-sm font-semibold text-slate-900 dark:text-slate-100">
            {ticket.summary}
          </p>
          <div className="whitespace-pre-wrap rounded-xl border border-slate-900/[0.06] bg-slate-900/[0.03] p-3 text-xs leading-relaxed text-slate-700 dark:border-white/[0.06] dark:bg-white/[0.04] dark:text-slate-300">
            {ticket.details}
          </div>
        </div>

        <div className="mt-3 flex flex-wrap items-center gap-4 border-t border-slate-900/[0.06] pt-3 text-[11px] text-slate-600 dark:border-white/[0.06] dark:text-slate-400">
          <span>Tạo lúc: {new Date(ticket.created_at).toLocaleString("vi-VN")}</span>
          <span>Cập nhật: {new Date(ticket.updated_at).toLocaleString("vi-VN")}</span>
          <span>
            Workspace:{" "}
            <strong className="font-mono text-slate-700 dark:text-slate-300">
              {ticket.workspace_id}
            </strong>
          </span>
        </div>
      </div>

      {/* 2. Verified Customer Information (BizCare §5.3 gạch 2) */}
      <div className={CARD}>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="flex items-center gap-1.5 text-xs font-bold uppercase tracking-wider text-slate-700 dark:text-slate-300">
            <svg
              aria-hidden="true"
              fill="none"
              viewBox="0 0 24 24"
              stroke="currentColor"
              strokeWidth={2}
              className="h-4 w-4 text-emerald-600 dark:text-emerald-400"
            >
              <path
                strokeLinecap="round"
                strokeLinejoin="round"
                d="M9 12.75L11.25 15 15 9.75m-3-7.036A11.959 11.959 0 013.598 6 11.99 11.99 0 003 9.749c0 5.592 3.824 10.29 9 11.623 5.176-1.332 9-6.03 9-11.622 0-1.31-.21-2.571-.598-3.751h-.152c-3.196 0-6.1-1.248-8.25-3.285z"
              />
            </svg>
            <span>Thông tin khách hàng đã xác minh (BizCare §5.3)</span>
          </h3>
          <span className="flex items-center gap-1 text-[11px] font-medium text-emerald-600 dark:text-emerald-400">
            <svg aria-hidden="true" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2} className="h-3.5 w-3.5">
              <path strokeLinecap="round" strokeLinejoin="round" d="M4.5 12.75l6 6 9-13.5" />
            </svg>
            Đã che PII an toàn
          </span>
        </div>

        <div className="mt-3 grid grid-cols-1 gap-3 sm:grid-cols-2 md:grid-cols-3">
          <div className="rounded-xl border border-slate-900/[0.06] bg-slate-900/[0.03] p-2.5 dark:border-white/[0.06] dark:bg-white/[0.04]">
            <span className="mb-0.5 block text-[10px] font-semibold uppercase text-slate-500 dark:text-slate-400">
              Số điện thoại đã xác minh
            </span>
            <span className="font-mono text-sm font-bold text-slate-800 dark:text-slate-200">
              {ticket.customer_phone || ticket.verified_customer_info?.customer_phone || "—"}
            </span>
          </div>

          <div className="rounded-xl border border-slate-900/[0.06] bg-slate-900/[0.03] p-2.5 dark:border-white/[0.06] dark:bg-white/[0.04]">
            <span className="mb-0.5 block text-[10px] font-semibold uppercase text-slate-500 dark:text-slate-400">
              Mã đơn hàng / Lịch hẹn liên quan
            </span>
            <span className="font-mono text-sm font-bold text-indigo-600 dark:text-indigo-400">
              {ticket.related_order_or_booking ||
                ticket.verified_customer_info?.order_or_booking ||
                "Không có"}
            </span>
          </div>

          {ticket.verified_customer_info?.customer_name && (
            <div className="rounded-xl border border-slate-900/[0.06] bg-slate-900/[0.03] p-2.5 dark:border-white/[0.06] dark:bg-white/[0.04]">
              <span className="mb-0.5 block text-[10px] font-semibold uppercase text-slate-500 dark:text-slate-400">
                Tên khách hàng
              </span>
              <span className="text-sm font-medium text-slate-800 dark:text-slate-200">
                {ticket.verified_customer_info.customer_name}
              </span>
            </div>
          )}
        </div>
      </div>

      {/* 3. Lifecycle Progress Action Controls (BizCare §5.3 gạch 3; §3.6.a) */}
      <StateActionControls
        currentStatus={ticket.status}
        isSubmitting={isSubmitting}
        onTransition={onTransition}
      />

      <StaffReplyComposer
        currentStatus={ticket.status}
        isSubmitting={isSubmitting}
        onReply={onReply}
      />

      {/* 4. Agent Turn Trace (de_tai_03 §5.c; BizCare §5.3 gạch 2) */}
      <div className="flex items-center justify-between gap-2">
        <span className="font-mono text-[11px] text-slate-600 dark:text-slate-400">
          {ticket.conversation_id
            ? `${STAFF_UI_TEXT.TRACE_CONVERSATION_FILTER}: ${ticket.conversation_id}`
            : STAFF_UI_TEXT.NO_CONVERSATION}
        </span>
        {onOpenTrace && (
          <button
            type="button"
            onClick={onOpenTrace}
            className="inline-flex cursor-pointer items-center gap-1 text-xs font-medium text-indigo-600 motion-safe:transition-colors motion-safe:duration-150 hover:text-indigo-700 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500/80 dark:text-indigo-400 dark:hover:text-indigo-300"
          >
            {STAFF_UI_TEXT.OPEN_TRACE}
            <svg aria-hidden="true" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2} className="h-3.5 w-3.5">
              <path strokeLinecap="round" strokeLinejoin="round" d="M13.5 4.5L21 12l-7.5 7.5M21 12H3" />
            </svg>
          </button>
        )}
      </div>
      <AgentTraceViewer trace={agent_trace} runId={ticket.run_id} />

      {/* 5. History Timeline (DoD: history ticket ghi đúng, luồng P2-T9) */}
      <div className={CARD}>
        <h3 className="text-xs font-bold uppercase tracking-wider text-slate-700 dark:text-slate-300">
          Lịch sử vòng đời ticket ({ticket.history?.length || 0})
        </h3>

        <div className="relative mt-3 space-y-2 border-l-2 border-slate-900/[0.08] pl-4 dark:border-white/[0.08]">
          {ticket.history?.map((h, idx) => (
            <div key={idx} className="relative space-y-0.5 text-xs">
              <div className="absolute -left-[21px] top-1 h-2.5 w-2.5 rounded-full border-2 border-white bg-indigo-500 dark:border-ink-900" />
              <div className="flex items-center gap-2">
                <span className="rounded bg-slate-900/5 px-1.5 py-0.5 text-[10px] font-semibold uppercase text-slate-800 dark:bg-white/10 dark:text-slate-200">
                  {h.actor}
                </span>
                <span className="font-medium text-slate-700 dark:text-slate-300">
                  {h.action === "created"
                    ? "Tạo ticket ban đầu"
                    : h.action === "status_changed"
                    ? `Chuyển trạng thái: ${h.from_status} → ${h.to_status}`
                    : h.action === "customer_notified"
                    ? "Đã gửi thông báo cho khách hàng (P2-T9)"
                    : h.action}
                </span>
                <span className="ml-auto text-[10px] text-slate-500 dark:text-slate-400">
                  {new Date(h.at).toLocaleTimeString("vi-VN", {
                    hour: "2-digit",
                    minute: "2-digit",
                    second: "2-digit",
                  })}
                </span>
              </div>
              {h.note && (
                <div className="mt-1 rounded-lg border border-slate-900/[0.06] bg-slate-900/[0.03] p-2 text-[11px] text-slate-600 dark:border-white/[0.06] dark:bg-white/[0.04] dark:text-slate-400">
                  {h.note}
                </div>
              )}
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}
