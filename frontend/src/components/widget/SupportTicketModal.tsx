"use client";

import React, { useState } from "react";
import { chatService } from "@/services/chatService";

interface SupportTicketModalProps {
  isOpen: boolean;
  onClose: () => void;
  workspaceId: string;
  sessionId: string;
  onTicketCreated: (ticketId: string, phone: string, summary: string) => void;
}

const CATEGORIES = [
  { value: "order_problem", label: "Vấn đề đơn hàng / Sản phẩm" },
  { value: "service_problem", label: "Chất lượng dịch vụ / Nhân viên" },
  { value: "refund_return", label: "Yêu cầu đổi trả / Hoàn tiền" },
  { value: "booking_change", label: "Đặt lịch / Thay đổi lịch hẹn" },
  { value: "billing", label: "Thanh toán / Hóa đơn" },
  { value: "other", label: "Yêu cầu hỗ trợ khác" },
];

const FIELD_CLASS =
  "w-full rounded-xl border border-[#E1DBCF] bg-white px-3 py-2 text-[13px] text-[#23261F] placeholder:text-[#7A7469] outline-none motion-safe:transition-[border-color,box-shadow] motion-safe:duration-150 focus:border-[color:var(--widget-accent)] focus:ring-4 focus:ring-[var(--widget-accent-soft)]";

const LABEL_CLASS = "mb-1 block text-[11px] font-semibold text-[#5D5A52]";

