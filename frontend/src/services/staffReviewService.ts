/**
 * Gọi API hàng đợi duyệt của backend (agents/orchestrator, bước người duyệt).
 */

import { ENV } from "@/config/env";
import { buildAuthHeaders, parseApiError } from "./apiClient";
import { extractSseDataPayloads } from "./portalKbService";
import { SseHttpError } from "@/utils/managedSse";
import {
  ReviewCountResponse,
  ReviewDecision,
  ReviewListOptions,
  ReviewListResult,
  ReviewStatus,
  StaffReview,
  StaffReviewEvent,
  SubscribeStaffReviewEventsOptions,
} from "@/types/staffReview";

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
  count(workspaceId: string): Promise<ReviewCountResponse> {
    return request<ReviewCountResponse>(workspaceId, "/staff/reviews/count");
  },

  async list(
    workspaceId: string,
    status: ReviewStatus | "" = "pending",
    options: ReviewListOptions = {}
  ): Promise<ReviewListResult> {
    const query = new URLSearchParams({ status: status || "all" });
    if (options.limit !== undefined) {
      query.set("limit", String(options.limit));
    }
    if (options.offset !== undefined) {
      query.set("offset", String(options.offset));
    }
    const extraHeaders = options.ifNoneMatch
      ? { "If-None-Match": options.ifNoneMatch }
      : undefined;
    const res = await fetch(`${ENV.API_BASE_URL}/api/v1/staff/reviews?${query.toString()}`, {
      headers: buildAuthHeaders(workspaceId, { json: true, extraHeaders }),
    });
    if (res.status === 304) {
      return {
        notModified: true,
        items: [],
        total: 0,
        pendingCount: 0,
        etag: res.headers?.get("ETag") ?? options.ifNoneMatch ?? null,
      };
    }
    if (!res.ok) {
      throw new Error(await parseApiError(res, "Lỗi"));
    }
    const data = (await res.json()) as {
      items: StaffReview[];
      total?: number;
      pending_count?: number;
    };
    const items = data.items;
    const total = typeof data.total === "number" ? data.total : items.length;
    const pendingCount =
      typeof data.pending_count === "number"
        ? data.pending_count
        : status === "pending"
          ? items.length
          : items.filter((r) => r.status === "pending").length;
    return {
      notModified: false,
      items,
      total,
      pendingCount,
      etag: res.headers?.get("ETag") ?? null,
    };
  },

  decide(workspaceId: string, reviewId: string, decision: ReviewDecision, reply?: string, note?: string): Promise<StaffReview> {
    return request<StaffReview>(workspaceId, `/staff/reviews/${reviewId}/decision`, {
      method: "POST",
      body: JSON.stringify({ decision, reply: reply || null, note: note || "" }),
    });
  },

  async subscribeEvents(
    workspaceId: string,
    onEvent: (event: StaffReviewEvent) => void,
    options: SubscribeStaffReviewEventsOptions = {}
  ): Promise<void> {
    const { signal, onOpen, onError } = options;
    const url = `${ENV.API_BASE_URL}/api/v1/staff/reviews/events`;

    try {
      const response = await fetch(url, {
        method: "GET",
        headers: buildAuthHeaders(workspaceId, {
          extraHeaders: {
            Accept: "text/event-stream",
          },
        }),
        signal,
        cache: "no-store",
      });

      if (!response.ok) {
        throw new SseHttpError(
          await parseApiError(response, "Không thể kết nối luồng sự kiện duyệt phản hồi"),
          response.status
        );
      }

      if (!response.body) {
        return;
      }

      onOpen?.();

      const reader = response.body.getReader();
      const decoder = new TextDecoder("utf-8");
      let buffer = "";

      while (true) {
        const { done, value } = await reader.read();
        if (done) {
          break;
        }
        buffer += decoder.decode(value, { stream: true });
        const { payloads, remainder } = extractSseDataPayloads(buffer);
        buffer = remainder;

        for (const payload of payloads) {
          try {
            const parsed = JSON.parse(payload) as StaffReviewEvent;
            if (
              parsed &&
              typeof parsed.type === "string" &&
              typeof parsed.pending === "number"
            ) {
              onEvent(parsed);
            }
          } catch {
            // Skip malformed SSE payload chunk
          }
        }
      }
    } catch (err: unknown) {
      if (signal?.aborted) {
        return;
      }
      onError?.(err);
    }
  },
};
