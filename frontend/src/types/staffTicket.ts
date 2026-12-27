/**
 * Staff Ticket types and state machine constraints (BizCare §5.3, §3.6.a; de_tai_03 UC-04, §5.c).
 */

export type TicketStatus =
  | "open"
  | "in_progress"
  | "waiting_customer"
  | "resolved"
  | "closed";

export type TicketPriority = "urgent" | "high" | "normal" | "low";

export type TicketChannel = "widget" | "messenger" | string;

export interface HistoryEntry {
  at: string;
  actor: "agent" | "staff" | "system" | "customer";
  action: string;
  from_status?: TicketStatus | null;
  to_status?: TicketStatus | null;
  note?: string | null;
}

export interface StaffTicketSummary {
  ticket_id: string;
  workspace_id: string;
  category: string;
  priority: TicketPriority;
  priority_reason: string;
  summary: string;
  status: TicketStatus;
  status_label: string;
  channel?: TicketChannel;
  customer_ref: string;
  customer_phone: string;
  related_order_or_booking?: string | null;
  created_at: string;
  updated_at: string;
}

export interface StaffTicketDetail extends StaffTicketSummary {
  details: string;
  verified_customer_info: {
    customer_phone?: string;
    customer_name?: string;
    customer_email?: string;
    order_or_booking?: string;
    [key: string]: unknown;
  };
  conversation_id?: string | null;
  run_id?: string | null;
  history: HistoryEntry[];
}

/** Staff Inbox ticket detail. No agent trace: process logs are owner-only (Portal > Tiến trình). */
export interface StaffTicketDetailResponse {
  ticket: StaffTicketDetail;
}

export const STATUS_LABELS_VI: Record<TicketStatus, string> = {
  open: "Mới tiếp nhận",
  in_progress: "Đang xử lý",
  waiting_customer: "Chờ khách phản hồi",
  resolved: "Đã giải quyết",
  closed: "Đã đóng",
};

export const PRIORITY_LABELS_VI: Record<TicketPriority, string> = {
  urgent: "Cấp thiết",
  high: "Cao",
  normal: "Bình thường",
  low: "Thấp",
};

export const CHANNEL_LABELS_VI: Record<string, string> = {
  widget: "Kênh: widget",
  messenger: "Kênh: messenger",
};

/**
 * Vietnamese names for every backend `Category` slug plus common fallbacks,
 * so a raw `snake_case` value never surfaces in the UI.
 */
export const CATEGORY_LABELS_VI: Record<string, string> = {
  order_problem: "Vấn đề đơn hàng",
  service_problem: "Vấn đề dịch vụ",
  health_safety: "Sức khỏe & an toàn",
  billing: "Thanh toán / hóa đơn",
  refund_return: "Hoàn tiền / đổi trả",
  booking_change: "Thay đổi lịch hẹn",
  account_data: "Tài khoản & dữ liệu",
  other: "Khác",
  complaint: "Khiếu nại",
  booking: "Đặt lịch",
  general_inquiry: "Hỏi thông tin",
};

export function formatCategoryLabel(category?: string | null): string {
  if (!category) return "Khác";
  if (CATEGORY_LABELS_VI[category]) return CATEGORY_LABELS_VI[category];
  const cleaned = category.replace(/_/g, " ").trim();
  return cleaned ? cleaned.charAt(0).toUpperCase() + cleaned.slice(1) : "Khác";
}

/**
 * Strict state transitions allowed for staff according to ticket state machine (§3.6.a).
 */
export const ALLOWED_STAFF_TRANSITIONS: Record<TicketStatus, TicketStatus[]> = {
  open: ["in_progress"],
  in_progress: ["waiting_customer", "resolved"],
  waiting_customer: ["in_progress", "resolved"],
  resolved: ["closed", "in_progress"],
  closed: [], // Final state
};
