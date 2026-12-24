import React from "react";
import { render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { staffReviewService } from "@/services/staffReviewService";
import { StaffReviewsPanel } from "./StaffReviewsPanel";

describe("StaffReviewsPanel accessibility", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("associates the pending review draft textarea with its label and edit hint", async () => {
    vi.spyOn(staffReviewService, "list").mockResolvedValue([
      {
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
        created_at: "2026-01-01T08:00:00Z",
        decided_at: "",
        delivered: false,
      },
    ]);

    render(<StaffReviewsPanel workspaceId="ws-1" />);

    const textarea = await screen.findByLabelText("Bản nháp của agent");
    expect(textarea.tagName).toBe("TEXTAREA");
    expect(textarea).toHaveValue("Dạ shop xin lỗi anh/chị ạ.");

    const hint = screen.getByText("Sửa trực tiếp nếu cần");
    expect(hint.id).toBeTruthy();
    expect(textarea).toHaveAttribute("aria-describedby", hint.id);
  });
});
