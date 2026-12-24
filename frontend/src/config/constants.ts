import type { WorkspaceProfile } from "./workspaces";

export const CHAT_CONSTANTS = {
  /** Độ trễ giả lập của mockChatClient (ms) */
  MIN_LATENCY_MS: 500,
  MAX_LATENCY_MS: 1000,
  /** Thời gian hiệu ứng đóng/mở (ms) — phải khớp class duration-300 trong các component widget */
  WIDGET_ANIMATION_MS: 300,
  /** Chờ backend thật tối đa bao lâu (ms) rồi báo lỗi */
  API_TIMEOUT_MS: 60000,
  /** Số ký tự tối đa của một tin khách gửi (khớp backend CHAT_MESSAGE_MAX_CHARS) */
  MAX_MESSAGE_LENGTH: 2000,
  /** Maximum number of messages kept in localStorage */
  MAX_STORED_MESSAGES: 100,
  /** A stored chat session older than this (no activity) is dropped and a new one is started: 7 days */
  SESSION_TTL_MS: 7 * 24 * 60 * 60 * 1000,
  /** Bao lâu hỏi backend một lần xem nhân viên có cập nhật ticket của phiên này không (ms) */
  NOTIFICATION_POLL_MS: 10000,
  /** Khi có câu trả lời đang chờ nhân viên duyệt: bao lâu hỏi backend một lần (ms) */
  REVIEW_POLL_INTERVAL_MS: 4000,
};

/** Tên các tin postMessage giữa widget (trong iframe) và trang nhúng (public/embed.js) */
export const HOST_EVENTS = {
  /** widget → trang cha: khung chat đang mở */
  EXPAND: "BIZCARE_WIDGET_EXPAND",
  /** widget → trang cha: khung chat đã thu nhỏ */
  MINIMIZE: "BIZCARE_WIDGET_MINIMIZE",
  /** trang cha → widget: { fullscreen: boolean } */
  LAYOUT: "BIZCARE_HOST_LAYOUT",
} as const;

/** Chữ cố định trên Staff Inbox (P3-T14) */
export const STAFF_UI_TEXT = {
  LOGIN_TITLE: "Đăng nhập Staff Inbox",
  LOGIN_SUBTITLE: "Dành cho nhân viên CSKH hoặc chủ doanh nghiệp.",
  USERNAME_LABEL: "Tên đăng nhập",
  PASSWORD_LABEL: "Mật khẩu", // pragma: allowlist secret
  LOGIN_BUTTON: "Đăng nhập",
  LOGGING_IN: "Đang đăng nhập...",
  LOGIN_FAILED: "Đăng nhập thất bại",
  ROLE_FORBIDDEN: "Tài khoản này không có quyền truy cập Staff Inbox.",
  SESSION_CHECKING: "Đang kiểm tra phiên đăng nhập...",
  LOGOUT: "Đăng xuất",
  TAB_TICKETS: "Ticket",
  TAB_REVIEWS: "Duyệt phản hồi",
  TAB_TRACES: "Tiến trình Agent",
  TAB_ARIA_LABEL: "Khu vực làm việc của Staff Inbox",
  TRACE_PANEL_TITLE: "Tiến trình & kết quả xử lý",
  TRACE_PANEL_DESC:
    "Mỗi tin nhắn của khách là một lượt xử lý: các bước đã chạy, công cụ đã dùng, bước kiểm duyệt và chi phí. Chỉ hiện dữ liệu của doanh nghiệp đang chọn.",
  REPLY_TITLE: "Phản hồi khách hàng",
  REPLY_PLACEHOLDER: "Nhập nội dung phản hồi gửi khách...",
  REPLY_NOTIFY: "Gửi ngay cho khách (widget/Messenger trong 24h)",
  REPLY_BUTTON: "Gửi phản hồi",
  REPLY_SENDING: "Đang gửi...",
  REPLY_SENT: "Đã gửi phản hồi cho khách.",
  REPLY_CLOSED: "Ticket đã đóng: không thể phản hồi. Hãy tạo ticket mới nếu khách còn vấn đề.",
  OPEN_TRACE: "Xem tiến trình đầy đủ",
  NO_CONVERSATION: "Ticket này chưa có hội thoại để mở trace.",
  TRACE_CONVERSATION_FILTER: "Đang lọc theo hội thoại",
  CLEAR_FILTER: "Bỏ lọc",
  QUEUE_ERROR_TITLE: "Không thể tải danh sách ticket",
  QUEUE_RETRY: "Thử lại",
} as const;

