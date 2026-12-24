"use client";
import { User, X } from "lucide-react";

import React, { useId, useState } from "react";
import { ModalDialog } from "@/components/ui/ModalDialog";
import { chatService } from "@/services/chatService";
import { CreateSupportTicketResponse } from "@/types";

type InvalidField = "phone" | "summary" | null;

interface SupportTicketModalProps {
  isOpen: boolean;
  onClose: () => void;
  workspaceId: string;
  sessionId: string;
  summaryPlaceholder?: string;
  onTicketCreated: (ticket: CreateSupportTicketResponse) => void;
}

const DEFAULT_SUMMARY_PLACEHOLDER = "VD: Cần hỗ trợ về đơn hàng, lịch hẹn hoặc dịch vụ...";
const VALID_PHONE_LENGTHS = [10, 11];
const SUMMARY_MIN_CHARS = 5;

const CATEGORIES = [
  { value: "order_problem", label: "Vấn đề đơn hàng / Sản phẩm" },
  { value: "service_problem", label: "Chất lượng dịch vụ / Nhân viên" },
  { value: "health_safety", label: "Sức khỏe & An toàn (Khẩn cấp)" },
  { value: "refund_return", label: "Yêu cầu đổi trả / Hoàn tiền" },
  { value: "booking_change", label: "Đặt lịch / Thay đổi lịch hẹn" },
  { value: "billing", label: "Thanh toán / Hóa đơn" },
  { value: "account_data", label: "Tài khoản & Dữ liệu cá nhân" },
  { value: "other", label: "Yêu cầu hỗ trợ khác" },
];

const FIELD_CLASS =
  "w-full rounded-xl border border-[var(--w-border-input)] bg-[var(--w-surface)] px-3 py-2 text-[13px] text-[var(--w-ink)] placeholder:text-[var(--w-ink-placeholder)] motion-safe:transition-[border-color,box-shadow] motion-safe:duration-150 focus-visible:border-[color:var(--widget-accent)] bizcare-widget-focus";

const LABEL_CLASS = "mb-1 block text-[11px] font-semibold text-[var(--w-ink-soft)]";

