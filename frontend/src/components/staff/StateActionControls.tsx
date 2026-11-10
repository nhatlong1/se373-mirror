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
    style: "bg-blue-600 hover:bg-blue-700 text-white",
  },
  {
    status: "waiting_customer",
    label: "Chờ khách",
    description: "Cần thêm thông tin từ khách (waiting_customer)",
    style: "bg-amber-600 hover:bg-amber-700 text-white",
  },
  {
    status: "resolved",
    label: "Giải quyết",
    description: "Đã có phương án giải quyết xong (resolved)",
    style: "bg-emerald-600 hover:bg-emerald-700 text-white",
  },
  {
    status: "closed",
    label: "Đóng ticket",
    description: "Khách đã hài lòng, đóng ticket dứt điểm (closed)",
    style: "bg-zinc-800 hover:bg-zinc-900 text-white dark:bg-zinc-700 dark:hover:bg-zinc-600",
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
    <div className="rounded-lg border border-zinc-200 dark:border-zinc-800 p-4 bg-white dark:bg-zinc-900 space-y-3.5">
      <div className="flex items-center justify-between border-b border-zinc-100 dark:border-zinc-800 pb-2">
        <h4 className="text-xs font-bold uppercase tracking-wider text-zinc-700 dark:text-zinc-300">
          Cập nhật tiến độ & Phản hồi (BizCare §5.3, §3.6.a)
        </h4>
        <span className="text-xs text-zinc-500">
          Hiện tại: <strong className="text-zinc-800 dark:text-zinc-200">{STATUS_LABELS_VI[currentStatus]}</strong>
        </span>
      </div>

      {isClosed ? (
        <div className="p-3 rounded-md bg-zinc-50 dark:bg-zinc-800/40 border border-zinc-200 dark:border-zinc-700 text-xs text-zinc-500">
          Ticket này đã được đóng (closed). Theo máy trạng thái BizCare §3.6.a, ticket đã đóng không thể chuyển trạng thái hay thêm ghi chú. Nếu khách có vấn đề mới, hệ thống sẽ mở ticket mới.
        </div>
      ) : (
        <>
          {/* Action selection pills */}
          <div className="space-y-1.5">
            <span className="text-xs text-zinc-600 dark:text-zinc-400 font-medium">
              Chọn thao tác tiến độ tiếp theo:
            </span>
            <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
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
                    className={`px-3 py-2 rounded-lg text-xs font-medium transition-all text-center flex flex-col items-center justify-center gap-0.5 border ${
                      !isAllowed
                        ? "opacity-35 cursor-not-allowed bg-zinc-100 dark:bg-zinc-800/50 border-zinc-200 dark:border-zinc-700 text-zinc-400"
                        : isSelected
                        ? `${action.style} ring-2 ring-offset-1 ring-blue-500 border-transparent shadow-sm`
                        : "bg-white dark:bg-zinc-800 hover:bg-zinc-50 dark:hover:bg-zinc-750 border-zinc-200 dark:border-zinc-700 text-zinc-700 dark:text-zinc-300"
                    }`}
                  >
                    <span>{action.label}</span>
                    <span className="text-[10px] opacity-75 font-mono">
                      {isAllowed ? `→ ${action.status}` : "✕ chặn"}
                    </span>
                  </button>
                );
              })}
            </div>
          </div>

          {/* Note Input */}
          <div className="space-y-1">
            <label className="text-xs font-medium text-zinc-700 dark:text-zinc-300">
              Ghi chú của nhân viên / Nội dung phản hồi:
            </label>
            <textarea
              rows={2}
              value={note}
              onChange={(e) => setNote(e.target.value)}
              placeholder="Nhập ghi chú xử lý nội bộ hoặc nội dung gửi cho khách..."
              className="w-full px-3 py-2 rounded-lg text-xs bg-zinc-50 dark:bg-zinc-800 border border-zinc-200 dark:border-zinc-700 text-zinc-900 dark:text-zinc-100 placeholder-zinc-400 focus:outline-none focus:ring-1 focus:ring-blue-500"
            />
          </div>

          {/* Options & Submit */}
          <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
            <label className="flex items-center gap-2 cursor-pointer select-none">
              <input
                type="checkbox"
                checked={notifyCustomer}
                onChange={(e) => setNotifyCustomer(e.target.checked)}
                className="w-3.5 h-3.5 rounded text-blue-600 focus:ring-blue-500 border-zinc-300 dark:border-zinc-600"
              />
              <span className="text-xs text-zinc-600 dark:text-zinc-300">
                Gửi thông báo cập nhật cho khách hàng (luồng P2-T9)
              </span>
            </label>

            <button
              type="button"
              disabled={!selectedTarget || isSubmitting}
              onClick={handleExecute}
              className={`px-4 py-2 rounded-lg text-xs font-semibold transition-all ${
                selectedTarget && !isSubmitting
                  ? "bg-blue-600 hover:bg-blue-700 text-white shadow-sm"
                  : "bg-zinc-200 dark:bg-zinc-800 text-zinc-400 cursor-not-allowed"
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

