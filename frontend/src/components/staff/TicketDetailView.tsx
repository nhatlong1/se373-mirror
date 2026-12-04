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

interface TicketDetailViewProps {
  detailResponse: StaffTicketDetailResponse | null;
  isLoading: boolean;
  isSubmitting: boolean;
  onTransition: (targetStatus: TicketStatus, note: string, notifyCustomer: boolean) => Promise<void>;
  onReply: (message: string, notifyCustomer: boolean) => Promise<void>;
  onOpenTrace?: () => void;
}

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
      <div className="flex-1 flex items-center justify-center p-8 text-xs text-zinc-500">
        Đang tải chi tiết ticket...
      </div>
    );
  }

  if (!detailResponse) {
    return (
      <div className="flex-1 flex flex-col items-center justify-center p-8 text-center text-zinc-400">
        <div className="w-12 h-12 rounded-full bg-zinc-100 dark:bg-zinc-800 flex items-center justify-center text-2xl mb-2">
          🎫
        </div>
        <p className="text-xs">
          Chọn một ticket ở danh sách bên trái để xem chi tiết và xử lý.
        </p>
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
    <div className="flex-1 flex flex-col h-full overflow-y-auto bg-zinc-50/50 dark:bg-zinc-950 p-4 space-y-4">
      {/* 1. Header Card */}
      <div className="p-4 rounded-xl bg-white dark:bg-zinc-900 border border-zinc-200 dark:border-zinc-800 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2 flex-wrap">
            <h1 className="text-base font-bold text-zinc-900 dark:text-zinc-100 font-mono">
              {ticket.ticket_id}
            </h1>
            <span
              className={`text-xs px-2 py-0.5 rounded font-semibold border ${pColor.bg} ${pColor.text} ${pColor.border}`}
            >
              Mức độ: {PRIORITY_LABELS_VI[ticket.priority]}
            </span>
            <span className="text-xs px-2 py-0.5 rounded bg-zinc-100 dark:bg-zinc-800 text-zinc-600 dark:text-zinc-300 font-medium">
              {ticket.category}
            </span>
            {channelText && (
              <span className="text-xs px-2 py-0.5 rounded bg-indigo-50 dark:bg-indigo-950/50 text-indigo-700 dark:text-indigo-300 border border-indigo-200 dark:border-indigo-800 font-medium">
                {channelText}
              </span>
            )}
          </div>

          <span
            className={`text-xs px-2.5 py-1 rounded-full font-semibold border ${sColor.bg} ${sColor.text} ${sColor.border}`}
          >
            {STATUS_LABELS_VI[ticket.status]}
          </span>
        </div>

        {/* Priority Reason */}
        {ticket.priority_reason && (
          <div className="text-xs text-zinc-600 dark:text-zinc-400 italic">
            Lý do đánh giá ưu tiên: {ticket.priority_reason}
          </div>
        )}

        {/* Summary & Details */}
        <div className="space-y-1.5 pt-1">
          <h3 className="text-xs font-bold uppercase tracking-wider text-zinc-500 dark:text-zinc-400">
            Tóm tắt & Chi tiết vấn đề
          </h3>
          <p className="text-sm font-semibold text-zinc-900 dark:text-zinc-100">
            {ticket.summary}
          </p>
          <div className="p-3 rounded-lg bg-zinc-50 dark:bg-zinc-800/40 border border-zinc-200/80 dark:border-zinc-800 text-xs text-zinc-700 dark:text-zinc-300 whitespace-pre-wrap leading-relaxed">
            {ticket.details}
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-4 text-[11px] text-zinc-400 pt-1 border-t border-zinc-100 dark:border-zinc-800">
          <span>Tạo lúc: {new Date(ticket.created_at).toLocaleString("vi-VN")}</span>
          <span>Cập nhật: {new Date(ticket.updated_at).toLocaleString("vi-VN")}</span>
          <span>Workspace: <strong className="text-zinc-600 dark:text-zinc-300">{ticket.workspace_id}</strong></span>
        </div>
      </div>

      {/* 2. Verified Customer Information (BizCare §5.3 gạch 2) */}
      <div className="p-4 rounded-xl bg-white dark:bg-zinc-900 border border-zinc-200 dark:border-zinc-800 space-y-2.5">
        <div className="flex items-center justify-between">
          <h3 className="text-xs font-bold uppercase tracking-wider text-zinc-700 dark:text-zinc-300 flex items-center gap-1.5">
            <span>🛡️</span>
            <span>Thông tin khách hàng đã xác minh (BizCare §5.3)</span>
          </h3>
          <span className="text-[11px] text-emerald-600 dark:text-emerald-400 font-medium">
            ✓ Đã che PII an toàn
          </span>
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-2 md:grid-cols-3 gap-3">
          <div className="p-2.5 rounded-lg bg-zinc-50 dark:bg-zinc-800/50 border border-zinc-200/80 dark:border-zinc-800">
            <span className="text-[10px] uppercase font-semibold text-zinc-400 block mb-0.5">
              Số điện thoại đã xác minh
            </span>
            <span className="font-mono text-sm font-bold text-zinc-800 dark:text-zinc-200">
              {ticket.customer_phone || ticket.verified_customer_info?.customer_phone || "—"}
            </span>
          </div>

          <div className="p-2.5 rounded-lg bg-zinc-50 dark:bg-zinc-800/50 border border-zinc-200/80 dark:border-zinc-800">
            <span className="text-[10px] uppercase font-semibold text-zinc-400 block mb-0.5">
              Mã đơn hàng / Lịch hẹn liên quan
            </span>
            <span className="font-mono text-sm font-bold text-blue-600 dark:text-blue-400">
              {ticket.related_order_or_booking ||
                ticket.verified_customer_info?.order_or_booking ||
                "Không có"}
            </span>
          </div>

          {ticket.verified_customer_info?.customer_name && (
            <div className="p-2.5 rounded-lg bg-zinc-50 dark:bg-zinc-800/50 border border-zinc-200/80 dark:border-zinc-800">
              <span className="text-[10px] uppercase font-semibold text-zinc-400 block mb-0.5">
                Tên khách hàng
              </span>
              <span className="text-sm font-medium text-zinc-800 dark:text-zinc-200">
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
        <span className="text-[11px] text-zinc-500">
          {ticket.conversation_id
            ? `${STAFF_UI_TEXT.TRACE_CONVERSATION_FILTER}: ${ticket.conversation_id}`
            : STAFF_UI_TEXT.NO_CONVERSATION}
        </span>
        {onOpenTrace && (
          <button
            type="button"
            onClick={onOpenTrace}
            className="text-xs font-medium text-blue-600 dark:text-blue-400 hover:underline"
          >
            {STAFF_UI_TEXT.OPEN_TRACE} →
          </button>
        )}
      </div>
      <AgentTraceViewer trace={agent_trace} runId={ticket.run_id} />

      {/* 5. History Timeline (DoD: history ticket ghi đúng, luồng P2-T9) */}
      <div className="p-4 rounded-xl bg-white dark:bg-zinc-900 border border-zinc-200 dark:border-zinc-800 space-y-3">
        <h3 className="text-xs font-bold uppercase tracking-wider text-zinc-700 dark:text-zinc-300">
          Lịch sử vòng đời ticket ({ticket.history?.length || 0})
        </h3>

        <div className="space-y-2 relative pl-4 border-l-2 border-zinc-200 dark:border-zinc-800">
          {ticket.history?.map((h, idx) => (
            <div key={idx} className="relative text-xs space-y-0.5">
              <div className="absolute -left-[21px] top-1 w-2.5 h-2.5 rounded-full bg-blue-500 border-2 border-white dark:border-zinc-900" />
              <div className="flex items-center gap-2">
                <span className="font-semibold text-zinc-800 dark:text-zinc-200 uppercase text-[10px] px-1.5 py-0.2 rounded bg-zinc-100 dark:bg-zinc-800">
                  {h.actor}
                </span>
                <span className="font-medium text-zinc-700 dark:text-zinc-300">
                  {h.action === "created"
                    ? "Tạo ticket ban đầu"
                    : h.action === "status_changed"
                    ? `Chuyển trạng thái: ${h.from_status} → ${h.to_status}`
                    : h.action === "customer_notified"
                    ? "Đã gửi thông báo cho khách hàng (P2-T9)"
                    : h.action}
                </span>
                <span className="text-[10px] text-zinc-400 ml-auto">
                  {new Date(h.at).toLocaleTimeString("vi-VN", {
                    hour: "2-digit",
                    minute: "2-digit",
                    second: "2-digit",
                  })}
                </span>
              </div>
              {h.note && (
                <div className="text-[11px] text-zinc-600 dark:text-zinc-400 bg-zinc-50 dark:bg-zinc-800/40 p-2 rounded mt-1 border border-zinc-100 dark:border-zinc-800">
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