export function SupportTicketModal({
  isOpen,
  onClose,
  workspaceId,
  sessionId,
  onTicketCreated,
}: SupportTicketModalProps) {
  const [phone, setPhone] = useState("");
  const [customerName, setCustomerName] = useState("");
  const [category, setCategory] = useState("order_problem");
  const [summary, setSummary] = useState("");
  const [details, setDetails] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (!isOpen) return null;

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);

    // Validate phone without regex
    const digits: string[] = [];
    for (let i = 0; i < phone.length; i++) {
      const ch = phone[i];
      if (ch >= "0" && ch <= "9") {
        digits.push(ch);
      }
    }
    const cleanPhone = digits.join("");

    if (cleanPhone.length !== 10 || !cleanPhone.startsWith("0")) {
      setError("Số điện thoại chưa hợp lệ. Anh/chị nhập giúp em số 10 chữ số bắt đầu bằng 0 nhé.");
      return;
    }

    if (!summary.trim()) {
      setError("Anh/chị mô tả ngắn gọn vấn đề để nhân viên nắm được trước khi liên hệ.");
      return;
    }

    setLoading(true);
    try {
      const res = await chatService.createSupportTicket({
        workspace_id: workspaceId,
        session_id: sessionId,
        phone: cleanPhone,
        customer_name: customerName.trim() || undefined,
        summary: summary.trim(),
        details: details.trim() || undefined,
        category,
      });

      onTicketCreated(res.ticket_id, cleanPhone, summary.trim());
      onClose();
      setPhone("");
      setCustomerName("");
      setSummary("");
      setDetails("");
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Gửi yêu cầu hỗ trợ thất bại");
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="absolute inset-0 z-50 flex items-center justify-center bg-[#23261F]/45 p-4 backdrop-blur-sm">
      <div className="flex max-h-[92%] w-full max-w-sm flex-col overflow-y-auto rounded-[22px] border border-[#E7E1D5] bg-[#FBF9F4] p-4 text-[#23261F] shadow-[0_28px_70px_-24px_rgba(35,38,31,0.55)]">
        <div className="flex items-start justify-between gap-3 border-b border-[#E7E1D5] pb-3">
          <div className="flex items-start gap-2.5">
            <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-[var(--widget-accent-soft)] text-[var(--widget-accent)]">
              <svg
                className="h-4 w-4"
                fill="none"
                viewBox="0 0 24 24"
                stroke="currentColor"
                strokeWidth={1.8}
                aria-hidden="true"
              >
                <path
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  d="M12 12a4 4 0 100-8 4 4 0 000 8zm-7 9a7 7 0 1114 0"
                />
              </svg>
            </span>
            <div>
              <h4 className="text-[14px] font-semibold tracking-[-0.01em]">Gặp nhân viên</h4>
              <p className="mt-0.5 text-[11px] leading-relaxed text-[#6F695F]">
                Điền thông tin để CSKH liên hệ lại. Trong lúc chờ, anh/chị vẫn chat được với trợ lý AI.
              </p>
            </div>
          </div>
          <button
            onClick={onClose}
            type="button"
            aria-label="Đóng biểu mẫu"
            className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full text-[#6F695F] motion-safe:transition-colors hover:bg-[var(--widget-accent-soft)] hover:text-[var(--widget-accent)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[color:var(--widget-accent)]"
          >
            <svg
              className="h-3.5 w-3.5"
              fill="none"
              viewBox="0 0 24 24"
              stroke="currentColor"
              strokeWidth={2}
              aria-hidden="true"
            >
              <path strokeLinecap="round" strokeLinejoin="round" d="M6 18L18 6M6 6l12 12" />
            </svg>
          </button>
        </div>

        {error && (
          <div
            role="alert"
            className="mt-3 rounded-xl border border-rose-500/20 bg-rose-500/10 px-3 py-2 text-[11px] leading-relaxed text-rose-700"
          >
            {error}
          </div>
        )}

        <form onSubmit={handleSubmit} className="mt-3 space-y-2.5">
          <div>
            <label className={LABEL_CLASS}>Số điện thoại liên hệ *</label>
            <input
              type="tel"
              value={phone}
              onChange={(e) => setPhone(e.target.value)}
              placeholder="0912 345 678"
              className={FIELD_CLASS}
              required
            />
          </div>

          <div>
            <label className={LABEL_CLASS}>Họ tên (tùy chọn)</label>
            <input
              type="text"
              value={customerName}
              onChange={(e) => setCustomerName(e.target.value)}
              placeholder="VD: Anh Nam, Chị Linh..."
              className={FIELD_CLASS}
            />
          </div>

          <div>
            <label className={LABEL_CLASS}>Vấn đề cần hỗ trợ</label>
            <select
              value={category}
              onChange={(e) => setCategory(e.target.value)}
              className={FIELD_CLASS}
            >
              {CATEGORIES.map((c) => (
                <option key={c.value} value={c.value}>
                  {c.label}
                </option>
              ))}
            </select>
          </div>

          <div>
            <label className={LABEL_CLASS}>Tóm tắt vấn đề *</label>
            <input
              type="text"
              value={summary}
              onChange={(e) => setSummary(e.target.value)}
              placeholder="VD: Hoa giao trễ giờ, cần đổi mẫu gấp..."
              className={FIELD_CLASS}
              required
            />
          </div>

          <div>
            <label className={LABEL_CLASS}>Chi tiết thêm (tùy chọn)</label>
            <textarea
              value={details}
              onChange={(e) => setDetails(e.target.value)}
              placeholder="Mã đơn hàng, thời gian hoặc yêu cầu cụ thể..."
              rows={2}
              className={`${FIELD_CLASS} resize-none`}
            />
          </div>

          <div className="flex justify-end gap-2 border-t border-[#E7E1D5] pt-3">
            <button
              type="button"
              onClick={onClose}
              disabled={loading}
              className="rounded-full border border-[#E1DBCF] px-3.5 py-1.5 text-[11px] font-semibold text-[#5D5A52] motion-safe:transition-colors hover:border-[color:var(--widget-accent)] hover:text-[var(--widget-accent)] disabled:opacity-50"
            >
              Hủy
            </button>
            <button
              type="submit"
              disabled={loading}
              className="flex items-center gap-1.5 rounded-full bg-[var(--widget-accent)] px-3.5 py-1.5 text-[11px] font-semibold text-white shadow-[0_8px_18px_-8px_var(--widget-accent)] motion-safe:transition-opacity hover:opacity-90 disabled:opacity-50"
            >
              {loading ? "Đang gửi..." : "Gửi yêu cầu"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}