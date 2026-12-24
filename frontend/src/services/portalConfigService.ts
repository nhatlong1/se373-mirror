import { ENV } from "@/config/env";
import { authService } from "./authService";
import {
  AssistantConfig,
  AssistantConfigView,
  BusinessApiCheckResult,
  BusinessApiUpdate,
  BusinessApiView,
  BusinessConfig,
  BusinessConfigView,
  ConnectionCheck,
  DashboardData,
  EvalRunDetail,
  EvalRunSummary,
  FanpageCheckResult,
  FanpageUpdate,
  FanpageView,
  StaffCreatePayload,
  StaffDeleteResponse,
  StaffListResponse,
  StaffMember,
  StaffUpdatePayload,
  TraceListResponse,
  TraceRunDetail,
  WidgetConfigView,
} from "@/types/portalConfig";

/**
 * Portal configuration & connection block (P3-T11). Every call sends the owner's Bearer token and the
 * X-Workspace-ID header; the backend refuses another workspace (403).
 */
const BASE = `${ENV.API_BASE_URL}/api/v1/portal`;

function headers(workspaceId: string, json = false): Record<string, string> {
  const h: Record<string, string> = { "X-Workspace-ID": workspaceId };
  if (json) h["Content-Type"] = "application/json";
  const token = authService.getToken();
  if (token) h["Authorization"] = `Bearer ${token}`;
  return h;
}

/** Error envelope RFC 9457: { error: { detail, invalid_params: [{ name, reason }] } } */
async function errorMessage(response: Response, fallback: string): Promise<string> {
  try {
    const data = await response.json();
    const err = data?.error ?? data;
    const params = Array.isArray(err?.invalid_params) ? err.invalid_params : [];
    if (params.length > 0) {
      return params
        .map((p: { name?: string; reason?: string }) => {
          const field = String(p.name ?? "").split(".").pop();
          const reason = String(p.reason ?? "").replace("Value error, ", "");
          return field && field !== "body" ? `${field}: ${reason}` : reason;
        })
        .join(" · ");
    }
    if (typeof err?.detail === "string" && err.detail.trim()) return err.detail;
  } catch {
    // body không phải JSON
  }
  return `${fallback} (${response.status})`;
}

export class PortalApiError extends Error {
  readonly status: number;

  constructor(message: string, status: number) {
    super(message);
    this.name = "PortalApiError";
    this.status = status;
  }
}

async function request<T>(
  workspaceId: string,
  path: string,
  fallback: string,
  init: { method?: string; body?: unknown } = {}
): Promise<T> {
  const response = await fetch(`${BASE}${path}`, {
    method: init.method ?? "GET",
    headers: headers(workspaceId, init.body !== undefined),
    body: init.body !== undefined ? JSON.stringify(init.body) : undefined,
    cache: "no-store",
  });
  if (!response.ok) throw new PortalApiError(await errorMessage(response, fallback), response.status);
  return (await response.json()) as T;
}

