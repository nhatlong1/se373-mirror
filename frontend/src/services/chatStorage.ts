import { ChatMessage, MessageSender } from "@/types";
import { CHAT_CONSTANTS } from "@/config/constants";

/** Những gì được lưu để khôi phục phiên sau khi tải lại trang */
export interface StoredChatSession {
  sessionId: string;
  messages: ChatMessage[];
  isOpen: boolean;
}

const KEY_PREFIX = "bizcare:chat:";
const SENDERS: MessageSender[] = ["user", "agent", "system"];

/*
 * Lưu phiên chat tạm thời trong sessionStorage của trình duyệt:
 * - theo từng tab: tải lại trang vẫn còn, đóng tab là mất;
 * - mỗi workspace một khoá riêng → đổi workspace không lẫn lịch sử;
 * - trình duyệt chặn bộ nhớ (chặn cookie bên thứ ba, ẩn danh...) → bỏ qua: widget vẫn chạy, chỉ không lưu.
 * Truy cập window.sessionStorage cũng có thể ném lỗi, nên mọi thao tác đều nằm trong try/catch.
 */

export function loadChatSession(workspaceId: string): StoredChatSession | null {
  try {
    const raw = window.sessionStorage.getItem(KEY_PREFIX + workspaceId);
    if (!raw) return null;
    const data: unknown = JSON.parse(raw);
    return isStoredChatSession(data) ? data : null;
  } catch {
    return null;
  }
}

export function saveChatSession(workspaceId: string, session: StoredChatSession): void {
  try {
    const trimmed: StoredChatSession = {
      ...session,
      messages: session.messages.slice(-CHAT_CONSTANTS.MAX_STORED_MESSAGES),
    };
    window.sessionStorage.setItem(KEY_PREFIX + workspaceId, JSON.stringify(trimmed));
  } catch {
    // Bị chặn hoặc hết dung lượng: bỏ qua, không làm hỏng widget
  }
}

/** Dữ liệu đọc từ trình duyệt có thể bị sửa tay hoặc thuộc phiên bản cũ → kiểm tra trước khi dùng */
function isStoredChatSession(value: unknown): value is StoredChatSession {
  if (typeof value !== "object" || value === null) return false;
  const session = value as Record<string, unknown>;
  return (
    typeof session.sessionId === "string" &&
    session.sessionId.length > 0 &&
    typeof session.isOpen === "boolean" &&
    Array.isArray(session.messages) &&
    session.messages.every(isChatMessage)
  );
}

function isChatMessage(value: unknown): value is ChatMessage {
  if (typeof value !== "object" || value === null) return false;
  const message = value as Record<string, unknown>;
  return (
    typeof message.id === "string" &&
    typeof message.text === "string" &&
    typeof message.timestamp === "string" &&
    SENDERS.includes(message.sender as MessageSender)
  );
}
