import { CHAT_TEXT, UI_TEXT } from "./constants";

/**
 * Thông tin CÔNG KHAI của từng workspace (doanh nghiệp) mà widget được phép hiển thị.
 * Chỉ ghi những thông tin nhóm đã chốt — không tự thêm giá, chính sách, địa chỉ...
 * Bao gồm public_key và allowed_domains theo de_tai_03 §1.5, BizCare §6.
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
  /** Public key dùng cho script nhúng widget (de_tai_03 §1.5) */
  publicKey?: string;
  /** Danh sách domain được phép nhúng widget (BizCare §6) */
  allowedDomains?: string[];
  /** Danh sách nút câu trả lời / hành động nhanh (tương tự inline buttons Telegram) */
  quickReplies?: string[];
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
      publicKey: "pk_live_moc_mien_florist_98f12",
      allowedDomains: [
        "localhost",
        "127.0.0.1",
        "mocmien.vn",
        "tiemhoamocmien.com",
        "demo.bizcare.vn",
      ],
      quickReplies: [
        "💐 Xem bảng giá hoa tươi",
        "🚚 Chính sách giao hàng & đổi trả",
        "⏰ Giờ mở cửa tiệm hoa",
        "📦 Tra cứu tình trạng đơn hàng",
        "🙋 Gặp nhân viên hỗ trợ",
      ],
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
      publicKey: "pk_live_iron_viet_fitness_42e61",
      allowedDomains: [
        "localhost",
        "127.0.0.1",
        "ironviet.vn",
        "ironvietfitness.com",
        "demo.bizcare.vn",
      ],
      quickReplies: [
        "🏋️ Bảng giá gói tập & Huấn luyện viên PT",
        "⏰ Giờ mở cửa các chi nhánh",
        "📅 Đăng ký lịch tập thử miễn phí",
        "💳 Chính sách bảo lưu & hoàn phí",
        "🙋 Gặp nhân viên hỗ trợ",
      ],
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
      publicKey: `pk_live_${workspaceId}`,
      allowedDomains: ["localhost", "127.0.0.1"],
      quickReplies: [
        "❓ Giới thiệu dịch vụ",
        "⏰ Thời gian hoạt động",
        "🙋 Gặp nhân viên hỗ trợ",
      ],
    }
  );
}
