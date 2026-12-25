import React from "react";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { portalConfigService } from "@/services/portalConfigService";
import { DashboardData, ReadinessResponse } from "@/types/portalConfig";
import { DailyChart, DashboardPanel } from "./DashboardPanel";

const SAMPLE_SERIES: DashboardData["series"] = [
  { date: "2026-12-20", runs: 12, conversations: 5, cost_usd: 0.042 },
  { date: "2026-12-21", runs: 28, conversations: 11, cost_usd: 0.115 },
  { date: "2026-12-22", runs: 0, conversations: 0, cost_usd: 0 },
];

describe("DailyChart accessibility (WCAG 2.2 SC 4.1.2 & SC 1.4.13)", () => {
  it("renders each bar as a native button with a descriptive aria-label and visible focus styling", () => {
    render(<DailyChart series={SAMPLE_SERIES} />);

    const bar1 = screen.getByRole("button", { name: /2026-12-20: 12 lượt, 5 hội thoại/i });
    const bar2 = screen.getByRole("button", { name: /2026-12-21: 28 lượt, 11 hội thoại/i });
    const bar3 = screen.getByRole("button", { name: /2026-12-22: 0 lượt, 0 hội thoại/i });

    for (const bar of [bar1, bar2, bar3]) {
      expect(bar.tagName).toBe("BUTTON");
      expect(bar).toHaveAttribute("type", "button");
      expect(bar.className).toContain("bizcare-focus-inset");
    }
  });

  it("links the active bar to a hoverable role='tooltip' via aria-describedby without pointer-events-none", () => {
    render(<DailyChart series={SAMPLE_SERIES} />);

    const bar1 = screen.getByRole("button", { name: /2026-12-20: 12 lượt/i });
    expect(screen.queryByRole("tooltip")).not.toBeInTheDocument();
    expect(bar1).not.toHaveAttribute("aria-describedby");

    fireEvent.mouseEnter(bar1);

    const tooltip = screen.getByRole("tooltip");
    expect(tooltip).toHaveTextContent("2026-12-20");
    expect(tooltip).toHaveTextContent("12 lượt");
    expect(tooltip.className).not.toContain("pointer-events-none");
    expect(tooltip.id).toBeTruthy();
    expect(bar1).toHaveAttribute("aria-describedby", tooltip.id);

    // Moving the pointer from the bar onto the tooltip keeps the tooltip open
    fireEvent.mouseLeave(bar1, { relatedTarget: tooltip });
    fireEvent.mouseEnter(tooltip);
    expect(screen.getByRole("tooltip")).toBeInTheDocument();

    // Leaving the plot container closes the hover tooltip
    fireEvent.mouseLeave(tooltip.parentElement as HTMLElement, { relatedTarget: document.body });
    expect(screen.queryByRole("tooltip")).not.toBeInTheDocument();
  });

  it("dismisses the tooltip on Escape without moving keyboard focus, and re-shows on focusing another bar", () => {
    render(<DailyChart series={SAMPLE_SERIES} />);

    const bar1 = screen.getByRole("button", { name: /2026-12-20: 12 lượt/i });
    const bar2 = screen.getByRole("button", { name: /2026-12-21: 28 lượt/i });

    act(() => {
      bar1.focus();
    });
    expect(bar1).toHaveFocus();
    expect(screen.getByRole("tooltip")).toHaveTextContent("2026-12-20");

    // Pressing Escape hides the tooltip while keeping keyboard focus on bar1
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("tooltip")).not.toBeInTheDocument();
    expect(bar1).toHaveFocus();
    expect(bar1).not.toHaveAttribute("aria-describedby");

    // Moving focus to another bar shows the tooltip again for the new bar
    act(() => {
      bar2.focus();
    });
    expect(bar2).toHaveFocus();
    const tooltip = screen.getByRole("tooltip");
    expect(tooltip).toHaveTextContent("2026-12-21");
    expect(bar2).toHaveAttribute("aria-describedby", tooltip.id);
  });
});

