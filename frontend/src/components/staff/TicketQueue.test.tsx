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

  it("renders visible semantic Badge labels for urgent and high priority tickets (SC 1.4.1)", () => {
    const withHigh: StaffTicketSummary[] = [
      ...tickets,
      {
        ...tickets[1],
        ticket_id: "TK-3-VERY-LONG-TICKET-IDENTIFIER-123456",
        priority: "high",
        summary: "Khách hỏi gấp",
      },
    ];

    render(
      <TicketQueue
        tickets={withHigh}
        selectedTicketId={null}
        onSelectTicket={vi.fn()}
        statusFilter={null}
        onStatusFilterChange={vi.fn()}
        priorityFilter={null}
        onPriorityFilterChange={vi.fn()}
        searchTerm=""
        onSearchChange={vi.fn()}
        isLoading={false}
      />
    );

    const list = screen.getByRole("list", { name: "Danh sách ticket" });
    const items = within(list).getAllByRole("listitem");
    expect(items).toHaveLength(3);

    const urgentItem = screen.getByText("TK-1").closest("li") as HTMLElement;
    const urgentBadge = within(urgentItem).getByText("Cấp thiết");
    expect(urgentBadge).toBeVisible();
    expect(urgentBadge.className).not.toContain("sr-only");
    expect(urgentBadge.className).toContain("text-status-urgent");

    const highItem = screen
      .getByText("TK-3-VERY-LONG-TICKET-IDENTIFIER-123456")
      .closest("li") as HTMLElement;
    const highBadge = within(highItem).getByText("Cao");
    expect(highBadge).toBeVisible();
    expect(highBadge.className).not.toContain("sr-only");
    expect(highBadge.className).toContain("text-status-high");

    const longId = within(highItem).getByText("TK-3-VERY-LONG-TICKET-IDENTIFIER-123456");
    expect(longId.className).toContain("truncate");

    const normalItem = screen.getByText("TK-2").closest("li") as HTMLElement;
    expect(within(normalItem).queryByText("Bình thường")).not.toBeInTheDocument();
  });

  it("renders the search clear button with 24x24px minimum target classes and clears search on click (SC 2.5.8)", () => {
    const onSearchChange = vi.fn();
    render(
      <TicketQueue
        tickets={tickets}
        selectedTicketId={null}
        onSelectTicket={vi.fn()}
        statusFilter={null}
        onStatusFilterChange={vi.fn()}
        priorityFilter={null}
        onPriorityFilterChange={vi.fn()}
        searchTerm="hoa"
        onSearchChange={onSearchChange}
        isLoading={false}
      />
    );

    const clearBtn = screen.getByRole("button", { name: "Xoá từ khoá tìm kiếm" });
    expect(clearBtn.className).toContain("min-h-6");
    expect(clearBtn.className).toContain("min-w-6");
    expect(clearBtn.className).not.toContain("h-5");
    expect(clearBtn.className).not.toContain("w-5");

    fireEvent.click(clearBtn);
    expect(onSearchChange).toHaveBeenCalledWith("");
  });

  it("supports ArrowDown, ArrowUp, Home, and End keyboard navigation across ticket rows", () => {
    const onSelectTicket = vi.fn();
    const threeTickets: StaffTicketSummary[] = [
      { ...tickets[0], ticket_id: "TK-1", created_at: "2026-01-03T00:00:00+00:00" },
      { ...tickets[1], ticket_id: "TK-2", created_at: "2026-01-02T00:00:00+00:00" },
      { ...tickets[1], ticket_id: "TK-3", summary: "Hỏi hoá đơn", created_at: "2026-01-01T00:00:00+00:00" },
    ];

    render(
      <TicketQueue
        tickets={threeTickets}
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

    const list = screen.getByRole("list", { name: "Danh sách ticket" });
    const buttons = within(list).getAllByRole("button");
    expect(buttons).toHaveLength(3);

    buttons[0].focus();
    fireEvent.keyDown(buttons[0], { key: "ArrowDown" });
    expect(document.activeElement).toBe(buttons[1]);
    expect(onSelectTicket).toHaveBeenLastCalledWith("TK-2");

    fireEvent.keyDown(buttons[1], { key: "End" });
    expect(document.activeElement).toBe(buttons[2]);
    expect(onSelectTicket).toHaveBeenLastCalledWith("TK-3");

    fireEvent.keyDown(buttons[2], { key: "ArrowUp" });
    expect(document.activeElement).toBe(buttons[1]);
    expect(onSelectTicket).toHaveBeenLastCalledWith("TK-2");

    fireEvent.keyDown(buttons[1], { key: "Home" });
    expect(document.activeElement).toBe(buttons[0]);
    expect(onSelectTicket).toHaveBeenLastCalledWith("TK-1");
  });

  it("renders a persistent inline error panel with Retry instead of EmptyState when empty and errorMessage is set", () => {
    const onRefresh = vi.fn();
    render(
      <TicketQueue
        tickets={[]}
        selectedTicketId={null}
        onSelectTicket={vi.fn()}
        statusFilter={null}
        onStatusFilterChange={vi.fn()}
        priorityFilter={null}
        onPriorityFilterChange={vi.fn()}
        searchTerm=""
        onSearchChange={vi.fn()}
        isLoading={false}
        onRefresh={onRefresh}
        errorMessage="Mất kết nối tới máy chủ ticket"
      />
    );

    const alert = screen.getByRole("alert");
    expect(alert).toHaveTextContent("Không thể tải danh sách ticket");
    expect(alert).toHaveTextContent("Mất kết nối tới máy chủ ticket");
    expect(
      screen.queryByText("Không tìm thấy ticket nào phù hợp với bộ lọc.")
    ).not.toBeInTheDocument();

    const retryButton = within(alert).getByRole("button", { name: "Thử lại" });
    fireEvent.click(retryButton);
    expect(onRefresh).toHaveBeenCalledTimes(1);
  });

  it("renders an inline error banner with Retry above stale ticket rows when tickets remain visible", () => {
    const onRefresh = vi.fn();
    render(
      <TicketQueue
        tickets={tickets}
        selectedTicketId="TK-1"
        onSelectTicket={vi.fn()}
        statusFilter={null}
        onStatusFilterChange={vi.fn()}
        priorityFilter={null}
        onPriorityFilterChange={vi.fn()}
        searchTerm=""
        onSearchChange={vi.fn()}
        isLoading={false}
        onRefresh={onRefresh}
        errorMessage="Không thể làm mới danh sách"
      />
    );

    const alert = screen.getByRole("alert");
    expect(alert).toHaveTextContent("Không thể làm mới danh sách");
    expect(screen.getByRole("list", { name: "Danh sách ticket" })).toBeInTheDocument();
    expect(screen.getByText("Hoa bị dập")).toBeInTheDocument();

    const retryButton = within(alert).getByRole("button", { name: "Thử lại" });
    fireEvent.click(retryButton);
    expect(onRefresh).toHaveBeenCalledTimes(1);
  });

  it("displays backend totalCount in the header and hides pagination when totalCount <= pageSize", () => {
    render(
      <TicketQueue
        tickets={tickets}
        selectedTicketId={null}
        onSelectTicket={vi.fn()}
        statusFilter={null}
        onStatusFilterChange={vi.fn()}
        priorityFilter={null}
        onPriorityFilterChange={vi.fn()}
        searchTerm=""
        onSearchChange={vi.fn()}
        isLoading={false}
        totalCount={50}
        offset={0}
        pageSize={50}
        onPageChange={vi.fn()}
      />
    );

    expect(screen.getByText("Hàng đợi Ticket (50)")).toBeInTheDocument();
    expect(
      screen.queryByRole("navigation", { name: "Phân trang hàng đợi ticket" })
    ).not.toBeInTheDocument();
  });

  it("renders pagination controls with active range, disables boundary buttons, and emits expected offsets", () => {
    const onPageChange = vi.fn();
    const { rerender } = render(
      <TicketQueue
        tickets={tickets}
        selectedTicketId={null}
        onSelectTicket={vi.fn()}
        statusFilter={null}
        onStatusFilterChange={vi.fn()}
        priorityFilter={null}
        onPriorityFilterChange={vi.fn()}
        searchTerm=""
        onSearchChange={vi.fn()}
        isLoading={false}
        totalCount={120}
        offset={0}
        pageSize={50}
        onPageChange={onPageChange}
      />
    );

    expect(screen.getByText("Hàng đợi Ticket (120)")).toBeInTheDocument();
    const nav = screen.getByRole("navigation", { name: "Phân trang hàng đợi ticket" });
    expect(within(nav).getByText("1–50 / 120")).toBeInTheDocument();

    const prevBtn = within(nav).getByRole("button", { name: "Trang trước" });
    const nextBtn = within(nav).getByRole("button", { name: "Trang sau" });
    expect(prevBtn).toBeDisabled();
    expect(nextBtn).not.toBeDisabled();

    fireEvent.click(nextBtn);
    expect(onPageChange).toHaveBeenCalledWith(50);

    // Middle page: both enabled
    rerender(
      <TicketQueue
        tickets={tickets}
        selectedTicketId={null}
        onSelectTicket={vi.fn()}
        statusFilter={null}
        onStatusFilterChange={vi.fn()}
        priorityFilter={null}
        onPriorityFilterChange={vi.fn()}
        searchTerm=""
        onSearchChange={vi.fn()}
        isLoading={false}
        totalCount={120}
        offset={50}
        pageSize={50}
        onPageChange={onPageChange}
      />
    );
    expect(within(nav).getByText("51–100 / 120")).toBeInTheDocument();
    expect(prevBtn).not.toBeDisabled();
    expect(nextBtn).not.toBeDisabled();

    fireEvent.click(prevBtn);
    expect(onPageChange).toHaveBeenLastCalledWith(0);

    fireEvent.click(nextBtn);
    expect(onPageChange).toHaveBeenLastCalledWith(100);

    // Last page: Next disabled
    rerender(
      <TicketQueue
        tickets={tickets}
        selectedTicketId={null}
        onSelectTicket={vi.fn()}
        statusFilter={null}
        onStatusFilterChange={vi.fn()}
        priorityFilter={null}
        onPriorityFilterChange={vi.fn()}
        searchTerm=""
        onSearchChange={vi.fn()}
        isLoading={false}
        totalCount={120}
        offset={100}
        pageSize={50}
        onPageChange={onPageChange}
      />
    );
    expect(within(nav).getByText("101–120 / 120")).toBeInTheDocument();
    expect(prevBtn).not.toBeDisabled();
    expect(nextBtn).toBeDisabled();

    // Loading state: both disabled
    rerender(
      <TicketQueue
        tickets={tickets}
        selectedTicketId={null}
        onSelectTicket={vi.fn()}
        statusFilter={null}
        onStatusFilterChange={vi.fn()}
        priorityFilter={null}
        onPriorityFilterChange={vi.fn()}
        searchTerm=""
        onSearchChange={vi.fn()}
        isLoading={true}
        totalCount={120}
        offset={50}
        pageSize={50}
        onPageChange={onPageChange}
      />
    );
    expect(prevBtn).toBeDisabled();
    expect(nextBtn).toBeDisabled();
  });
});
