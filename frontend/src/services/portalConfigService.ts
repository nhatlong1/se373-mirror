import { ENV } from "@/config/env";
import { buildAuthHeaders, parseApiError } from "./apiClient";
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
  FanpageCheckResult,
  FanpageUpdate,
  FanpageView,
  ReadinessResponse,
  StaffCreatePayload,
  StaffDeleteResponse,
  StaffListResponse,
  StaffMember,
  StaffUpdatePayload,
  TraceExportParams,
  TraceExportResult,
  TraceListResponse,
  TraceRunDetail,
  WidgetConfigView,
} from "@/types/portalConfig";

/**
 * Portal configuration & connection block (P3-T11). Every call sends the owner's Bearer token and the
 * X-Workspace-ID header; the backend refuses another workspace (403).
 */
const BASE = `${ENV.API_BASE_URL}/api/v1/portal`;

const PORTAL_ERROR_OPTIONS = {
  includeFieldName: true,
  separator: " · ",
} as const;

export class PortalApiError extends Error {
  readonly status: number;

  constructor(message: string, status: number) {
    super(message);
    this.name = "PortalApiError";
    this.status = status;
  }
}

function extractFilenameFromDisposition(disposition: string | null): string | null {
  if (!disposition) return null;

  const utf8Match = /filename\*\s*=\s*(?:UTF-8''|utf-8'')?([^;\r\n]+)/i.exec(disposition);
  if (utf8Match?.[1]) {
    const raw = utf8Match[1].trim().replace(/^["']|["']$/g, "");
    try {
      const decoded = decodeURIComponent(raw);
      const basename = decoded.split(/[\\/]/).pop()?.trim();
      if (basename) return basename;
    } catch {
      const basename = raw.split(/[\\/]/).pop()?.trim();
      if (basename) return basename;
    }
  }

  const quotedMatch = /filename\s*=\s*"([^"]+)"/i.exec(disposition);
  if (quotedMatch?.[1]) {
    const basename = quotedMatch[1].split(/[\\/]/).pop()?.trim();
    if (basename) return basename;
  }

  const plainMatch = /filename\s*=\s*([^;\r\n]+)/i.exec(disposition);
  if (plainMatch?.[1]) {
    const cleaned = plainMatch[1].trim().replace(/^["']|["']$/g, "");
    const basename = cleaned.split(/[\\/]/).pop()?.trim();
    if (basename) return basename;
  }

  return null;
}

const READINESS_STATUSES = new Set(["ok", "degraded", "unhealthy"]);

function isReadinessResponse(data: unknown): data is ReadinessResponse {
  if (!data || typeof data !== "object") return false;
  const candidate = data as Record<string, unknown>;
  if (typeof candidate.status !== "string" || !READINESS_STATUSES.has(candidate.status)) {
    return false;
  }
  if (typeof candidate.version !== "string" || typeof candidate.timestamp !== "string") {
    return false;
  }
  const telemetry = candidate.telemetry;
  if (!telemetry || typeof telemetry !== "object") return false;
  const t = telemetry as Record<string, unknown>;
  return (
    typeof t.enabled === "boolean" &&
    typeof t.error_count === "number" &&
    (t.auth_verified === null || typeof t.auth_verified === "boolean") &&
    (t.last_error === null || typeof t.last_error === "string")
  );
}

async function request<T>(
  workspaceId: string,
  path: string,
  fallback: string,
  init: { method?: string; body?: unknown } = {}
): Promise<T> {
  const response = await fetch(`${BASE}${path}`, {
    method: init.method ?? "GET",
    headers: buildAuthHeaders(workspaceId, { json: init.body !== undefined }),
    body: init.body !== undefined ? JSON.stringify(init.body) : undefined,
    cache: "no-store",
  });
  if (!response.ok) {
    throw new PortalApiError(
      await parseApiError(response, fallback, PORTAL_ERROR_OPTIONS),
      response.status
    );
  }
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
    return {
      allowed: false,
      detail: await parseApiError(response, "Bị từ chối", PORTAL_ERROR_OPTIONS),
    };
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

  // Readiness probe (root-mounted GET /health/ready)
  async getReadiness(): Promise<ReadinessResponse> {
    const response = await fetch(`${ENV.API_BASE_URL}/health/ready`, {
      cache: "no-store",
    });
    if (response.status === 503) {
      try {
        const body: unknown = await response.clone().json();
        if (isReadinessResponse(body)) {
          return body;
        }
      } catch {
        // Non-JSON 503 (e.g., upstream proxy/gateway HTML) — fall through to parseApiError.
      }
    }
    if (!response.ok) {
      throw new PortalApiError(
        await parseApiError(response, "Không tải được trạng thái hệ thống", PORTAL_ERROR_OPTIONS),
        response.status
      );
    }
    return (await response.json()) as ReadinessResponse;
  },

  // S10
  getDashboard: (ws: string, days: number) =>
    request<DashboardData>(ws, `/dashboard?days=${days}`, "Không tải được thống kê"),

  // S11
  listTraces: (
    ws: string,
    params: { conversationId?: string; useCase?: string; q?: string; limit?: number } = {}
  ) => {
    const query = new URLSearchParams();
    if (params.conversationId) query.set("conversation_id", params.conversationId);
    if (params.useCase) query.set("use_case", params.useCase);
    if (params.q) query.set("q", params.q);
    if (params.limit !== undefined) query.set("limit", String(params.limit));
    const suffix = query.toString() ? `?${query.toString()}` : "";
    return request<TraceListResponse>(ws, `/traces${suffix}`, "Không tải được danh sách trace");
  },
  getTrace: (ws: string, runId: string) =>
    request<TraceRunDetail>(ws, `/traces/${encodeURIComponent(runId)}`, "Không tải được trace"),
  async exportTraces(ws: string, params: TraceExportParams = {}): Promise<TraceExportResult> {
    const query = new URLSearchParams();
    if (params.since) query.set("since", params.since);
    if (params.until) query.set("until", params.until);
    if (params.limit !== undefined) query.set("limit", String(params.limit));
    const suffix = query.toString() ? `?${query.toString()}` : "";

    const response = await fetch(`${BASE}/traces/export${suffix}`, {
      method: "GET",
      headers: buildAuthHeaders(ws),
      cache: "no-store",
    });
    if (!response.ok) {
      throw new PortalApiError(
        await parseApiError(response, "Xuất file trace thất bại", PORTAL_ERROR_OPTIONS),
        response.status
      );
    }

    const rawBlob = await response.blob();
    const blob =
      rawBlob.type || rawBlob.size === 0
        ? rawBlob
        : new Blob([rawBlob], { type: "application/x-ndjson" });
    const filename =
      extractFilenameFromDisposition(response.headers.get("Content-Disposition")) ??
      `${ws}-traces.jsonl`;

    return { blob, filename };
  },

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
