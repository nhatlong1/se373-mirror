import { QuickMenuItem } from "@/types";
import { CHAT_TEXT, UI_TEXT, formatHotline } from "./constants";

/**
 * Thông tin CÔNG KHAI của từng workspace (doanh nghiệp) mà widget được phép hiển thị.
 * Chỉ ghi những thông tin nhóm đã chốt (từ agent.yaml / policy.yaml / widget.json) — không tự thêm giá, chính sách, địa chỉ...
 * Bao gồm public_key, allowed_domains (de_tai_03 §1.5, BizCare §6) và popup menu trả lời cố định kiểu Telegram.
 */
export interface WidgetTheme {
  /** Màu nhấn chính, dùng cho nút gửi, menu và các chi tiết nhỏ */
  accent: string;
  /** Nền nhạt cùng tông, dùng cho banner AI và trạng thái hover */
  accentSoft: string;
}

export interface WorkspaceProfile {
  /** Trùng với workspace_id gửi lên backend */
  id: string;
  /** Tên thương hiệu / doanh nghiệp */
  displayName: string;
  /** Tên trợ lý AI cấu hình trên Portal (ưu tiên làm tên hiển thị khung chat) */
  assistantName?: string;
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
  /** Bảng màu riêng của từng doanh nghiệp cho widget */
  theme?: WidgetTheme;
  /** Chế độ giao diện widget: sáng (light) hoặc tối (dark) */
  widgetTheme?: "light" | "dark";
  /** Gợi ý mẫu (placeholder) cho ô tóm tắt vấn đề trong biểu mẫu hỗ trợ */
  summaryPlaceholder?: string;
  /** Popup menu phân nhánh dạng fix cứng câu trả lời (giống menu Telegram bot, giảm phụ thuộc regex agent) */
  quickMenu?: QuickMenuItem[];
}

/** Widget dùng chung cho workspace chưa cấu hình màu thương hiệu. */
export const DEFAULT_WIDGET_THEME: WidgetTheme = {
  accent: "#3F5B4C",
  accentSoft: "#E9EFEA",
};

