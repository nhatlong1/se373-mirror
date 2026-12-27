/**
 * Utility function to conditionally join CSS class names
 */
export function cn(...inputs: (string | undefined | null | false)[]) {
  return inputs.filter(Boolean).join(" ");
}

/**
 * Tạo id ngẫu nhiên dạng UUID v4 (dùng cho session_id và id tin nhắn).
 * crypto.randomUUID() chỉ có trên trang https hoặc localhost; mở widget bằng địa chỉ http khác
 * (vd IP mạng LAN) thì tự ghép UUID từ crypto.getRandomValues().
 */
export function createId(): string {
  if (typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  bytes[6] = (bytes[6] & 0x0f) | 0x40; // version 4
  bytes[8] = (bytes[8] & 0x3f) | 0x80; // variant 10xx
  const hex = Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
}

const MESSAGE_TIME_FORMATTER = new Intl.DateTimeFormat("vi-VN", {
  hour: "2-digit",
  minute: "2-digit",
});

/** Đổi thời điểm ISO thành giờ:phút kiểu Việt Nam, vd "14:05". Sai định dạng → chuỗi rỗng. */
export function formatMessageTime(isoTimestamp: string): string {
  const date = new Date(isoTimestamp);
  if (Number.isNaN(date.getTime())) return "";
  return MESSAGE_TIME_FORMATTER.format(date);
}
