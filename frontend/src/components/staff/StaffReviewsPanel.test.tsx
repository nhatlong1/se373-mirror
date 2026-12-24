import React, { Profiler } from "react";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { staffConversationService } from "@/services/staffConversationService";
import { staffReviewService } from "@/services/staffReviewService";
import { ReviewListResult, StaffReview } from "@/types/staffReview";
import { StaffReviewsPanel } from "./StaffReviewsPanel";

function listResult(
  items: StaffReview[],
  options: { total?: number; pendingCount?: number; etag?: string | null } = {}
): ReviewListResult {
  return {
    notModified: false,
    items,
    total: options.total ?? items.length,
    pendingCount:
      options.pendingCount ?? items.filter((r) => r.status === "pending").length,
    etag: options.etag ?? 'W/"initial"',
  };
}

function makeReview(index: number, status: StaffReview["status"] = "pending"): StaffReview {
  return {
    review_id: `rev-${String(index).padStart(3, "0")}`,
    session_id: `sess-${index}`,
    run_id: `run-${index}`,
    customer_message: `Tin nhắn khách #${index}`,
    draft_reply: `Bản nháp #${index}`,
    final_reply: status === "pending" ? "" : `Phản hồi #${index}`,
    staff_note: "",
    reason: "complaint",
    intent: "complaint",
    status,
    created_at: new Date(Date.now() - index * 60_000).toISOString(),
    decided_at: status === "pending" ? "" : "2026-01-01T08:10:00Z",
    delivered: status !== "pending",
  };
}

const PENDING_REVIEW: StaffReview = {
  review_id: "rev-001",
  session_id: "sess-1",
  run_id: "run-1",
  customer_message: "Đơn hoa giao trễ quá",
  draft_reply: "Dạ shop xin lỗi anh/chị ạ.",
  final_reply: "",
  staff_note: "",
  reason: "complaint",
  intent: "complaint",
  status: "pending",
  created_at: new Date(Date.now() - 12 * 60_000).toISOString(),
  decided_at: "",
  delivered: false,
};

const DECIDED_REVIEW: StaffReview = {
  review_id: "rev-002",
  session_id: "sess-2",
  run_id: "run-2",
  customer_message: "Cho mình hỏi giờ mở cửa",
  draft_reply: "Shop mở cửa từ 8h đến 21h ạ.",
  final_reply: "Shop mở cửa từ 8h đến 21h mỗi ngày ạ.",
  staff_note: "Đã xác nhận lại giờ mở cửa cuối tuần",
  reason: "policy",
  intent: "general_inquiry",
  status: "approved",
  created_at: "2026-01-01T08:00:00Z",
  decided_at: "2026-01-01T08:10:00Z",
  delivered: true,
};

