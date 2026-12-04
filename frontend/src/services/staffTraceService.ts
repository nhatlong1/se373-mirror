import { ENV } from "@/config/env";
import { TraceListResponse, TraceRunDetail } from "@/types/portalConfig";
import { authService } from "./authService";

const BASE = `${ENV.API_BASE_URL}/api/v1/staff`;

function headers(workspaceId: string): Record<string, string> {
  const result: Record<string, string> = { "X-Workspace-ID": workspaceId };
  const token = authService.getToken();
  if (token) result["Authorization"] = `Bearer ${token}`;
  return result;
}

async function errorMessage(response: Response, fallback: string): Promise<string> {
  try {
    const data = await response.json();
    const detail = data?.error?.detail ?? data?.detail;
    if (typeof detail === "string" && detail.trim()) return detail;
  } catch {
    // body not JSON
  }
  return `${fallback} (${response.status})`;
}

async function request<T>(workspaceId: string, path: string, fallback: string): Promise<T> {
  const response = await fetch(`${BASE}${path}`, {
    headers: headers(workspaceId),
    cache: "no-store",
  });
  if (!response.ok) throw new Error(await errorMessage(response, fallback));
  return (await response.json()) as T;
}

/** I5 trace explorer for staff: same records as Portal S11, guarded by require_staff. */
export const staffTraceService = {
  listTraces: (
    workspaceId: string,
    params: { conversationId?: string; useCase?: string; q?: string } = {}
  ) => {
    const query = new URLSearchParams();
    if (params.conversationId) query.set("conversation_id", params.conversationId);
    if (params.useCase) query.set("use_case", params.useCase);
    if (params.q) query.set("q", params.q);
    const suffix = query.toString() ? `?${query.toString()}` : "";
    return request<TraceListResponse>(workspaceId, `/traces${suffix}`, "Không tải được danh sách trace");
  },

  getTrace: (workspaceId: string, runId: string) =>
    request<TraceRunDetail>(
      workspaceId,
      `/traces/${encodeURIComponent(runId)}`,
      "Không tải được trace"
    ),
};