const SAMPLE_DASHBOARD: DashboardData = {
  workspace_id: "moc-mien-florist",
  days: 14,
  totals: {
    runs: 40,
    conversations: 18,
    avg_latency_ms: 1200,
    p95_latency_ms: 2800,
    total_tokens: 15400,
    avg_tokens_per_run: 385,
    estimated_cost_usd: 0.142,
    errors: 1,
    pending_reviews: 2,
  },
  by_handler: {
    uc02: 20,
    uc03: 14,
    uc01: 6,
  },
  by_use_case: {
    "UC-01": 40,
    "UC-02": 20,
    "UC-03": 14,
    "UC-08": 30,
  },
  by_intent: {
    faq: 20,
    order_status: 14,
  },
  by_channel: {
    widget: 25,
    messenger: 15,
  },
  uc08_verdicts: {
    approve: 22,
    revise: 6,
    block: 2,
  },
  staff_reviews: {
    approve: 4,
    pending: 2,
  },
  tickets: {
    total: 5,
    by_status: { open: 2, resolved: 3 },
    by_priority: { urgent: 1, high: 1, normal: 3 },
  },
  series: SAMPLE_SERIES,
};

describe("DashboardPanel observability parity", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("renders by_handler and by_use_case summary card and opens its drill-down drawer", async () => {
    vi.spyOn(portalConfigService, "getDashboard").mockResolvedValue(SAMPLE_DASHBOARD);

    render(<DashboardPanel workspaceId="moc-mien-florist" />);

    await screen.findByText("Bộ xử lý & Chức năng");
    expect(screen.getByText("3 bộ xử lý · 4 chức năng")).toBeInTheDocument();
    expect(screen.getByText("Hỏi đáp kho tri thức")).toBeInTheDocument();
    expect(screen.getByText("Tra cứu đơn hàng / lịch hẹn")).toBeInTheDocument();
    expect(screen.queryByText(/UC-0[1-8]/)).not.toBeInTheDocument();

    fireEvent.click(screen.getByText("Bộ xử lý & Chức năng"));

    const dialog = await screen.findByRole("dialog", { name: "Chi tiết bộ xử lý & Chức năng" });
    expect(within(dialog).getByText("Tổng lượt bộ xử lý")).toBeInTheDocument();
    expect(within(dialog).getByText("Tổng lượt chức năng")).toBeInTheDocument();
    expect(within(dialog).getByText("Theo bộ xử lý")).toBeInTheDocument();
    expect(within(dialog).getByText("Theo chức năng")).toBeInTheDocument();
    expect(within(dialog).getByText("Hỏi đáp kho tri thức")).toBeInTheDocument();
    expect(within(dialog).getByText("Kiểm duyệt câu trả lời")).toBeInTheDocument();
    expect(within(dialog).queryByText(/UC-0[1-8]/)).not.toBeInTheDocument();
  });

  it("renders approve, revise, and block UC-08 verdicts with Vietnamese labels in the channels drawer", async () => {
    vi.spyOn(portalConfigService, "getDashboard").mockResolvedValue(SAMPLE_DASHBOARD);

    render(<DashboardPanel workspaceId="moc-mien-florist" />);

    await screen.findByText("Kênh hỗ trợ & Phản hồi");
    fireEvent.click(screen.getByText("Kênh hỗ trợ & Phản hồi"));

    const dialog = await screen.findByRole("dialog", { name: "Chi tiết kênh hỗ trợ & Phản hồi" });
    expect(within(dialog).getByText("Kiểm duyệt tự động bằng AI")).toBeInTheDocument();
    expect(within(dialog).getByText("Đạt")).toBeInTheDocument();
    expect(within(dialog).getByText("Cần chỉnh sửa")).toBeInTheDocument();
    expect(within(dialog).getByText("Bị chặn")).toBeInTheDocument();
    expect(within(dialog).queryByText("approve")).not.toBeInTheDocument();
    expect(within(dialog).queryByText("revise")).not.toBeInTheDocument();
    expect(within(dialog).queryByText("block")).not.toBeInTheDocument();
  });

  it("handles empty by_handler and by_use_case gracefully", async () => {
    vi.spyOn(portalConfigService, "getDashboard").mockResolvedValue({
      ...SAMPLE_DASHBOARD,
      by_handler: {},
      by_use_case: {},
      uc08_verdicts: {},
    });

    render(<DashboardPanel workspaceId="moc-mien-florist" />);

    await waitFor(() => {
      expect(screen.getByText("Bộ xử lý & Chức năng")).toBeInTheDocument();
    });
    expect(screen.getByText("Chưa có dữ liệu bộ xử lý.")).toBeInTheDocument();
    expect(screen.getByText("Chưa có dữ liệu chức năng.")).toBeInTheDocument();
  });
});