const WORKSPACES = new Map<string, WorkspaceProfile>([
  [
    "moc-mien-florist",
    {
      id: "moc-mien-florist",
      displayName: "Mộc Miên Florist",
      assistantName: "Trợ lý Mộc Miên",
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
        "mocmienflorist.vn",
        "tiemhoamocmien.com",
        "demo.bizcare.vn",
      ],
      theme: {
        accent: "#982E39",
        accentSoft: "#F4E6E6",
      },
      quickMenu: [
        {
          id: "mm-policy",
          label: "📋 Chính sách đặt lịch & hoàn cọc",
          description: "Quy định đặt tư vấn, đổi lịch và hoàn cọc sự kiện",
          children: [
            {
              id: "mm-policy-booking",
              label: "📅 Đặt & đổi lịch tư vấn (TV)",
              answer:
                "Dạ, theo quy định của Mộc Miên Florist: lịch tư vấn cần đặt trước tối thiểu 24 giờ (tối đa trước 90 ngày). Anh/chị được đổi lịch miễn phí trước giờ hẹn ít nhất 12 giờ (tối đa 2 lần); đổi muộn hơn cần nhân viên phê duyệt ạ.",
            },
            {
              id: "mm-policy-deposit",
              label: "💳 Hoàn cọc sự kiện",
              answer:
                "Dạ, chính sách hoàn cọc sự kiện của Mộc Miên: hủy trước ≥ 30 ngày hoàn 100% cọc; trước 15–29 ngày hoàn 50% cọc; dưới 15 ngày không hoàn cọc. Mọi yêu cầu hoàn tiền đều cần gửi yêu cầu hỗ trợ để nhân viên xác nhận ạ.",
            },
            {
              id: "mm-policy-refund",
              label: "🔄 Yêu cầu đổi trả / hoàn tiền",
              answer:
                "Dạ, trợ lý AI không tự hứa hoàn tiền, giảm giá hay đổi trả ngoài quy định. Nếu đơn hoa có vấn đề, anh/chị vui lòng bấm nút 'Gặp nhân viên' để gửi yêu cầu hỗ trợ cho nhân viên xử lý ngay ạ.",
            },
          ],
        },
        {
          id: "mm-contact",
          label: "📞 Hotline & Giờ trực CSKH",
          description: "Thông tin liên hệ trực tiếp Mộc Miên Florist",
          answer:
            "Dạ, hotline Mộc Miên Florist là 0292 3 868 186 (nhân viên trực 07:00–21:00 hằng ngày) và Zalo 0939 868 186 ạ. Anh/chị cũng có thể bấm 'Gặp nhân viên' để tạo phiếu hỗ trợ bất cứ lúc nào.",
        },
        {
          id: "mm-order-help",
          label: "📦 Tra cứu đơn hoa / lịch tư vấn",
          description: "Hướng dẫn cung cấp mã đơn hoặc gửi yêu cầu tra cứu",
          answer:
            "Dạ, để tra cứu đơn hoa (hoặc lịch tư vấn mã TV), anh/chị vui lòng nhắn giúp em mã đơn hàng và số điện thoại đặt hàng để hệ thống kiểm tra chính xác cho mình ạ.",
        },
        {
          id: "mm-support",
          label: "🙋 Gặp nhân viên",
          description: "Mở biểu mẫu gửi yêu cầu hỗ trợ để nhân viên liên hệ lại",
          action: "open_support_ticket",
        },
      ],
    },
  ],
  [
    "iron-viet-fitness",
    {
      id: "iron-viet-fitness",
      displayName: "Iron Việt Fitness",
      assistantName: "IronBot",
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
      theme: {
        accent: "#B52E27",
        accentSoft: "#F8E6E3",
      },
      quickMenu: [
        {
          id: "iv-booking",
          label: "🏋️ Quy định đặt & hủy lịch tập",
          description: "Lịch lớp tập nhóm (Class) và HLV cá nhân (PT)",
          children: [
            {
              id: "iv-booking-class",
              label: "🗓️ Lớp tập nhóm (Class)",
              answer:
                "Dạ, lớp tập nhóm tại Iron Việt cho phép đặt trước tối thiểu 1 giờ (tối đa 7 ngày) và đổi lịch tối đa 3 lần trước giờ học ít nhất 2 giờ. Hủy miễn phí trước 4 giờ; hủy muộn áp dụng phí 50.000đ hoặc cần quản lý duyệt ạ.",
            },
            {
              id: "iv-booking-pt",
              label: "💪 Buổi tập với PT cá nhân",
              answer:
                "Dạ, lịch tập với HLV cá nhân (PT) cần đặt, đổi hoặc hủy miễn phí trước ít nhất 12 giờ (tối đa 2 lần đổi). Hủy muộn hơn 12 giờ chịu phí 50% theo quy định và cần quản lý phòng tập xác nhận ạ.",
            },
          ],
        },
        {
          id: "iv-contact",
          label: "📞 Hotline & Giờ trực CSKH",
          description: "Tổng đài hỗ trợ hội viên Iron Việt",
          answer:
            "Dạ, tổng đài hỗ trợ hội viên Iron Việt Fitness là 1900 8686 88 (nhân viên trực 06:00–22:00) ạ. Anh/chị cũng có thể bấm 'Gặp nhân viên' để tạo phiếu hỗ trợ ngay trên khung chat.",
        },
        {
          id: "iv-refund",
          label: "💳 Bảo lưu, hoàn phí & miễn phí hủy",
          description: "Chính sách xét duyệt bởi quản lý phòng tập",
          answer:
            "Dạ, trợ lý AI không tự cam kết hoàn tiền gói tập, miễn phí hủy muộn hay tặng buổi PT ngoài quy định. Mọi yêu cầu bảo lưu/hoàn phí cần gửi yêu cầu hỗ trợ để quản lý phòng tập xem xét và phản hồi chính thức ạ.",
        },
        {
          id: "iv-support",
          label: "🙋 Gặp nhân viên",
          description: "Mở biểu mẫu gửi yêu cầu hỗ trợ để nhân viên liên hệ lại",
          action: "open_support_ticket",
        },
      ],
    },
  ],
  [
    "an-nhien-clinic",
    {
      id: "an-nhien-clinic",
      displayName: "An Nhiên Skin Clinic",
      assistantName: "Trợ lý An Nhiên",
      shortName: "An Nhiên",
      greeting:
        "Dạ, An Nhiên Skin Clinic xin chào anh/chị ạ! Em là trợ lý AI của phòng khám, hỗ trợ đặt lịch khám da liễu, tra cứu bảng giá và đặt dược mỹ phẩm chính hãng.",
      hotline: "0236 3 888 999",
      hotlineHours: "08:00–20:00",
      zalo: "0905 888 999",
      publicKey: "pk_live_an_nhien_clinic_73a91",
      allowedDomains: [
        "localhost",
        "127.0.0.1",
        "annhienclinic.vn",
        "demo.bizcare.vn",
      ],
      theme: {
        accent: "#0F766E",
        accentSoft: "#E6F4F1",
      },
      quickMenu: [
        {
          id: "an-booking",
          label: "🩺 Đặt lịch khám & liệu trình",
          description: "Quy định đặt, đổi và huỷ lịch tại An Nhiên",
          answer:
            "Dạ, anh/chị có thể đặt lịch khám bác sĩ da liễu (trước 2 giờ), lấy nhân mụn y khoa (trước 4 giờ) hoặc Laser Pico (trước 12 giờ) ngay trên khung chat. Vui lòng cho em biết ngày giờ, chi nhánh (Hải Châu / Sơn Trà) và tình trạng da cần tư vấn ạ.",
        },
        {
          id: "an-order",
          label: "🧴 Đặt dược mỹ phẩm chính hãng",
          description: "Giao tận nơi hoặc nhận tại phòng khám",
          answer:
            "Dạ, An Nhiên hỗ trợ đặt trực tiếp sữa rửa mặt, kem chống nắng y khoa, serum và kem phục hồi ngay qua chat (miễn phí giao nội thành Đà Nẵng cho đơn từ 500.000đ). Anh/chị cần tìm dòng sản phẩm nào cứ nhắn em ạ.",
        },
        {
          id: "an-contact",
          label: "📞 Hotline & Chi nhánh Đà Nẵng",
          description: "Liên hệ trực tiếp phòng khám",
          answer:
            "Dạ, hotline An Nhiên Skin Clinic là 0236 3 888 999 (08:00–20:00 hằng ngày) và Zalo 0905 888 999. Hai chi nhánh: 118 Nguyễn Văn Linh (Hải Châu) và 42 Võ Nguyên Giáp (Sơn Trà), TP. Đà Nẵng ạ.",
        },
        {
          id: "an-support",
          label: "🙋 Gặp nhân viên",
          description: "Gửi yêu cầu hỗ trợ tới điều dưỡng / tư vấn viên phòng khám",
          action: "open_support_ticket",
        },
      ],
    },
  ],
]);