describe("StaffReviewsPanel accessibility", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("associates the pending review draft textarea with its label and edit hint, and folds raw IDs", async () => {
    vi.spyOn(staffReviewService, "list").mockResolvedValue(listResult([PENDING_REVIEW]));

    render(<StaffReviewsPanel workspaceId="ws-1" />);

    const textarea = await screen.findByLabelText("Bản nháp của agent");
    expect(textarea.tagName).toBe("TEXTAREA");
    expect(textarea).toHaveValue("Dạ shop xin lỗi anh/chị ạ.");

    const hint = screen.getByText("Sửa trực tiếp nếu cần");
    expect(hint.id).toBeTruthy();
    expect(textarea).toHaveAttribute("aria-describedby", hint.id);

    // Readable Vietnamese title and intent/reason; raw IDs hidden by default
    expect(screen.getByText("Yêu cầu duyệt #1")).toBeInTheDocument();
    expect(screen.getAllByText("Khiếu nại").length).toBeGreaterThanOrEqual(1);
    expect(screen.queryByText("rev-001")).not.toBeInTheDocument();
    expect(screen.queryByText("sess-1")).not.toBeInTheDocument();

    // Expand Chi tiết kỹ thuật to see raw IDs
    fireEvent.click(screen.getByRole("button", { name: /Chi tiết kỹ thuật/i }));
    expect(screen.getByText("rev-001")).toBeInTheDocument();
    expect(screen.getByText("sess-1")).toBeInTheDocument();
    expect(screen.getByText("run-1")).toBeInTheDocument();
  });

  it("decouples Reject from edited draft text and passes internal note to decide", async () => {
    vi.spyOn(staffReviewService, "list").mockResolvedValue(listResult([PENDING_REVIEW]));
    const decideSpy = vi.spyOn(staffReviewService, "decide").mockResolvedValue({
      ...PENDING_REVIEW,
      status: "rejected",
    });

    render(<StaffReviewsPanel workspaceId="ws-1" />);

    const textarea = await screen.findByLabelText("Bản nháp của agent");
    // Initially shows Duyệt & gửi
    expect(screen.getByRole("button", { name: "Duyệt & gửi" })).toBeInTheDocument();

    // Edit draft -> dirty badge appears and primary button changes to Gửi bản đã sửa
    fireEvent.change(textarea, { target: { value: "Bản nháp đã sửa nhưng không muốn gửi" } });
    expect(screen.getByText("Đã chỉnh sửa")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Gửi bản đã sửa" })).toBeInTheDocument();

    // Enter internal note
    const noteInput = screen.getByLabelText("Ghi chú nội bộ (tuỳ chọn)");
    fireEvent.change(noteInput, { target: { value: "Cần gọi trực tiếp khách" } });

    // Click Từ chối -> reply MUST be undefined (serialized as null), note MUST be forwarded
    fireEvent.click(screen.getByRole("button", { name: "Từ chối" }));

    await waitFor(() => {
      expect(decideSpy).toHaveBeenCalledWith(
        "ws-1",
        "rev-001",
        "reject",
        undefined,
        "Cần gọi trực tiếp khách"
      );
    });
  });

  it("renders review metadata including wait time, delivery status, decided_at, and staff_note", async () => {
    vi.spyOn(staffReviewService, "list").mockResolvedValue(
      listResult([PENDING_REVIEW, DECIDED_REVIEW])
    );

    render(<StaffReviewsPanel workspaceId="ws-1" />);

    // Inspect both pending and decided cards
    await screen.findByText("Yêu cầu duyệt #1");
    expect(screen.getByText(/Chờ 12 phút/)).toBeInTheDocument();
    expect(screen.getByText("Chưa gửi khách")).toBeInTheDocument();

    expect(screen.getByText("Yêu cầu duyệt #2")).toBeInTheDocument();
    expect(screen.getByText("Đã gửi khách")).toBeInTheDocument();
    expect(screen.getByText(/Duyệt lúc/)).toBeInTheDocument();
    expect(screen.getByText("Đã xác nhận lại giờ mở cửa cuối tuần")).toBeInTheDocument();
  });

  it("lazy-loads conversation context only when Ngữ cảnh hội thoại is expanded", async () => {
    vi.spyOn(staffReviewService, "list").mockResolvedValue(listResult([PENDING_REVIEW]));
    const ctxSpy = vi.spyOn(staffConversationService, "getContext").mockResolvedValue({
      session_id: "sess-1",
      workspace_id: "ws-1",
      turns: [
        { role: "customer", content: "Chào shop, đơn mình chưa tới" },
        { role: "assistant", content: "Bạn cho shop xin mã đơn nhé" },
      ],
      total_turns: 2,
      has_more: false,
    });

    render(<StaffReviewsPanel workspaceId="ws-1" />);

    const toggle = await screen.findByRole("button", { name: /Ngữ cảnh hội thoại/ });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    expect(ctxSpy).not.toHaveBeenCalled();

    fireEvent.click(toggle);

    await waitFor(() => {
      expect(ctxSpy).toHaveBeenCalledWith("ws-1", "sess-1", 20);
    });
    expect(await screen.findByText("Chào shop, đơn mình chưa tới")).toBeInTheDocument();
    expect(screen.getByText("Bạn cho shop xin mã đơn nhé")).toBeInTheDocument();
  });

  it("filters reviews via the search input", async () => {
    vi.spyOn(staffReviewService, "list").mockResolvedValue(
      listResult([PENDING_REVIEW, DECIDED_REVIEW])
    );

    render(<StaffReviewsPanel workspaceId="ws-1" />);
    await screen.findByText("Đơn hoa giao trễ quá");

    const searchInput = screen.getByLabelText("Tìm kiếm phản hồi chờ duyệt");
    fireEvent.change(searchInput, { target: { value: "sess-2" } });

    expect(screen.queryByText("Đơn hoa giao trễ quá")).not.toBeInTheDocument();
    expect(screen.getByText("Cho mình hỏi giờ mở cửa")).toBeInTheDocument();
  });

  it("requests 10 items per page with server offset pagination and preserves total/pending badge", async () => {
    const page1Items = Array.from({ length: 10 }, (_, idx) => makeReview(idx + 1));
    const page2Items = Array.from({ length: 5 }, (_, idx) => makeReview(idx + 11));
    const onPendingCountChange = vi.fn();

    const listSpy = vi
      .spyOn(staffReviewService, "list")
      .mockImplementation(async (_ws, _status, options) => {
        if (options?.offset === 10) {
          return listResult(page2Items, { total: 15, pendingCount: 15, etag: 'W/"p2"' });
        }
        return listResult(page1Items, { total: 15, pendingCount: 15, etag: 'W/"p1"' });
      });

    render(
      <StaffReviewsPanel workspaceId="ws-1" onPendingCountChange={onPendingCountChange} />
    );

    await screen.findByText("Tin nhắn khách #1");
    expect(listSpy).toHaveBeenCalledWith("ws-1", "pending", {
      limit: 10,
      offset: 0,
      ifNoneMatch: null,
    });
    expect(onPendingCountChange).toHaveBeenCalledWith(15);
    expect(screen.getByText("Trang 1 / 2")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Sau/ }));

    await screen.findByText("Tin nhắn khách #11");
    expect(listSpy).toHaveBeenCalledWith("ws-1", "pending", {
      limit: 10,
      offset: 10,
      ifNoneMatch: null,
    });
    expect(screen.getByText("Trang 2 / 2")).toBeInTheDocument();
    expect(screen.getByText("Yêu cầu duyệt #11")).toBeInTheDocument();
  });

  it("sends If-None-Match on polls and skips state updates and re-renders on 304 Not Modified", async () => {
    vi.useFakeTimers({ toFake: ["setInterval", "clearInterval"] });
    let renderCount = 0;

    const listSpy = vi
      .spyOn(staffReviewService, "list")
      .mockResolvedValueOnce(listResult([PENDING_REVIEW], { etag: 'W/"etag-v1"' }))
      .mockResolvedValue({
        notModified: true,
        items: [],
        total: 0,
        pendingCount: 0,
        etag: 'W/"etag-v1"',
      });

    try {
      render(
        <Profiler
          id="StaffReviewsPanel"
          onRender={() => {
            renderCount += 1;
          }}
        >
          <StaffReviewsPanel workspaceId="ws-1" />
        </Profiler>
      );

      const textarea = await screen.findByLabelText("Bản nháp của agent");
      fireEvent.change(textarea, { target: { value: "Đang chỉnh sửa nháp..." } });
      const rendersAfterEdit = renderCount;

      // Run 5 unchanged 5-second poll cycles returning 304
      for (let i = 0; i < 5; i += 1) {
        await act(async () => {
          await vi.advanceTimersByTimeAsync(5000);
        });
      }

      expect(listSpy).toHaveBeenCalledTimes(6);
      expect(listSpy).toHaveBeenLastCalledWith("ws-1", "pending", {
        limit: 10,
        offset: 0,
        ifNoneMatch: 'W/"etag-v1"',
      });
      // Zero extra React renders on 304 responses
      expect(renderCount).toBe(rendersAfterEdit);
      // Draft edit is preserved
      expect(textarea).toHaveValue("Đang chỉnh sửa nháp...");
    } finally {
      vi.useRealTimers();
    }
  });

  it("clamps page back to server totalPages when deciding the last item on page 2", async () => {
    const page1Items = Array.from({ length: 10 }, (_, idx) => makeReview(idx + 1));
    const page2LastItem = makeReview(11);
    let decided = false;

    vi.spyOn(staffReviewService, "list").mockImplementation(async (_ws, _status, options) => {
      if (options?.offset === 10) {
        if (!decided) {
          return listResult([page2LastItem], { total: 11, pendingCount: 11, etag: 'W/"p2"' });
        }
        return listResult([], { total: 10, pendingCount: 10, etag: 'W/"p2-empty"' });
      }
      return listResult(page1Items, {
        total: decided ? 10 : 11,
        pendingCount: decided ? 10 : 11,
        etag: decided ? 'W/"p1-after"' : 'W/"p1-before"',
      });
    });

    vi.spyOn(staffReviewService, "decide").mockImplementation(async () => {
      decided = true;
      return { ...page2LastItem, status: "approved" };
    });

    render(<StaffReviewsPanel workspaceId="ws-1" />);
    await screen.findByText("Tin nhắn khách #1");

    fireEvent.click(screen.getByRole("button", { name: /Sau/ }));
    await screen.findByText("Tin nhắn khách #11");
    expect(screen.getByText("Trang 2 / 2")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Duyệt & gửi" }));

    // Page clamps back to page 1 and displays page 1 items instead of an empty stale page
    await screen.findByText("Tin nhắn khách #1");
    expect(screen.queryByText("Không có câu trả lời nào đang chờ duyệt.")).not.toBeInTheDocument();
  });
});
