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
      setError("Số điện thoại không hợp lệ. Vui lòng nhập số điện thoại Việt Nam 10 chữ số bắt đầu bằng số 0.");
      return;
    }

    if (!summary.trim()) {
      setError("Vui lòng nhập tóm tắt vấn đề cần nhân viên hỗ trợ.");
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
      // Reset form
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
    <div className="absolute inset-0 z-50 flex items-center justify-center bg-black/60 backdrop-blur-xs p-4 select-none">
      <div className="w-full max-w-sm bg-white dark:bg-zinc-900 border border-zinc-200 dark:border-zinc-800 rounded-2xl shadow-2xl p-4 text-zinc-900 dark:text-zinc-100 flex flex-col max-h-[92%] overflow-y-auto">
        <div className="flex items-center justify-between pb-2 border-b border-zinc-200 dark:border-zinc-800">
          <div className="flex items-center gap-2">
            <span className="p-1 rounded-lg bg-blue-100 dark:bg-blue-900/40 text-blue-600 dark:text-blue-300 text-sm">
              🧑‍💼
            </span>
            <h4 className="font-bold text-sm">Yêu cầu Gặp Nhân viên</h4>
          </div>
          <button
            onClick={onClose}
            type="button"
            className="text-zinc-400 hover:text-zinc-600 dark:hover:text-zinc-200 font-bold text-base px-1.5"
          >
            ✕
          </button>
        </div>

        <p className="text-[11px] text-zinc-500 dark:text-zinc-400 my-2 leading-relaxed">
          Theo quy định <strong>BizCare §1.4.3</strong>, yêu cầu của anh/chị sẽ được chuyển thành phiếu hỗ trợ (ticket) để nhân viên CSKH tiếp nhận và xử lý.
        </p>

        {error && (
          <div className="mb-2 p-2 bg-red-50 dark:bg-red-950/40 border border-red-200 dark:border-red-900/60 rounded-xl text-[11px] text-red-600 dark:text-red-400">
            {error}
          </div>
        )}

        <form onSubmit={handleSubmit} className="space-y-2.5 text-xs">
          <div>
            <label className="block text-[11px] font-semibold text-zinc-600 dark:text-zinc-400 mb-0.5">
              Số điện thoại liên hệ *
            </label>
            <input
              type="tel"
              value={phone}
              onChange={(e) => setPhone(e.target.value)}
              placeholder="0912 345 678"
              className="w-full px-3 py-1.5 rounded-xl border border-zinc-300 dark:border-zinc-700 bg-zinc-50 dark:bg-zinc-800 focus:outline-none focus:ring-2 focus:ring-blue-500"
              required
            />
          </div>

          <div>
            <label className="block text-[11px] font-semibold text-zinc-600 dark:text-zinc-400 mb-0.5">
              Họ tên của anh/chị (tùy chọn)
            </label>
            <input
              type="text"
              value={customerName}
              onChange={(e) => setCustomerName(e.target.value)}
              placeholder="VD: Anh Nam, Chị Linh..."
              className="w-full px-3 py-1.5 rounded-xl border border-zinc-300 dark:border-zinc-700 bg-zinc-50 dark:bg-zinc-800 focus:outline-none focus:ring-2 focus:ring-blue-500"
            />
          </div>

          <div>
            <label className="block text-[11px] font-semibold text-zinc-600 dark:text-zinc-400 mb-0.5">
              Danh mục vấn đề
            </label>
            <select
              value={category}
              onChange={(e) => setCategory(e.target.value)}
              className="w-full px-2.5 py-1.5 rounded-xl border border-zinc-300 dark:border-zinc-700 bg-zinc-50 dark:bg-zinc-800 focus:outline-none focus:ring-2 focus:ring-blue-500 text-xs"
            >
              {CATEGORIES.map((c) => (
                <option key={c.value} value={c.value}>
                  {c.label}
                </option>
              ))}
            </select>
          </div>

          <div>
            <label className="block text-[11px] font-semibold text-zinc-600 dark:text-zinc-400 mb-0.5">
              Tóm tắt vấn đề cần hỗ trợ *
            </label>
            <input
              type="text"
              value={summary}
              onChange={(e) => setSummary(e.target.value)}
              placeholder="VD: Hoa giao trễ giờ, cần đổi mẫu gấp..."
              className="w-full px-3 py-1.5 rounded-xl border border-zinc-300 dark:border-zinc-700 bg-zinc-50 dark:bg-zinc-800 focus:outline-none focus:ring-2 focus:ring-blue-500"
              required
            />
          </div>

          <div>
            <label className="block text-[11px] font-semibold text-zinc-600 dark:text-zinc-400 mb-0.5">
              Chi tiết thêm (tùy chọn)
            </label>
            <textarea
              value={details}
              onChange={(e) => setDetails(e.target.value)}
              placeholder="Mô tả cụ thể mã đơn hàng, thời gian hoặc yêu cầu..."
              rows={2}
              className="w-full px-3 py-1.5 rounded-xl border border-zinc-300 dark:border-zinc-700 bg-zinc-50 dark:bg-zinc-800 focus:outline-none focus:ring-2 focus:ring-blue-500 text-xs resize-none"
            />
          </div>

          <div className="flex justify-end gap-2 pt-2 border-t border-zinc-200 dark:border-zinc-800">
            <button
              type="button"
              onClick={onClose}
              disabled={loading}
              className="px-3 py-1.5 rounded-xl border border-zinc-300 dark:border-zinc-700 text-zinc-600 dark:text-zinc-300 hover:bg-zinc-100 dark:hover:bg-zinc-800 font-medium text-xs transition-colors"
            >
              Hủy
            </button>
            <button
              type="submit"
              disabled={loading}
              className="px-3.5 py-1.5 rounded-xl bg-blue-600 hover:bg-blue-700 text-white font-medium text-xs shadow-sm transition-colors flex items-center gap-1.5 disabled:opacity-50"
            >
              {loading ? (
                <span>Đang gửi...</span>
              ) : (
                <>
                  <span>Gửi yêu cầu</span>
                  <span>➔</span>
                </>
              )}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
