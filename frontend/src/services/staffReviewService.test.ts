import { afterEach, describe, expect, it, vi } from "vitest";
import { staffReviewService } from "./staffReviewService";
import { StaffReview } from "@/types/staffReview";

const SAMPLE_REVIEW: StaffReview = {
  review_id: "rev-001",
  session_id: "sess-1",
  run_id: "run-1",
  customer_message: "Đơn hoa giao trễ",
  draft_reply: "Shop xin lỗi anh/chị ạ.",
  final_reply: "",
  staff_note: "",
  reason: "complaint",
  intent: "complaint",
  status: "pending",
  created_at: "2026-06-01T10:00:00Z",
  decided_at: "",
  delivered: false,
};

describe("staffReviewService", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("calls GET /api/v1/staff/reviews/count for count()", async () => {
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(JSON.stringify({ pending: 7, total: 12 }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      })
    );

    const res = await staffReviewService.count("ws-1");
    expect(res).toEqual({ pending: 7, total: 12 });
    expect(fetchSpy).toHaveBeenCalledWith(
      expect.stringContaining("/api/v1/staff/reviews/count"),
      expect.objectContaining({
        headers: expect.objectContaining({ "X-Workspace-ID": "ws-1" }),
      })
    );
  });

  it("sends limit, offset, and If-None-Match and returns ETag + pagination metadata", async () => {
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(
        JSON.stringify({ items: [SAMPLE_REVIEW], total: 25, pending_count: 15 }),
        {
          status: 200,
          headers: {
            "Content-Type": "application/json",
            ETag: 'W/"abc123"',
          },
        }
      )
    );

    const res = await staffReviewService.list("ws-1", "pending", {
      limit: 10,
      offset: 10,
      ifNoneMatch: 'W/"old"',
    });

    expect(res).toEqual({
      notModified: false,
      items: [SAMPLE_REVIEW],
      total: 25,
      pendingCount: 15,
      etag: 'W/"abc123"',
    });
    const [url, init] = fetchSpy.mock.calls[0];
    expect(String(url)).toContain("status=pending");
    expect(String(url)).toContain("limit=10");
    expect(String(url)).toContain("offset=10");
    expect((init?.headers as Record<string, string>)["If-None-Match"]).toBe('W/"old"');
  });

  it("returns notModified=true on HTTP 304 without throwing", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(null, {
        status: 304,
        headers: { ETag: 'W/"abc123"' },
      })
    );

    const res = await staffReviewService.list("ws-1", "pending", {
      limit: 10,
      offset: 0,
      ifNoneMatch: 'W/"abc123"',
    });

    expect(res).toEqual({
      notModified: true,
      items: [],
      total: 0,
      pendingCount: 0,
      etag: 'W/"abc123"',
    });
  });

  it("surfaces numeric HTTP status on failed SSE connection errors via onError", async () => {
    for (const status of [401, 403, 503]) {
      vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
        new Response(JSON.stringify({ detail: `Error ${status}` }), {
          status,
          headers: { "Content-Type": "application/json" },
        })
      );

      const onError = vi.fn();
      await staffReviewService.subscribeEvents("ws-1", vi.fn(), { onError });

      expect(onError).toHaveBeenCalledTimes(1);
      const err = onError.mock.calls[0][0] as { status?: number };
      expect(err).toBeInstanceOf(Error);
      expect(err.status).toBe(status);
    }
  });
});
