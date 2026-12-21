/**
 * Gọi API hàng đợi duyệt của backend (agents/orchestrator, bước người duyệt).
 */

import { ENV } from "@/config/env";
import { authService } from "./authService";
import { ReviewDecision, ReviewStatus, StaffReview } from "@/types/staffReview";

function headers(workspaceId: string): Record<string, string> {
  const result: Record<string, string> = {
    "Content-Type": "application/json",
    "X-Workspace-ID": workspaceId,
  };
  const token = authService.getToken();
  if (token) result["Authorization"] = `Bearer ${token}`;
  return result;
}

async function request<T>(workspaceId: string, path: string, init: RequestInit = {}): Promise<T> {
  const res = await fetch(`${ENV.API_BASE_URL}/api/v1${path}`, {
    ...init,
    headers: headers(workspaceId),
  });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    const detail = body?.error?.detail || body?.detail || `Lỗi ${res.status}`;
    throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
  }
  return (await res.json()) as T;
}

export const staffReviewService = {
  async list(workspaceId: string, status: ReviewStatus | "" = "pending"): Promise<StaffReview[]> {
    const query = new URLSearchParams({ status: status || "all" });
    const data = await request<{ items: StaffReview[] }>(workspaceId, `/staff/reviews?${query.toString()}`);
    return data.items;
  },

  decide(workspaceId: string, reviewId: string, decision: ReviewDecision, reply?: string, note?: string): Promise<StaffReview> {
    return request<StaffReview>(workspaceId, `/staff/reviews/${reviewId}/decision`, {
      method: "POST",
      body: JSON.stringify({ decision, reply: reply || null, note: note || "" }),
    });
  },
};