/** Public profile the owner sets on the portal (S6/S7), returned by /api/chat/widget-config. */
export interface PublicProfileOverride {
  brand_name?: string;
  assistant_name?: string;
  greeting?: string;
  hotline?: string;
  zalo?: string;
  widget_theme?: "light" | "dark";
}

const CONTACT_QUICK_MENU_IDS = new Set(["mm-contact", "iv-contact", "an-contact"]);

function buildContactQuickAnswer(
  ws: Pick<WorkspaceProfile, "displayName" | "hotline" | "hotlineHours" | "zalo">
): string {
  const channels: string[] = [];
  if (ws.hotline) channels.push(`hotline ${formatHotline(ws)}`);
  if (ws.zalo) channels.push(`Zalo ${ws.zalo}`);
  if (channels.length === 0) {
    return `Dạ, hiện ${ws.displayName} chưa cập nhật hotline hay Zalo công khai. Anh/chị vui lòng bấm "${UI_TEXT.TALK_TO_HUMAN}" để gửi yêu cầu hỗ trợ trực tiếp cho nhân viên ạ.`;
  }
  return `Dạ, thông tin liên hệ của ${ws.displayName}: ${channels.join(" và ")} ạ. Anh/chị cũng có thể bấm "${UI_TEXT.TALK_TO_HUMAN}" để gửi yêu cầu hỗ trợ bất cứ lúc nào.`;
}

