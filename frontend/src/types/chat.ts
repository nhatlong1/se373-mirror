/**
 * Standardized API Data Contract for BizCare AI Helpdesk
 * Task P1-T3, P3-T13: Widget Streaming/Typing, Support Ticket, Domain Allowlist, Telegram-style Quick Menu
 */

export interface QuickMenuItem {
  id: string;
  label: string;
  description?: string;
  /** Menu con (nhánh chọn tiếp kiểu Telegram inline keyboard) */
  children?: QuickMenuItem[];
  /** Câu trả lời cố định đã kiểm chứng (fix cứng để không phải đi qua regex phân tích) */
  answer?: string;
  /** Hành động trực tiếp khi chọn mục */
  action?: "open_support_ticket" | "ask_agent";
  /** Câu gợi ý gửi lên agent nếu chọn action = "ask_agent" */
  agentPrompt?: string;
}

export interface ChatRequestPayload {
  workspace_id: string;
  session_id: string;
  message: string;
}

/** Cập nhật ticket do nhân viên đổi trạng thái (GET /api/chat/notifications), backend viết sẵn câu */
export interface TicketNotificationPayload {
  notification_id: string;
  ticket_id: string;
  text: string;
  created_at: string;
}

export interface ChatCitation {
  index: number;
  doc_id: string;
  title: string;
  section?: string;
  quote?: string;
  source_url?: string | null;
  show_quote?: boolean;
}

export interface ChatResponsePayload {
  reply: string;
  timestamp: string;
  run_id?: string;
  /** Use case đã trả lời: uc01 | uc02 | uc03 */
  handler?: string;
  /** "pending" khi câu trả lời đang chờ nhân viên duyệt */
  review_status?: string | null;
  review_id?: string | null;
  /** Trích dẫn tài liệu có cấu trúc (kèm URL doanh nghiệp nếu đã cấu hình) */
  citations?: ChatCitation[];
  /** True khi trợ lý đang chờ khách xác nhận thao tác ghi (đặt/đổi/hủy lịch...) */
  awaiting_confirmation?: boolean;
  /** Danh sách nhãn nút xác nhận do backend trả về (mặc định ["Đồng ý", "Không đồng ý"]) */
  confirmation_actions?: string[];
}

/** Câu trả lời nhân viên vừa duyệt xong (GET /api/chat/updates) */
export interface ChatUpdate {
  review_id: string;
  reply: string;
  status: string;
  timestamp: string;
  citations?: ChatCitation[];
}

export type ChatSessionEvent =
  | {
      type: "connected";
      workspace_id: string;
      session_id: string;
    }
  | ({
      type: "notification";
    } & TicketNotificationPayload)
  | ({
      type: "review_update";
    } & ChatUpdate);

export interface ChatEventsSubscribeOptions {
  signal?: AbortSignal;
  onOpen?: () => void;
  onError?: (err: unknown) => void;
}

export type MessageSender = "user" | "agent" | "system";

export interface ChatMessage {
  id: string;
  sender: MessageSender;
  text: string;
  /** Thời điểm dạng ISO 8601; component tự đổi sang kiểu "14:05" khi hiển thị */
  timestamp: string;
  /** Trạng thái gửi tin nhắn của khách: đang gửi, đã gửi, hoặc lỗi */
  status?: "sending" | "sent" | "error";
  /** Phân loại tin nhắn hệ thống: thông tin trung tính hoặc thông báo lỗi */
  variant?: "info" | "error";
  /** ID tin nhắn người dùng liên kết (dùng để ghép cặp thông báo lỗi khi bấm thử lại) */
  relatedMessageId?: string;
  /** Danh sách nguồn tài liệu được trích dẫn cho câu trả lời */
  citations?: ChatCitation[];
  /** True khi tin nhắn này đang chờ khách bấm nút Đồng ý / Không đồng ý */
  awaiting_confirmation?: boolean;
  /** Nhãn các nút xác nhận hiển thị ngay dưới tin nhắn */
  confirmation_actions?: string[];
  /** Mã phiếu hỗ trợ liên kết (từ POST /api/chat/tickets hoặc GET /api/chat/notifications) */
  ticket_id?: string;
  /** Trạng thái phiếu hỗ trợ do backend trả về */
  ticket_status?: string;
  /** Trạng thái duyệt câu trả lời của nhân viên (approved | edited | rejected) */
  review_status?: string;
}

export interface ChatSessionState {
  workspaceId: string;
  sessionId: string;
  messages: ChatMessage[];
  isOpen: boolean;
  isReady: boolean;
  isLoading: boolean;
  error: string | null;
}

export interface CreateSupportTicketPayload {
  workspace_id: string;
  session_id: string;
  phone: string;
  customer_name?: string | null;
  summary: string;
  details?: string | null;
  category?: string;
}

export interface CreateSupportTicketResponse {
  ticket_id: string;
  message: string;
  status: string;
  created_at: string;
}

export interface WidgetConfigResponse {
  workspace_id: string;
  public_key: string;
  allowed: boolean;
  allowed_domains: string[];
  profile?: Record<string, string>;
  session_id?: string;
  session_token?: string;
  session_expires_at?: string;
}
