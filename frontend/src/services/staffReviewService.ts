/**
 * Gọi API hàng đợi duyệt của backend (agents/orchestrator, bước người duyệt).
 */

import { ENV } from "@/config/env";
import { buildAuthHeaders, parseApiError } from "./apiClient";
import { ReviewDecision, ReviewStatus, StaffReview } from "@/types/staffReview";

async function request<T>(workspaceId: string, path: string, init: RequestInit = {}): Promise<T> {
  const res = await fetch(`${ENV.API_BASE_URL}/api/v1${path}`, {
    ...init,
    headers: buildAuthHeaders(workspaceId, { json: true }),
  });
  if (!res.ok) {
    throw new Error(await parseApiError(res, "Lỗi"));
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
