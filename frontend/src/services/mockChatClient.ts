import { ChatRequestPayload, ChatResponsePayload } from "@/types";
import { CHAT_CONSTANTS, MOCK_REPLIES, MockReplyType } from "@/config/constants";
import { getWorkspaceProfile } from "@/config/workspaces";
import { createId } from "@/utils";

/**
 * Luật nhận diện rất đơn giản cho mock: tin nhắn chứa cụm từ nào thì trả câu mẫu tương ứng.
 * Xét từ trên xuống, luật nào khớp trước thì dùng. `ignore`: cụm từ bỏ đi trước khi so
 * (vd "tham gia" có chữ "gia" nhưng không phải hỏi giá).
 */
const INTENT_RULES: { type: MockReplyType; phrases: string[]; ignore?: string[] }[] = [
  {
    type: "HUMAN",
    phrases: ["gap nhan vien", "gap nguoi that", "noi chuyen voi nguoi", "nhan vien tu van", "tu van vien", "gap quan ly"],
  },
  { type: "BOOKING", phrases: ["lich hen", "dat lich", "doi lich", "huy lich", "lich tap", "booking"] },
  {
    type: "ORDER",
    phrases: ["don hang", "ma don", "tra don", "kiem tra don", "don cua", "giao hang", "van chuyen", "ship"],
  },
  { type: "HOURS", phrases: ["gio mo cua", "mo cua", "dong cua", "may gio", "gio lam viec", "gio hoat dong"] },
  {
    type: "PRICE",
    phrases: ["gia", "bang gia", "bao nhieu", "chi phi", "hoc phi", "phi"],
    ignore: ["tham gia", "gia dinh"],
  },
  { type: "THANKS", phrases: ["cam on", "thank", "thanks"] },
  { type: "GREETING", phrases: ["xin chao", "chao", "hello", "hi", "alo"] },
];

/** "Đơn hàng của TÔI?" → " don hang cua toi ": bỏ dấu, chữ thường, chỉ giữ chữ và số → khách gõ không dấu vẫn nhận */
function toPlainText(text: string): string {
  const plain = text
    .toLowerCase()
    .normalize("NFD")
    .replace(/[̀-ͯ]/g, "")
    .replace(/đ/g, "d")
    .replace(/[^a-z0-9]+/g, " ")
    .trim();
  return ` ${plain} `;
}

function detectReplyType(message: string): MockReplyType {
  const plain = toPlainText(message);
  for (const rule of INTENT_RULES) {
    const text = (rule.ignore ?? []).reduce((acc, phrase) => acc.split(` ${phrase} `).join(" "), plain);
    if (rule.phrases.some((phrase) => text.includes(` ${phrase} `))) {
      return rule.type;
    }
  }
  return "DEFAULT";
}

/**
 * Simulated Mock Client.
 * Giả lập backend: chờ 500–1000ms rồi trả câu mẫu tiếng Việt theo từ khoá của đúng workspace,
 * đúng hợp đồng { reply, timestamp, run_id }.
 */
export async function sendMockChatMessage(
  payload: ChatRequestPayload,
  signal?: AbortSignal
): Promise<ChatResponsePayload> {
  const { MIN_LATENCY_MS, MAX_LATENCY_MS } = CHAT_CONSTANTS;
  const latency = MIN_LATENCY_MS + Math.floor(Math.random() * (MAX_LATENCY_MS - MIN_LATENCY_MS + 1));
  await new Promise<void>((resolve, reject) => {
    if (signal?.aborted) {
      const err = new Error("Aborted");
      err.name = "AbortError";
      reject(err);
      return;
    }
    const timer = setTimeout(() => {
      signal?.removeEventListener("abort", onAbort);
      resolve();
    }, latency);
    const onAbort = () => {
      clearTimeout(timer);
      const err = new Error("Aborted");
      err.name = "AbortError";
      reject(err);
    };
    signal?.addEventListener("abort", onAbort, { once: true });
  });

  const workspace = getWorkspaceProfile(payload.workspace_id);
  return {
    reply: MOCK_REPLIES[detectReplyType(payload.message)](workspace),
    timestamp: new Date().toISOString(),
    run_id: `mock-run-${createId()}`,
  };
}
