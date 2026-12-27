import type { MessengerSendStatus, RunStatus, TraceFlag } from "@/types/portalConfig";

/** Friendly, user-facing names for internal codes that must never be shown raw on the UI. */

export const RUN_STATUS_LABELS: Record<RunStatus, string> = {
  success: "Đạt",
  pending_review: "Chờ duyệt",
  flagged: "Cần kiểm tra",
  degraded: "Suy giảm",
  error: "Lỗi",
};

export function getRunStatusLabel(status?: string | null): string {
  if (!status) return "Trạng thái khác";
  return RUN_STATUS_LABELS[status as RunStatus] ?? status;
}

export const TRACE_FLAG_LABELS: Record<TraceFlag, { label: string; tone: "warn" | "fail" }> = {
  staff_review: { label: "Chuyển nhân viên duyệt", tone: "warn" },
  uc08_blocked: { label: "Bị kiểm duyệt chặn", tone: "fail" },
  uc08_revised: { label: "Kiểm duyệt đã sửa câu trả lời", tone: "warn" },
  no_info: { label: "Không có thông tin trong kho", tone: "warn" },
  tool_failed: { label: "Công cụ trả lỗi", tone: "fail" },
  retried: { label: "Có gọi lại", tone: "warn" },
  flagged: { label: "Phản hồi bị gắn cờ", tone: "warn" },
  llm_error: { label: "Lỗi gọi LLM", tone: "fail" },
  missing_intent: { label: "Thiếu phân loại ý định", tone: "warn" },
  api_unavailable: { label: "API doanh nghiệp lỗi", tone: "fail" },
  money_guard: { label: "Chặn cam kết tài chính", tone: "warn" },
};

export function getTraceFlagLabel(flag?: string | null): string {
  if (!flag) return "Cảnh báo khác";
  return TRACE_FLAG_LABELS[flag as TraceFlag]?.label ?? flag;
}

export const USE_CASE_LABELS: Record<string, string> = {
  "UC-01": "Phân loại yêu cầu",
  "UC-02": "Trả lời câu hỏi thường gặp",
  "UC-03": "Tra cứu đơn hàng / lịch hẹn",
  "UC-04": "Ticket hỗ trợ",
  "UC-05": "Chuyển nhân viên",
  "UC-06": "Bộ nhớ hội thoại",
  "UC-07": "Phê duyệt nội bộ",
  "UC-08": "Kiểm duyệt câu trả lời",
};

export function getUseCaseLabel(code?: string | null): string {
  if (!code) return "Xử lý khác";
  return USE_CASE_LABELS[code] ?? "Xử lý khác";
}

export const TOOL_LABELS: Record<string, string> = {
  get_order: "Tra cứu đơn hàng",
  get_booking: "Tra cứu lịch hẹn",
  list_available_slots: "Xem khung giờ trống",
  check_stock: "Kiểm tra tồn kho",
  create_booking: "Đặt lịch",
  reschedule_booking: "Đổi lịch",
  cancel_booking: "Hủy lịch",
  create_ticket: "Tạo ticket",
  get_ticket: "Xem ticket",
  list_tickets: "Danh sách ticket",
  update_ticket: "Cập nhật ticket",
  search_kb: "Tìm kho tri thức",
  read_chunks: "Đọc đoạn tài liệu",
  list_documents: "Liệt kê tài liệu",
  query_table: "Tra cứu bảng dữ liệu",
  submit_answer: "Gửi câu trả lời có trích dẫn",
};

export function toolLabel(name?: string | null): string {
  if (!name) return "Công cụ";
  return TOOL_LABELS[name] ?? "Công cụ hỗ trợ";
}

export const SKILL_LABELS: Record<string, string> = {
  "intent-extraction": "Phân loại yêu cầu",
  "policy-answer": "Trả lời theo chính sách",
  "order-lookup": "Tra cứu nghiệp vụ",
  "reply-review": "Kiểm duyệt câu trả lời",
  "ticket-triage": "Phân loại ticket",
};

export function skillLabel(name?: string | null): string {
  if (!name) return "Bước xử lý";
  return SKILL_LABELS[name] ?? "Bước xử lý chuyên biệt";
}

export const REVIEW_VERDICT_LABELS: Record<string, string> = {
  approve: "Đạt",
  revise: "Cần chỉnh sửa",
  block: "Bị chặn",
};

export const REVIEW_STATUS_LABELS: Record<string, string> = {
  pending: "Chờ duyệt",
  approved: "Đã duyệt",
  edited: "Đã sửa",
  rejected: "Từ chối",
};

export const REVIEW_RULE_LABELS: Record<string, string> = {
  policy: "Chính sách",
  grounded: "Căn cứ",
  brand_voice: "Giọng thương hiệu",
  safety: "An toàn",
};

export const SEVERITY_LABELS: Record<string, string> = {
  high: "Cao",
  medium: "Trung bình",
  low: "Thấp",
};

export const WORKSPACE_LABELS: Record<string, string> = {
  "moc-mien-florist": "Mộc Miên Florist",
  "iron-viet-fitness": "Iron Việt Fitness",
  "an-nhien-clinic": "An Nhiên Skin Clinic",
};

export function workspaceLabel(id?: string | null): string {
  if (!id) return "Doanh nghiệp";
  return WORKSPACE_LABELS[id] ?? "Doanh nghiệp đang chọn";
}

export interface DeliveryStatusMeta {
  state: "ok" | "warn" | "fail" | "na";
  label: string;
}

export const DELIVERY_STATUS_META: Record<MessengerSendStatus, { state: "ok" | "warn" | "fail"; label: string }> = {
  sent: { state: "ok", label: "Đã gửi" },
  blocked: { state: "warn", label: "Bị chặn" },
  failed: { state: "fail", label: "Gửi lỗi" },
};

export function getDeliveryStatusMeta(status?: string | null): DeliveryStatusMeta {
  const key = (status ?? "").trim().toLowerCase() as MessengerSendStatus;
  if (key && key in DELIVERY_STATUS_META) {
    return DELIVERY_STATUS_META[key];
  }
  return { state: "na", label: "Không xác định" };
}

export const DELIVERY_KIND_LABELS: Record<string, string> = {
  greeting: "Lời chào",
  reply: "Trả lời tự động",
  review_reply: "Trả lời sau duyệt",
  ticket_update: "Cập nhật ticket",
  notice: "Thông báo",
  manual: "Nhân viên gửi",
};

export function getDeliveryKindLabel(kind?: string | null): string {
  const key = (kind ?? "").trim().toLowerCase();
  if (!key) return "Tin nhắn";
  return DELIVERY_KIND_LABELS[key] ?? "Tin nhắn";
}

export const SEND_REASON_LABELS: Record<string, string> = {
  OUTSIDE_24H_WINDOW: "Ngoài 24 giờ",
  PAGE_NOT_CONNECTED: "Chưa kết nối fanpage",
  NO_PAGE_TOKEN: "Thiếu mã truy cập trang",
  GRAPH_ERROR: "Lỗi Meta Graph API",
  NETWORK_ERROR: "Lỗi kết nối mạng",
  EMPTY_TEXT: "Nội dung trống",
  NO_CONVERSATION: "Không có hội thoại",
};

export function getSendReasonLabel(reason?: string | null): string | null {
  const key = (reason ?? "").trim().toUpperCase();
  if (!key) return null;
  return SEND_REASON_LABELS[key] ?? "Lỗi gửi tin nhắn";
}
