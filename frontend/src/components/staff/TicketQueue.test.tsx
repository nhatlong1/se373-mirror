import React from "react";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { StaffTicketSummary } from "@/types/staffTicket";
import { TicketQueue } from "./TicketQueue";

const tickets: StaffTicketSummary[] = [
  {
    ticket_id: "TK-1",
    workspace_id: "moc-mien-florist",
    category: "order_problem",
    priority: "urgent",
    priority_reason: "urgent",
    summary: "Hoa bị dập",
    status: "open",
    status_label: "open",
    customer_ref: "0912345678",
    customer_phone: "0912 xxx 678",
    created_at: "2026-01-01T00:00:00+00:00",
    updated_at: "2026-01-01T00:00:00+00:00",
  },
  {
    ticket_id: "TK-2",
    workspace_id: "moc-mien-florist",
    category: "order_problem",
    priority: "normal",
    priority_reason: "normal",
    summary: "Giao trễ",
    status: "in_progress",
    status_label: "in_progress",
    customer_ref: "0987654321",
    customer_phone: "0987 xxx 321",
    created_at: "2026-01-01T00:00:00+00:00",
    updated_at: "2026-01-01T00:00:00+00:00",
  },
];

describe("TicketQueue", () => {
  it("shows status counts and emits the selected status filter", () => {
    const onStatusFilterChange = vi.fn();
    render(
      <TicketQueue
        tickets={tickets}
        selectedTicketId={null}
        onSelectTicket={vi.fn()}
        statusFilter={null}
        onStatusFilterChange={onStatusFilterChange}
        priorityFilter={null}
        onPriorityFilterChange={vi.fn()}
        searchTerm=""
        onSearchChange={vi.fn()}
        isLoading={false}
        counts={{ open: 1, in_progress: 1 }}
      />
    );

    expect(screen.getByText("Hàng đợi Ticket (2)")).toBeInTheDocument();
    const statusGroup = screen.getByRole("group", { name: "Lọc theo trạng thái" });
    expect(within(statusGroup).getByRole("button", { name: /Mới\s*\(1\)/ })).toBeInTheDocument();
    expect(within(statusGroup).getByRole("button", { name: /Đang xử lý\s*\(1\)/ })).toBeInTheDocument();

    fireEvent.click(within(statusGroup).getByRole("button", { name: /Đang xử lý/ }));
    expect(onStatusFilterChange).toHaveBeenCalledWith("in_progress");
  });

  it("renders native buttons inside a semantic list with aria-current and exposed sr-only priority", () => {
    const onSelectTicket = vi.fn();
    render(
      <TicketQueue
        tickets={tickets}
        selectedTicketId="TK-1"
        onSelectTicket={onSelectTicket}
        statusFilter={null}
        onStatusFilterChange={vi.fn()}
        priorityFilter={null}
        onPriorityFilterChange={vi.fn()}
        searchTerm=""
        onSearchChange={vi.fn()}
        isLoading={false}
      />
    );

    expect(screen.queryByRole("listbox")).not.toBeInTheDocument();

    const list = screen.getByRole("list", { name: "Danh sách ticket" });
    expect(within(list).queryByRole("option")).not.toBeInTheDocument();
    const items = within(list).getAllByRole("listitem");
    expect(items).toHaveLength(2);

    const firstButton = within(items[0]).getByRole("button");
    expect(firstButton.tagName).toBe("BUTTON");
    expect(firstButton).toHaveAttribute("aria-current", "true");
    expect(firstButton).not.toHaveAttribute("aria-label");
    expect(firstButton).toHaveAccessibleName(/Cấp thiết.*TK-1.*Hoa bị dập.*Mới/i);

    const secondButton = within(items[1]).getByRole("button");
    expect(secondButton.tagName).toBe("BUTTON");
    expect(secondButton).not.toHaveAttribute("aria-current");
    expect(secondButton).toHaveAccessibleName(/TK-2.*Giao trễ.*Đang xử lý/i);

    fireEvent.click(secondButton);
    expect(onSelectTicket).toHaveBeenCalledWith("TK-2");
  });
});