export function SupportTicketModal({
  isOpen,
  onClose,
  workspaceId,
  sessionId,
  summaryPlaceholder,
  onTicketCreated,
}: SupportTicketModalProps) {
  const [phone, setPhone] = useState("");
  const [customerName, setCustomerName] = useState("");
  const [category, setCategory] = useState("order_problem");
  const [summary, setSummary] = useState("");
  const [details, setDetails] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [invalidField, setInvalidField] = useState<InvalidField>(null);
  const formId = useId();
  const phoneId = `${formId}-phone`;
  const nameId = `${formId}-name`;
  const categoryId = `${formId}-category`;
  const summaryId = `${formId}-summary`;
  const detailsId = `${formId}-details`;
  const errorId = `${formId}-error`;

  if (!isOpen) return null;

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setInvalidField(null);

    // Validate phone without regex
    const digits: string[] = [];
    for (let i = 0; i < phone.length; i++) {
      const ch = phone[i];
      if (ch >= "0" && ch <= "9") {
        digits.push(ch);
      }
    }
    const cleanPhone = digits.join("");

    if (!VALID_PHONE_LENGTHS.includes(cleanPhone.length) || !cleanPhone.startsWith("0")) {
      setError(
        "Số điện thoại chưa hợp lệ. Anh/chị nhập giúp em số 10 hoặc 11 chữ số bắt đầu bằng 0 nhé."
      );
      setInvalidField("phone");
      return;
    }

    const trimmedSummary = summary.trim();
    if (trimmedSummary.length < SUMMARY_MIN_CHARS) {
      setError(
        `Anh/chị mô tả ngắn gọn vấn đề (tối thiểu ${SUMMARY_MIN_CHARS} ký tự) để nhân viên nắm được trước khi liên hệ.`
      );
      setInvalidField("summary");
      return;
    }

    setLoading(true);
    try {
      const res = await chatService.createSupportTicket({
        workspace_id: workspaceId,
        session_id: sessionId,
        phone: cleanPhone,
        customer_name: customerName.trim() || undefined,
        summary: trimmedSummary,
        details: details.trim() || undefined,
        category,
      });

      onTicketCreated(res);
      onClose();
      setPhone("");
      setCustomerName("");
      setSummary("");
      setDetails("");
      setInvalidField(null);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Gửi yêu cầu hỗ trợ thất bại");
    } finally {
      setLoading(false);
    }
  };

  return (
    <ModalDialog
      isOpen={isOpen}
      onClose={onClose}
      containment="absolute"
      backdropClassName="bg-[var(--w-modal-backdrop)] backdrop-blur-sm"
      panelClassName="flex max-h-[92%] w-full max-w-sm flex-col overflow-y-auto rounded-[22px] border border-[var(--w-border)] bg-[var(--w-bg)] p-4 text-[var(--w-ink)] shadow-[var(--w-modal-shadow)]"
    >
      {({ titleId }) => (
        <>
          <div className="flex items-start justify-between gap-3 border-b border-[var(--w-border)] pb-3">
            <div className="flex items-start gap-2.5">
              <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-[var(--widget-accent-soft)] text-[var(--w-accent-ink)]">
                <User className="h-4 w-4" strokeWidth={1.8} aria-hidden="true" />
              </span>
              <div>
                <h2 id={titleId} className="text-[14px] font-semibold tracking-[-0.01em]">Gặp nhân viên</h2>
              <p className="mt-0.5 text-[11px] leading-relaxed text-[var(--w-ink-mute)]">
                Điền thông tin để CSKH liên hệ lại. Trong lúc chờ, anh/chị vẫn chat được với trợ lý AI.
              </p>
            </div>
          </div>
          <button
            onClick={onClose}
            type="button"
            aria-label="Đóng biểu mẫu"
            className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full text-[var(--w-ink-mute)] motion-safe:transition-colors hover:bg-[var(--widget-accent-soft)] hover:text-[var(--w-accent-ink)] bizcare-widget-focus"
          >
            <X className="h-3.5 w-3.5" strokeWidth={2} aria-hidden="true" />
          </button>
        </div>

        {error && (
          <div
            id={errorId}
            role="alert"
            className="mt-3 rounded-xl border border-rose-500/20 bg-rose-500/10 px-3 py-2 text-[11px] leading-relaxed text-[var(--w-error-ink)]"
          >
            {error}
          </div>
        )}

        <form onSubmit={handleSubmit} className="mt-3 space-y-2.5">
          <div>
            <label htmlFor={phoneId} className={LABEL_CLASS}>Số điện thoại liên hệ *</label>
            <input
              id={phoneId}
              type="tel"
              value={phone}
              onChange={(e) => {
                setPhone(e.target.value);
                if (invalidField === "phone") {
                  setInvalidField(null);
                  setError(null);
                }
              }}
              placeholder="0912 345 678"
              className={FIELD_CLASS}
              aria-invalid={invalidField === "phone" ? true : undefined}
              aria-describedby={invalidField === "phone" && error ? errorId : undefined}
              required
            />
          </div>

          <div>
            <label htmlFor={nameId} className={LABEL_CLASS}>Họ tên (tùy chọn)</label>
            <input
              id={nameId}
              type="text"
              value={customerName}
              onChange={(e) => setCustomerName(e.target.value)}
              placeholder="VD: Anh Nam, Chị Linh..."
              className={FIELD_CLASS}
            />
          </div>

          <div>
            <label htmlFor={categoryId} className={LABEL_CLASS}>Vấn đề cần hỗ trợ</label>
            <select
              id={categoryId}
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
            <label htmlFor={summaryId} className={LABEL_CLASS}>Tóm tắt vấn đề *</label>
            <input
              id={summaryId}
              type="text"
              value={summary}
              onChange={(e) => {
                setSummary(e.target.value);
                if (invalidField === "summary") {
                  setInvalidField(null);
                  setError(null);
                }
              }}
              placeholder={summaryPlaceholder?.trim() || DEFAULT_SUMMARY_PLACEHOLDER}
              className={FIELD_CLASS}
              aria-invalid={invalidField === "summary" ? true : undefined}
              aria-describedby={invalidField === "summary" && error ? errorId : undefined}
              required
            />
          </div>

          <div>
            <label htmlFor={detailsId} className={LABEL_CLASS}>Chi tiết thêm (tùy chọn)</label>
            <textarea
              id={detailsId}
              value={details}
              onChange={(e) => setDetails(e.target.value)}
              placeholder="Mã đơn hàng, thời gian hoặc yêu cầu cụ thể..."
              rows={2}
              className={`${FIELD_CLASS} resize-none`}
            />
          </div>

          <div className="flex justify-end gap-2 border-t border-[var(--w-border)] pt-3">
            <button
              type="button"
              onClick={onClose}
              disabled={loading}
              className="rounded-full border border-[var(--w-border-input)] px-3.5 py-1.5 text-[11px] font-semibold text-[var(--w-ink-soft)] motion-safe:transition-colors hover:border-[color:var(--widget-accent)] hover:text-[var(--w-accent-ink)] disabled:opacity-50"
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
        </>
      )}
    </ModalDialog>
  );
}