/** Account popover + session management (Part 1) */
export const SESSION_UI_TEXT = {
  TITLE: "Phiên đăng nhập",
  SUBTITLE: "Các thiết bị đang đăng nhập bằng tài khoản này.",
  CURRENT_BADGE: "Thiết bị này",
  REVOKE_OTHERS: "Đăng xuất thiết bị khác",
  REVOKE_ALL: "Đăng xuất tất cả thiết bị",
  CONFIRM_PROMPT:
    "Đăng xuất tất cả các thiết bị khác? Thiết bị này vẫn được giữ đăng nhập.",
  CONFIRM_ALL_PROMPT:
    "Đăng xuất tất cả thiết bị, bao gồm cả thiết bị này? Bạn sẽ cần đăng nhập lại ngay sau đó.",
  CONFIRM: "Xác nhận",
  CANCEL: "Hủy",
  EMPTY: "Không tìm thấy phiên đăng nhập nào.",
  LOADING: "Đang tải danh sách phiên...",
  ERROR: "Không thể tải danh sách phiên đăng nhập.",
  RETRY: "Thử lại",
  SUCCESS: "Đã đăng xuất các thiết bị khác.",
  SUCCESS_ALL: "Đã đăng xuất khỏi tất cả thiết bị.",
  REVOKED_NONE: "Không có thiết bị nào khác cần đăng xuất.",
  REVOKING: "Đang đăng xuất...",
  CREATED_LABEL: "Đăng nhập lúc",
  EXPIRES_LABEL: "Hết hạn",
} as const;

/** Labels for the keyboard-operable account popover */
export const ACCOUNT_UI_TEXT = {
  OPEN_MENU: "Mở menu tài khoản",
  MENU_LABEL: "Menu tài khoản",
  ACCOUNT: "Tài khoản",
  LOGOUT: "Đăng xuất",
  LOGGING_OUT: "Đang đăng xuất...",
} as const;

/** Shortcut hint shown inside the ticket queue search box */
export const SEARCH_SHORTCUT_LABEL = "⌘K";

/** Generic accessible labels shared by the UI primitives */
export const UI_LABELS = {
  CLOSE: "Đóng",
  CLOSE_NOTICE: "Đóng thông báo",
  LOADING: "Đang tải...",
} as const;

/** Chữ cố định trên giao diện widget */
export const UI_TEXT = {
  AI_NOTICE: "Bạn đang trò chuyện với trợ lý AI",
  PENDING_REVIEW_BANNER:
    "Nhân viên đang kiểm tra phản hồi cho anh/chị · Tự động cập nhật khi có kết quả",
  PENDING_REVIEW_LAUNCHER_STATUS: "đang chờ nhân viên phản hồi",
  UNREAD_MESSAGES_SUFFIX: "tin nhắn mới",
  TALK_TO_HUMAN: "Gặp nhân viên",
  TALK_TO_HUMAN_HINT: "Xem cách liên hệ nhân viên hỗ trợ",
  ONLINE_STATUS: "Đang trực · Trợ lý AI",
  OFFLINE_STATUS: "Ngoại tuyến",
  MINIMIZE: "Thu nhỏ khung chat",
  OPEN_CHAT: "Mở khung chat hỗ trợ",
  CHAT_WINDOW_LABEL: "Khung chat hỗ trợ khách hàng",
  CHAT_LOG_LABEL: "Nội dung cuộc trò chuyện",
  EMPTY_CHAT: "Cuộc trò chuyện sẽ bắt đầu ở đây.",
  TYPING: "Trợ lý AI đang trả lời...",
  INPUT_PLACEHOLDER: "Nhắn cho trợ lý...",
  INPUT_LABEL: "Nội dung tin nhắn",
  SEND: "Gửi tin nhắn",
  STOP: "Dừng trả lời",
  RETRY: "Thử lại",
  RETRY_MESSAGE_LABEL: "Gửi lại tin nhắn",
  GENERIC_TITLE: "Hỗ trợ khách hàng",
  BLOCKED_TITLE: "Tạm thời chưa thể kết nối khung chat",
  BLOCKED_DETAIL:
    "Cửa hàng đang cập nhật hệ thống hỗ trợ. Anh/chị vui lòng thử lại sau ít phút.",
  BLOCKED_RETRY: "Thử lại",
};