export const portalConfigService = {
  // S6
  getAssistant: (ws: string) => request<AssistantConfigView>(ws, "/assistant", "Không tải được cấu hình trợ lý"),
  saveAssistant: (ws: string, body: AssistantConfig) =>
    request<AssistantConfigView>(ws, "/assistant", "Lưu cấu hình trợ lý thất bại", {
      method: "PUT",
      body: {
        assistant_name: body.assistant_name,
        greeting: body.greeting,
        brand_voice: body.brand_voice,
        staff_hours: body.staff_hours,
        widget_theme: body.widget_theme ?? "light",
      },
    }),

  // S7
  getBusiness: (ws: string) => request<BusinessConfigView>(ws, "/business", "Không tải được cấu hình doanh nghiệp"),
  saveBusiness: (ws: string, body: BusinessConfig) =>
    request<BusinessConfigView>(ws, "/business", "Lưu cấu hình doanh nghiệp thất bại", { method: "PUT", body }),
  getBusinessApi: (ws: string) => request<BusinessApiView>(ws, "/business-api", "Không tải được cấu hình Business API"),
  saveBusinessApi: (ws: string, body: BusinessApiUpdate) =>
    request<BusinessApiView>(ws, "/business-api", "Lưu cấu hình Business API thất bại", { method: "PUT", body }),
  checkBusinessApi: (ws: string) =>
    request<BusinessApiCheckResult>(ws, "/business-api/check", "Kiểm tra & đồng bộ /meta thất bại", { method: "POST" }),

  // S8
  getWidget: (ws: string) => request<WidgetConfigView>(ws, "/widget", "Không tải được cấu hình widget"),
  saveWidget: (ws: string, allowedDomains: string[]) =>
    request<WidgetConfigView>(ws, "/widget", "Lưu danh sách domain thất bại", {
      method: "PUT",
      body: { allowed_domains: allowedDomains },
    }),
  rotateKey: (ws: string) =>
    request<WidgetConfigView>(ws, "/widget/rotate-key", "Đổi public key thất bại", { method: "POST" }),
  /** Same public check the widget runs when a site loads it (/chat/widget-config): key + domain allowlist. */
  async checkWidgetDomain(ws: string, publicKey: string, domain: string): Promise<{ allowed: boolean; detail: string }> {
    const query = new URLSearchParams({ workspace_id: ws, public_key: publicKey, domain });
    const response = await fetch(`${ENV.API_BASE_URL}/api/chat/widget-config?${query.toString()}`, { cache: "no-store" });
    if (response.ok) return { allowed: true, detail: "Widget được phép hiển thị trên tên miền này." };
    return { allowed: false, detail: await errorMessage(response, "Bị từ chối") };
  },

  // S9
  getFanpage: (ws: string) => request<FanpageView>(ws, "/fanpage", "Không tải được trạng thái fanpage"),
  saveFanpage: (ws: string, body: FanpageUpdate) =>
    request<FanpageView>(ws, "/fanpage", "Lưu fanpage thất bại", { method: "PUT", body }),
  disconnectFanpage: (ws: string) =>
    request<FanpageView>(ws, "/fanpage", "Gỡ kết nối thất bại", { method: "DELETE" }),
  checkFanpage: (ws: string) =>
    request<FanpageCheckResult>(ws, "/fanpage/check", "Kiểm tra kết nối thất bại", { method: "POST" }),
  subscribeFanpage: (ws: string) =>
    request<FanpageCheckResult>(ws, "/fanpage/subscribe", "Đăng ký nhận tin nhắn thất bại", { method: "POST" }),
  selfTestWebhook: (ws: string) =>
    request<ConnectionCheck>(ws, "/fanpage/webhook-self-test", "Thử webhook thất bại", { method: "POST" }),

  // S10
  getDashboard: (ws: string, days: number) =>
    request<DashboardData>(ws, `/dashboard?days=${days}`, "Không tải được thống kê"),
  listEvalRuns: (ws: string) =>
    request<{ runs: EvalRunSummary[] }>(ws, "/evals", "Không tải được kết quả eval").then((r) => r.runs),
  getEvalRun: (ws: string, tag: string, stamp: string) =>
    request<EvalRunDetail>(
      ws,
      `/evals/${encodeURIComponent(tag)}/${encodeURIComponent(stamp)}`,
      "Không tải được chi tiết eval"
    ),

  // S11
  listTraces: (ws: string, params: { conversationId?: string; useCase?: string; q?: string } = {}) => {
    const query = new URLSearchParams();
    if (params.conversationId) query.set("conversation_id", params.conversationId);
    if (params.useCase) query.set("use_case", params.useCase);
    if (params.q) query.set("q", params.q);
    const suffix = query.toString() ? `?${query.toString()}` : "";
    return request<TraceListResponse>(ws, `/traces${suffix}`, "Không tải được danh sách trace");
  },
  getTrace: (ws: string, runId: string) =>
    request<TraceRunDetail>(ws, `/traces/${encodeURIComponent(runId)}`, "Không tải được trace"),

  // Staff Management (Issue #92)
  listStaff: (ws: string) =>
    request<StaffListResponse>(ws, "/staff", "Không tải được danh sách nhân viên"),
  createStaff: (ws: string, body: StaffCreatePayload) =>
    request<StaffMember>(ws, "/staff", "Tạo tài khoản nhân viên thất bại", {
      method: "POST",
      body,
    }),
  updateStaff: (ws: string, userId: string, body: StaffUpdatePayload) =>
    request<StaffMember>(ws, `/staff/${encodeURIComponent(userId)}`, "Cập nhật nhân viên thất bại", {
      method: "PATCH",
      body,
    }),
  removeStaff: (ws: string, userId: string) =>
    request<StaffDeleteResponse>(ws, `/staff/${encodeURIComponent(userId)}`, "Gỡ nhân viên thất bại", {
      method: "DELETE",
    }),
};
