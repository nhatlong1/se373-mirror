import { CHAT_TEXT, UI_TEXT } from "./constants";

/**
 * Thông tin CÔNG KHAI của từng workspace (doanh nghiệp) mà widget được phép hiển thị.
 * Chỉ ghi những thông tin nhóm đã chốt — không tự thêm giá, chính sách, địa chỉ...
 * workspace_id đang chờ nhóm trưởng xác nhận: nếu đổi thì chỉ cần sửa ở file này.
 */
export interface WorkspaceProfile {
  /** Trùng với workspace_id gửi lên backend */
  id: string;
  /** Tên hiển thị trên thanh tiêu đề widget */
  displayName: string;
  /** Tên ngắn dùng trong câu, vd "Mộc Miên" */
  shortName?: string;
  /** Câu chào đầu theo giọng thương hiệu, có câu tự giới thiệu là trợ lý AI */
  greeting: string;
  hotline?: string;
  /** Giờ hotline hỗ trợ (không phải giờ mở cửa) */
  hotlineHours?: string;
  zalo?: string;
}

const WORKSPACES = new Map<string, WorkspaceProfile>([
  [
    "moc-mien-florist",
    {
      id: "moc-mien-florist",
      displayName: "Mộc Miên Florist",
      shortName: "Mộc Miên",
      greeting: "Dạ, Mộc Miên xin chào anh/chị ạ! Em là trợ lý AI của tiệm.",
      hotline: "0292 3 868 186",
      hotlineHours: "07:00–21:00",
      zalo: "0939 868 186",
    },
  ],
  [
    "iron-viet-fitness",
    {
      id: "iron-viet-fitness",
      displayName: "Iron Việt Fitness",
      shortName: "Iron Việt",
      greeting:
        "Dạ, Iron Việt xin chào anh/chị ạ! Em là IronBot, trợ lý AI của phòng tập.",
      hotline: "1900 8686 88",
      hotlineHours: "06:00–22:00",
    },
  ],
]);

/**
 * Lấy thông tin workspace theo id.
 * Id lạ → bản chung chung (không có hotline), không bao giờ dùng thông tin của tiệm khác.
 */
export function getWorkspaceProfile(workspaceId: string): WorkspaceProfile {
  return (
    WORKSPACES.get(workspaceId) ?? {
      id: workspaceId,
      displayName: UI_TEXT.GENERIC_TITLE,
      greeting: CHAT_TEXT.GENERIC_GREETING,
    }
  );
}
