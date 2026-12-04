"use client";

import React, { useState } from "react";
import {
  ALLOWED_STAFF_TRANSITIONS,
  STATUS_LABELS_VI,
  TicketStatus,
} from "@/types/staffTicket";

interface StateActionControlsProps {
  currentStatus: TicketStatus;
  isSubmitting: boolean;
  onTransition: (targetStatus: TicketStatus, note: string, notifyCustomer: boolean) => Promise<void>;
}

interface ActionConfig {
  status: TicketStatus;
  label: string;
  description: string;
  style: string;
}

const ACTION_BUTTONS: ActionConfig[] = [
  {
    status: "in_progress",
    label: "Tiếp nhận / Xử lý",
    description: "Chuyển sang Đang xử lý (in_progress)",
    style: "bg-indigo-500 text-white",
  },
  {
    status: "waiting_customer",
    label: "Chờ khách",
    description: "Cần thêm thông tin từ khách (waiting_customer)",
    style: "bg-amber-500 text-white",
  },
  {
    status: "resolved",
    label: "Giải quyết",
    description: "Đã có phương án giải quyết xong (resolved)",
    style: "bg-emerald-500 text-white",
  },
  {
    status: "closed",
    label: "Đóng ticket",
    description: "Khách đã hài lòng, đóng ticket dứt điểm (closed)",
    style: "bg-slate-700 text-white dark:bg-slate-600",
  },
];

export function StateActionControls({
  currentStatus,
  isSubmitting,
  onTransition,
}: StateActionControlsProps) {
  const [note, setNote] = useState("");
  const [notifyCustomer, setNotifyCustomer] = useState(true);
  const [selectedTarget, setSelectedTarget] = useState<TicketStatus | null>(null);

  const allowedTargets = ALLOWED_STAFF_TRANSITIONS[currentStatus] || [];
  const isClosed = currentStatus === "closed";

  const handleExecute = async () => {
    if (!selectedTarget) return;
    await onTransition(selectedTarget, note, notifyCustomer);
    setNote("");
    setSelectedTarget(null);
  };

  return (
    <div className="space-y-3.5 rounded-2xl border border-slate-900/[0.08] bg-white/80 p-4 shadow-glass backdrop-blur-md dark:border-white/[0.08] dark:bg-ink-900/85">
      <div className="flex items-center justify-between border-b border-slate-900/[0.06] pb-2 dark:border-white/[0.06]">
        <h4 className="text-xs font-bold uppercase tracking-wider text-slate-700 dark:text-slate-300">
          Cập nhật tiến độ &amp; Phản hồi (BizCare §5.3, §3.6.a)
        </h4>
        <span className="text-xs text-slate-600 dark:text-slate-400">
          Hiện tại: <strong className="text-slate-800 dark:text-slate-200">{STATUS_LABELS_VI[currentStatus]}</strong>
        </span>
      </div>

      {isClosed ? (
        <div className="rounded-xl border border-slate-900/[0.06] bg-slate-900/[0.03] p-3 text-xs text-slate-600 dark:border-white/[0.06] dark:bg-white/[0.04] dark:text-slate-400">
          Ticket này đã được đóng (closed). Theo máy trạng thái BizCare §3.6.a, ticket đã đóng không thể chuyển trạng thái hay thêm ghi chú. Nếu khách có vấn đề mới, hệ thống sẽ mở ticket mới.
        </div>
      ) : (
        <>
          {/* Action selection pills */}
          <div className="space-y-1.5">
            <span className="text-xs font-medium text-slate-600 dark:text-slate-400">
              Chọn thao tác tiến độ tiếp theo:
            </span>
            <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
              {ACTION_BUTTONS.map((action) => {
                const isAllowed = allowedTargets.includes(action.status);
                const isSelected = selectedTarget === action.status;

                return (
                  <button
                    key={action.status}
                    type="button"
                    disabled={!isAllowed || isSubmitting}
                    onClick={() => setSelectedTarget(action.status)}
                    title={
                      isAllowed
                        ? action.description
                        : `Chuyển trạng thái từ '${currentStatus}' sang '${action.status}' bị máy trạng thái chặn (BizCare §3.6.a)`
                    }
                    className={`flex cursor-pointer flex-col items-center justify-center gap-0.5 rounded-xl border px-3 py-2 text-center text-xs font-medium motion-safe:transition-[border-color,box-shadow,background-color,opacity] motion-safe:duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500/80 ${
                      !isAllowed
                        ? "cursor-not-allowed border-slate-900/[0.06] bg-slate-900/[0.03] text-slate-500 opacity-50 dark:border-white/[0.06] dark:bg-white/[0.04] dark:text-slate-400"
                        : isSelected
                        ? `${action.style} border-transparent shadow-sm ring-2 ring-indigo-500 ring-offset-1 ring-offset-white dark:ring-offset-ink-900`
                        : "border-slate-900/[0.08] bg-white/70 text-slate-700 hover:border-indigo-500/40 hover:bg-indigo-500/5 dark:border-white/[0.08] dark:bg-white/[0.04] dark:text-slate-300"
                    }`}
                  >
                    <span>{action.label}</span>
                    <span className="font-mono text-[10px] opacity-75">
                      {isAllowed ? `→ ${action.status}` : "không khả dụng"}
                    </span>
                  </button>
                );
              })}
            </div>
          </div>

          {/* Note Input */}
          <div className="space-y-1">
            <label
              htmlFor="state-action-note"
              className="block text-xs font-medium text-slate-700 dark:text-slate-300"
            >
              Ghi chú của nhân viên / Nội dung phản hồi:
            </label>
            <textarea
              id="state-action-note"
              rows={2}
              value={note}
              onChange={(e) => setNote(e.target.value)}
              placeholder="Nhập ghi chú xử lý nội bộ hoặc nội dung gửi cho khách..."
              className="w-full rounded-xl border border-slate-200 bg-white/90 px-3 py-2 text-xs text-slate-900 placeholder:text-slate-400 motion-safe:transition-[border-color,box-shadow] motion-safe:duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500/80 dark:border-white/10 dark:bg-ink-850/90 dark:text-slate-100"
            />
          </div>

          {/* Options & Submit */}
          <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
            <div className="flex items-center gap-2">
              <input
                id="state-notify-customer"
                type="checkbox"
                checked={notifyCustomer}
                onChange={(e) => setNotifyCustomer(e.target.checked)}
                className="h-3.5 w-3.5 cursor-pointer rounded border-slate-300 text-indigo-600 focus:ring-indigo-500 dark:border-slate-600"
              />
              <label
                htmlFor="state-notify-customer"
                className="cursor-pointer select-none text-xs text-slate-600 dark:text-slate-300"
              >
                Gửi thông báo cập nhật cho khách hàng (luồng P2-T9)
              </label>
            </div>

            <button
              type="button"
              disabled={!selectedTarget || isSubmitting}
              onClick={handleExecute}
              className={`cursor-pointer rounded-xl px-4 py-2 text-xs font-semibold motion-safe:transition-[box-shadow,opacity,background-color] motion-safe:duration-200 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500 focus-visible:ring-offset-2 ${
                selectedTarget && !isSubmitting
                  ? "bg-gradient-to-r from-indigo-500 to-violet-500 text-white hover:shadow-glow"
                  : "cursor-not-allowed bg-slate-900/5 text-slate-500 dark:bg-white/10 dark:text-slate-400"
              }`}
            >
              {isSubmitting ? "Đang xử lý..." : "Cập nhật tiến độ ticket"}
            </button>
          </div>
        </>
      )}
    </div>
  );
}