/** Nội dung các tin nhắn cố định mà widget tự hiển thị */
export const CHAT_TEXT = {
  GENERIC_GREETING: "Dạ, xin chào anh/chị ạ! Em là trợ lý AI chăm sóc khách hàng.",
  NO_CONTACT_INFO:
    "Dạ, hiện em chưa có thông tin liên hệ của cửa hàng. Anh/chị vui lòng liên hệ trực tiếp cửa hàng để gặp nhân viên ạ.",
  SEND_ERROR: "Chưa gửi được tin nhắn. Vui lòng thử lại sau ít phút.",
};

/** Vd "0292 3 868 186 (07:00–21:00)" */
export function formatHotline(ws: Pick<WorkspaceProfile, "hotline" | "hotlineHours">): string {
  return ws.hotlineHours ? `${ws.hotline} (${ws.hotlineHours})` : `${ws.hotline}`;
}

/** Tin nhắn đầu tiên của mỗi hội thoại: nói rõ là trợ lý AI và cách gặp nhân viên (yêu cầu của đề tài) */
export function buildWelcomeMessage(ws: WorkspaceProfile): string {
  const contacts: string[] = [];
  if (ws.hotline) contacts.push(`gọi hotline ${formatHotline(ws)}`);
  if (ws.zalo) contacts.push(`nhắn Zalo ${ws.zalo}`);
  const contactPart = contacts.length ? ` hoặc ${contacts.join(" / ")}` : "";
  return `${ws.greeting} Khi cần gặp nhân viên, anh/chị bấm nút "${UI_TEXT.TALK_TO_HUMAN}" ở đầu khung chat${contactPart} ạ.`;
}

/** Câu hướng dẫn khi khách bấm "Gặp nhân viên" (chỉ dùng kênh liên hệ của đúng workspace) */
export function buildEscalationMessage(ws: WorkspaceProfile): string {
  const channels: string[] = [];
  if (ws.hotline) channels.push(`gọi hotline ${formatHotline(ws)}`);
  if (ws.zalo) channels.push(`nhắn Zalo ${ws.zalo}`);
  if (channels.length === 0) return CHAT_TEXT.NO_CONTACT_INFO;
  return `Dạ, để gặp nhân viên của ${ws.shortName ?? ws.displayName}, anh/chị vui lòng ${channels.join(" hoặc ")} ạ.`;
}

export type MockReplyType =
  | "HUMAN"
  | "ORDER"
  | "BOOKING"
  | "PRICE"
  | "HOURS"
  | "GREETING"
  | "THANKS"
  | "DEFAULT";

/** Câu trả lời mẫu của mockChatClient — KHÔNG đưa giá, chính sách hay con số chưa được xác nhận */
export const MOCK_REPLIES: Record<MockReplyType, (ws: WorkspaceProfile) => string> = {
  HUMAN: buildEscalationMessage,
  ORDER: () =>
    "Dạ, anh/chị vui lòng gửi giúp em mã đơn hàng và số điện thoại người đặt để em kiểm tra ạ.",
  BOOKING: () =>
    "Dạ, anh/chị vui lòng gửi giúp em mã lịch hẹn và số điện thoại đã dùng khi đặt lịch để em kiểm tra ạ.",
  PRICE: (ws) =>
    ws.hotline
      ? `Dạ, hiện em chưa có bảng giá để báo chính xác cho anh/chị ạ. Anh/chị vui lòng gọi hotline ${formatHotline(ws)} để nhân viên báo giá ạ.`
      : "Dạ, hiện em chưa có bảng giá để báo chính xác cho anh/chị ạ. Anh/chị vui lòng liên hệ trực tiếp cửa hàng để được báo giá ạ.",
  HOURS: (ws) =>
    ws.hotline
      ? `Dạ, em chưa có thông tin giờ mở cửa chính xác ạ. Anh/chị có thể gọi hotline ${formatHotline(ws)} để nhân viên báo giúp ạ.`
      : "Dạ, em chưa có thông tin giờ mở cửa chính xác ạ. Anh/chị vui lòng liên hệ trực tiếp cửa hàng ạ.",
  GREETING: () => "Dạ, em chào anh/chị ạ! Anh/chị cần em hỗ trợ gì ạ?",
  THANKS: () => "Dạ, em cảm ơn anh/chị ạ! Anh/chị cần hỗ trợ thêm gì cứ nhắn em nhé.",
  DEFAULT: () =>
    `Dạ, em đã nhận được tin nhắn của anh/chị ạ. Hiện em đang chạy bản thử nghiệm nên chỉ trả lời được vài câu mẫu (tra đơn, lịch hẹn, giá, giờ mở cửa). Anh/chị cần hỗ trợ ngay vui lòng bấm nút "${UI_TEXT.TALK_TO_HUMAN}" ạ.`,
};
