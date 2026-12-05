"use client";

import React, { useState } from "react";
import {
  ALLOWED_STAFF_TRANSITIONS,
  STATUS_LABELS_VI,
  TicketStatus,
} from "@/types/staffTicket";
import { cn } from "@/utils";

interface StateActionControlsProps {
  currentStatus: TicketStatus;
  isSubmitting: boolean;
  onTransition: (targetStatus: TicketStatus, note: string, notifyCustomer: boolean) => Promise<void>;
}

interface ActionConfig {
  status: TicketStatus;
  /** Reader-facing action name shown on the button. */
  label: string;
  /** One plain sentence: what happens when staff pick this. */
  outcome: string;
}

const ACTIONS: ActionConfig[] = [
  {
    status: "in_progress",
    label: "Tiếp nhận / Xử lý",
    outcome: "Bắt đầu xử lý ticket",
  },
  {
    status: "waiting_customer",
    label: "Chờ khách",
    outcome: "Tạm dừng, chờ khách phản hồi",
  },
  {
    status: "resolved",
    label: "Giải quyết",
    outcome: "Đã xử lý xong cho khách",
  },
  {
    status: "closed",
    label: "Đóng ticket",
    outcome: "Kết thúc và lưu trữ ticket",
  },
];

/**
 * Lifecycle controls for a ticket: flat single-line actions, always rendered
 * so nothing jumps when the selection changes. Steps that are not reachable
 * from the current status stay visible but read as inert.
 */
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
    <section aria-labelledby="state-action-title" className="space-y-3">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 id="state-action-title" className="text-[13px] font-semibold text-ink">
          Chuyển trạng thái
        </h2>
        <span className="text-[12px] text-ink-mute">
          Hiện tại:{" "}
          <span className="font-medium text-ink-soft">{STATUS_LABELS_VI[currentStatus]}</span>
        </span>
      </div>

      {isClosed ? (
        <p className="text-[13px] leading-relaxed text-ink-mute">
          Ticket đã đóng và không thể đổi trạng thái hay thêm ghi chú. Nếu khách còn vấn đề mới, hệ
          thống sẽ mở ticket mới để xử lý tiếp.
        </p>
      ) : (
        <>
          <div className="flex flex-wrap items-center gap-2" role="group" aria-label="Chọn trạng thái tiếp theo">
            {ACTIONS.map((action) => {
              const isAllowed = allowedTargets.includes(action.status);
              const isSelected = selectedTarget === action.status;

              return (
                <button
                  key={action.status}
                  type="button"
                  disabled={!isAllowed || isSubmitting}
                  aria-pressed={isSelected}
                  onClick={() => setSelectedTarget(action.status)}
                  title={
                    isAllowed
                      ? `${action.outcome}. Trạng thái sau: ${STATUS_LABELS_VI[action.status]}`
                      : `Không thể chuyển từ "${STATUS_LABELS_VI[currentStatus]}" sang "${STATUS_LABELS_VI[action.status]}"`
                  }
                  className={cn(
                    "inline-flex items-center gap-1.5 rounded-md border px-3 py-1.5 text-[12.5px] font-medium motion-safe:transition-colors motion-safe:duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/35",
                    !isAllowed
                      ? "cursor-not-allowed border-transparent bg-surface-subtle/50 text-ink-mute/55"
                      : isSelected
                        ? "cursor-pointer border-accent bg-accent/10 text-accent-ink"
                        : "cursor-pointer border-edgeHair bg-surface text-ink hover:border-edgeStrong hover:bg-surface-subtle/60"
                  )}
                >
                  {isSelected && (
                    <svg
                      aria-hidden="true"
                      fill="none"
                      viewBox="0 0 24 24"
                      stroke="currentColor"
                      strokeWidth={2.5}
                      className="h-3.5 w-3.5"
                    >
                      <path strokeLinecap="round" strokeLinejoin="round" d="M4.5 12.75l6 6 9-13.5" />
                    </svg>
                  )}
                  {action.label}
                </button>
              );
            })}
          </div>

          <label htmlFor="state-action-note" className="sr-only">
            Ghi chú cho lần cập nhật này
          </label>
          <textarea
            id="state-action-note"
            rows={2}
            value={note}
            onChange={(e) => setNote(e.target.value)}
            placeholder="Ghi chú chuyển trạng thái (tuỳ chọn)…"
            className="w-full resize-y rounded-lg border border-edgeHair bg-surface px-3 py-2 text-[13px] leading-relaxed text-ink placeholder:text-ink-mute motion-safe:transition-colors motion-safe:duration-150 hover:border-edgeStrong focus-visible:border-accent focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/15"
          />

          <div className="flex flex-wrap items-center justify-between gap-3">
            <label
              htmlFor="state-notify-customer"
              className="flex cursor-pointer select-none items-center gap-2 text-[12px] text-ink-soft"
            >
              <input
                id="state-notify-customer"
                type="checkbox"
                checked={notifyCustomer}
                onChange={(e) => setNotifyCustomer(e.target.checked)}
                className="h-3.5 w-3.5 cursor-pointer rounded border-edgeStrong accent-accent focus-visible:ring-2 focus-visible:ring-accent/35"
              />
              Báo cho khách biết về thay đổi này
            </label>

            <button
              type="button"
              disabled={!selectedTarget || isSubmitting}
              onClick={handleExecute}
              className={cn(
                "h-8 rounded-md px-3.5 text-[12.5px] font-medium motion-safe:transition-colors motion-safe:duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/35",
                selectedTarget && !isSubmitting
                  ? "cursor-pointer bg-accent text-[color:var(--on-accent)] hover:bg-accent-hover"
                  : "cursor-not-allowed bg-surface-subtle text-ink-mute"
              )}
            >
              {isSubmitting ? "Đang cập nhật…" : "Cập nhật tiến độ ticket"}
            </button>
          </div>
        </>
      )}
    </section>
  );
}
