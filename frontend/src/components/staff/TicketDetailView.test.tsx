import React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { staffConversationService } from "@/services/staffConversationService";
import { customerProfileService } from "@/services/customerProfileService";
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
  afterEach(() => {
    vi.restoreAllMocks();
  });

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

  it("lazy-loads conversation turns when Ngữ cảnh hội thoại is expanded", async () => {
    const ctxSpy = vi.spyOn(staffConversationService, "getContext").mockResolvedValue({
      session_id: "conv-1",
      workspace_id: "moc-mien-florist",
      turns: [
        { role: "customer", content: "Hoa giao bị dập nhiều quá shop ơi" },
        { role: "assistant", content: "Dạ shop đã tạo ticket hỗ trợ gấp cho mình ạ." },
      ],
      total_turns: 2,
      has_more: false,
    });

    render(
      <TicketDetailView
        detailResponse={detailResponse}
        isLoading={false}
        isSubmitting={false}
        onTransition={vi.fn()}
        onReply={vi.fn()}
      />
    );

    const toggle = screen.getByRole("button", { name: /Ngữ cảnh hội thoại/ });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    expect(ctxSpy).not.toHaveBeenCalled();

    fireEvent.click(toggle);

    await waitFor(() => {
      expect(ctxSpy).toHaveBeenCalledWith("moc-mien-florist", "conv-1", 20);
    });
    expect(await screen.findByText("Hoa giao bị dập nhiều quá shop ơi")).toBeInTheDocument();
    expect(screen.getByText("Dạ shop đã tạo ticket hỗ trợ gấp cho mình ạ.")).toBeInTheDocument();
  });

  it("renders a clear empty state when a ticket has no conversation turns", async () => {
    vi.spyOn(staffConversationService, "getContext").mockResolvedValue({
      session_id: "conv-1",
      workspace_id: "moc-mien-florist",
      turns: [],
      total_turns: 0,
      has_more: false,
    });

    render(
      <TicketDetailView
        detailResponse={detailResponse}
        isLoading={false}
        isSubmitting={false}
        onTransition={vi.fn()}
        onReply={vi.fn()}
      />
    );

    fireEvent.click(screen.getByRole("button", { name: /Ngữ cảnh hội thoại/ }));
    expect(await screen.findByText("Chưa có lịch sử hội thoại cho phiên này.")).toBeInTheDocument();
  });

  it("opens CustomerProfileDrawer with unmasked customer_phone when clicking Xem hồ sơ khách hàng", async () => {
    const profileSpy = vi.spyOn(customerProfileService, "getProfile").mockResolvedValue({
      workspace_id: "moc-mien-florist",
      customer_id: "0901234567",
      full_name: "Trần Thị Bình",
      salutation: "chị",
      preferred_services: ["Hoa sinh nhật"],
      ticket_history: ["TK-101"],
      attributes: { preferred_branch: "Quận 3" },
      created_at: "2026-01-01T08:00:00Z",
      updated_at: "2026-01-01T08:15:00Z",
      last_interaction_at: "2026-01-01T08:15:00Z",
      retention_days: 30,
    });

    render(
      <TicketDetailView
        detailResponse={detailResponse}
        isLoading={false}
        isSubmitting={false}
        onTransition={vi.fn()}
        onReply={vi.fn()}
      />
    );

    const profileBtn = screen.getByRole("button", { name: /Xem hồ sơ khách hàng/ });
    expect(profileBtn).toBeEnabled();
    fireEvent.click(profileBtn);

    await waitFor(() => {
      expect(profileSpy).toHaveBeenCalledWith("moc-mien-florist", "0901234567");
    });
    expect(await screen.findByText("Trần Thị Bình")).toBeInTheDocument();
  });

  it("ignores masked phone containing x and falls back to customer_ref", async () => {
    const profileSpy = vi.spyOn(customerProfileService, "getProfile").mockResolvedValue({
      workspace_id: "moc-mien-florist",
      customer_id: "cust-1",
      full_name: "Khách quay lại",
      salutation: null,
      preferred_services: [],
      ticket_history: [],
      attributes: {},
      created_at: "2026-01-01T08:00:00Z",
      updated_at: "2026-01-01T08:15:00Z",
      last_interaction_at: "2026-01-01T08:15:00Z",
      retention_days: 30,
    });

    const maskedTicket: StaffTicketDetailResponse = {
      ticket: {
        ...detailResponse.ticket,
        customer_phone: "0912 xxx 678",
        verified_customer_info: { customer_phone: "0912 xxx 678" },
        customer_ref: "cust-1",
      },
    };

    render(
      <TicketDetailView
        detailResponse={maskedTicket}
        isLoading={false}
        isSubmitting={false}
        onTransition={vi.fn()}
        onReply={vi.fn()}
      />
    );

    fireEvent.click(screen.getByRole("button", { name: /Xem hồ sơ khách hàng/ }));

    await waitFor(() => {
      expect(profileSpy).toHaveBeenCalledWith("moc-mien-florist", "cust-1");
    });
  });

  it("disables Xem hồ sơ khách hàng when phone is masked and no valid customer_ref exists", () => {
    const noIdTicket: StaffTicketDetailResponse = {
      ticket: {
        ...detailResponse.ticket,
        customer_phone: "0912 xxx 678",
        verified_customer_info: { customer_phone: "0912 xxx 678" },
        customer_ref: "",
      },
    };

    render(
      <TicketDetailView
        detailResponse={noIdTicket}
        isLoading={false}
        isSubmitting={false}
        onTransition={vi.fn()}
        onReply={vi.fn()}
      />
    );

    expect(screen.getByRole("button", { name: /Xem hồ sơ khách hàng/ })).toBeDisabled();
  });
});