const READY_OK: ReadinessResponse = {
  status: "ok",
  version: "1.4.2",
  timestamp: "2026-12-25T08:00:00Z",
  telemetry: {
    enabled: true,
    auth_verified: true,
    error_count: 0,
    last_error: null,
  },
};

const READY_DISABLED: ReadinessResponse = {
  status: "ok",
  version: "1.4.2",
  timestamp: "2026-12-25T08:00:00Z",
  telemetry: {
    enabled: false,
    auth_verified: null,
    error_count: 0,
    last_error: null,
  },
};

const READY_DEGRADED: ReadinessResponse = {
  status: "degraded",
  version: "1.4.2",
  timestamp: "2026-12-25T08:05:00Z",
  telemetry: {
    enabled: true,
    auth_verified: false,
    error_count: 3,
    last_error: "export: TimeoutError",
  },
};

describe("DashboardPanel readiness & telemetry status", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("renders healthy readiness pill and expands diagnostic details on click", async () => {
    vi.spyOn(portalConfigService, "getDashboard").mockResolvedValue(SAMPLE_DASHBOARD);
    vi.spyOn(portalConfigService, "getReadiness").mockResolvedValue(READY_OK);

    render(<DashboardPanel workspaceId="moc-mien-florist" />);

    const badgeButton = await screen.findByRole("button", { name: /Trạng thái hệ thống: Sẵn sàng/i });
    expect(badgeButton).toHaveAttribute("aria-expanded", "false");

    fireEvent.click(badgeButton);

    expect(badgeButton).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByText("1.4.2")).toBeInTheDocument();
    expect(screen.getByText("Đang bật")).toBeInTheDocument();
    expect(screen.getByText("Đã xác thực")).toBeInTheDocument();
    expect(screen.getByText("Không có")).toBeInTheDocument();
  });

  it("shows telemetry as disabled rather than degraded when enabled is false and status is ok", async () => {
    vi.spyOn(portalConfigService, "getDashboard").mockResolvedValue(SAMPLE_DASHBOARD);
    vi.spyOn(portalConfigService, "getReadiness").mockResolvedValue(READY_DISABLED);

    render(<DashboardPanel workspaceId="moc-mien-florist" />);

    const badgeButton = await screen.findByRole("button", {
      name: /Trạng thái hệ thống: Sẵn sàng · Telemetry tắt/i,
    });
    expect(screen.queryByText(/Hệ thống đang ở trạng thái suy giảm/i)).not.toBeInTheDocument();

    fireEvent.click(badgeButton);
    expect(screen.getByText("Đã tắt")).toBeInTheDocument();
    expect(screen.getByText("Chưa kiểm tra")).toBeInTheDocument();
  });

  it("renders degraded warning banner with error_count and last_error and expands full details", async () => {
    vi.spyOn(portalConfigService, "getDashboard").mockResolvedValue(SAMPLE_DASHBOARD);
    vi.spyOn(portalConfigService, "getReadiness").mockResolvedValue(READY_DEGRADED);

    render(<DashboardPanel workspaceId="moc-mien-florist" />);

    const banner = await screen.findByRole("status");
    expect(banner).toHaveTextContent(/Hệ thống đang ở trạng thái suy giảm/i);
    expect(within(banner).getByText("export: TimeoutError")).toBeInTheDocument();
    expect(within(banner).getByText("3")).toBeInTheDocument();

    const badgeButton = screen.getByRole("button", {
      name: /Trạng thái hệ thống: Hệ thống suy giảm/i,
    });
    fireEvent.click(badgeButton);

    expect(within(banner).getByText("1.4.2")).toBeInTheDocument();
    expect(within(banner).getByText("Thất bại")).toBeInTheDocument();
  });

  it("renders neutral unavailable pill on probe failure without blocking dashboard metrics", async () => {
    vi.spyOn(portalConfigService, "getDashboard").mockResolvedValue(SAMPLE_DASHBOARD);
    vi.spyOn(portalConfigService, "getReadiness").mockRejectedValue(new Error("Network timeout"));

    render(<DashboardPanel workspaceId="moc-mien-florist" />);

    await screen.findByRole("button", {
      name: /Trạng thái hệ thống: Không kiểm tra được/i,
    });
    expect(await screen.findByText("Bộ xử lý & Chức năng")).toBeInTheDocument();
    expect(screen.queryByText(/Hệ thống đang ở trạng thái suy giảm/i)).not.toBeInTheDocument();
  });
});
