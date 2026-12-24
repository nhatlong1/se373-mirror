import React from "react";
import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { TicketDetailView } from "./TicketDetailView";
import type { StaffTicketDetailResponse } from "@/types/staffTicket";

const detailResponse: StaffTicketDetailResponse = {
  ticket: {
    ticket_id: "TK-101",
    workspace_id: "moc-mien-florist",
    conversation_id: "conv-1",
    category: "complaint",
    priority: "urgent",
    priority_reason: "Khách yêu cầu hoàn tiền gấp cho đơn hoa bị dập.",
    status: "open",
    status_label: "Mới tiếp nhận",
    summary: "Hoa giao bị dập cánh",
    details: "Khách nhận bó hoa lúc 14h nhưng nhiều bông bị dập.",
    customer_ref: "cust-1",
    customer_phone: "0901234567",
    related_order_or_booking: "DH-998",
    channel: "widget",
    created_at: "2026-01-01T08:00:00Z",
    updated_at: "2026-01-01T08:15:00Z",
    verified_customer_info: {
      customer_phone: "0901234567",
      order_or_booking: "DH-998",
    },
    history: [],
  },
};

describe("TicketDetailView semantics", () => {
  it("renders h1 for ticket summary and keeps only valid children inside dl elements", () => {
    const { container } = render(
      <TicketDetailView
        detailResponse={detailResponse}
        isLoading={false}
        isSubmitting={false}
        onTransition={vi.fn()}
        onReply={vi.fn()}
      />
    );

    expect(screen.getByRole("heading", { level: 1, name: "Hoa giao bị dập cánh" })).toBeInTheDocument();
    expect(screen.getByText("Khách yêu cầu hoàn tiền gấp cho đơn hoa bị dập.")).toBeInTheDocument();

    const dls = container.querySelectorAll("dl");
    expect(dls.length).toBeGreaterThan(0);
    dls.forEach((dl) => {
      Array.from(dl.children).forEach((child) => {
        expect(["DIV", "DT", "DD"]).toContain(child.tagName);
      });
    });
  });
});