function hydrateQuickMenuContacts(
  items: QuickMenuItem[] | undefined,
  ws: Pick<WorkspaceProfile, "displayName" | "hotline" | "hotlineHours" | "zalo">
): QuickMenuItem[] | undefined {
  if (!items) return undefined;
  return items.map((item) => {
    const nextItem: QuickMenuItem = CONTACT_QUICK_MENU_IDS.has(item.id)
      ? { ...item, answer: buildContactQuickAnswer(ws) }
      : item;
    if (!nextItem.children) return nextItem;
    return {
      ...nextItem,
      children: hydrateQuickMenuContacts(nextItem.children, ws),
    };
  });
}

/**
 * Built-in profile overridden by the portal values (only the fields the owner actually set).
 * Hotline / Zalo come only from the portal once it answered: a contact the owner cleared stays cleared, the same
 * values the agent's replies use (backend widget.json), never a stale built-in number.
 */
export function withPublicProfile(base: WorkspaceProfile, override?: PublicProfileOverride): WorkspaceProfile {
  if (!override) return base;
  const brandName = override.brand_name?.trim() || "";
  const assistantName = override.assistant_name?.trim() || "";
  const renamed = Boolean(brandName && brandName !== base.displayName);
  const rawTheme = override.widget_theme?.trim().toLowerCase();
  const widgetTheme = rawTheme === "dark" ? "dark" : rawTheme === "light" ? "light" : base.widgetTheme;
  const displayName = brandName || base.displayName;
  const hotline = override.hotline?.trim() || undefined;
  const hotlineHours = hotline && hotline === base.hotline ? base.hotlineHours : undefined;
  const zalo = override.zalo?.trim() || undefined;
  const resolvedContacts = { displayName, hotline, hotlineHours, zalo };

  return {
    ...base,
    displayName,
    assistantName: assistantName || base.assistantName,
    shortName: renamed ? brandName : base.shortName,
    greeting: override.greeting?.trim() || base.greeting,
    hotline,
    hotlineHours,
    zalo,
    widgetTheme,
    quickMenu: hydrateQuickMenuContacts(base.quickMenu, resolvedContacts),
  };
}

/** Ưu tiên tên trợ lý (assistant_name cấu hình trên Portal) làm tên hiển thị cuộc trò chuyện. */
export function resolveChatTitle(
  workspace: Pick<WorkspaceProfile, "assistantName" | "displayName">
): string {
  const assistant = workspace.assistantName?.trim();
  return assistant || workspace.displayName;
}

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
      theme: DEFAULT_WIDGET_THEME,
      quickMenu: [
        {
          id: "gen-guide",
          label: "❓ Hướng dẫn sử dụng trợ lý AI",
          answer:
            "Dạ, anh/chị có thể nhắn mã đơn hàng/lịch hẹn kèm số điện thoại để em kiểm tra thông tin, hoặc bấm 'Gặp nhân viên' để gửi phiếu hỗ trợ cho CSKH ạ.",
        },
        {
          id: "gen-support",
          label: "🙋 Gặp nhân viên",
          action: "open_support_ticket",
        },
      ],
    }
  );
}
