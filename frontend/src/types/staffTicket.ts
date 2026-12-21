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
    order_or_booking?: string;
    [key: string]: any;
  };
  conversation_id?: string | null;
  run_id?: string | null;
  history: HistoryEntry[];
}

export interface AgentTraceData {
  run_id: string;
  workspace_id: string;
  conversation_id?: string;
  started_at?: string;
  finished_at?: string;
  latency_ms?: number;
  tokens_prompt?: number;
  tokens_completion?: number;
  tools_called?: Array<{
    name: string;
    arguments?: any;
    result_status?: string;
  }>;
  ungrounded_facts_count?: number;
  verified_info?: Record<string, any>;
  [key: string]: any;
}

export interface StaffTicketDetailResponse {
  ticket: StaffTicketDetail;
  agent_trace?: AgentTraceData | null;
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

export const PRIORITY_COLORS: Record<TicketPriority, { bg: string; text: string; border: string }> = {
  urgent: { bg: "bg-red-500/10", text: "text-red-600 dark:text-red-400", border: "border-red-500/30" },
  high: { bg: "bg-amber-500/10", text: "text-amber-600 dark:text-amber-400", border: "border-amber-500/30" },
  normal: { bg: "bg-blue-500/10", text: "text-blue-600 dark:text-blue-400", border: "border-blue-500/30" },
  low: { bg: "bg-zinc-500/10", text: "text-zinc-600 dark:text-zinc-400", border: "border-zinc-500/30" },
};

export const STATUS_COLORS: Record<TicketStatus, { bg: string; text: string; border: string }> = {
  open: { bg: "bg-purple-500/10", text: "text-purple-600 dark:text-purple-400", border: "border-purple-500/30" },
  in_progress: { bg: "bg-blue-500/10", text: "text-blue-600 dark:text-blue-400", border: "border-blue-500/30" },
  waiting_customer: { bg: "bg-amber-500/10", text: "text-amber-600 dark:text-amber-400", border: "border-amber-500/30" },
  resolved: { bg: "bg-emerald-500/10", text: "text-emerald-600 dark:text-emerald-400", border: "border-emerald-500/30" },
  closed: { bg: "bg-zinc-500/10", text: "text-zinc-600 dark:text-zinc-400", border: "border-zinc-500/30" },
};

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
