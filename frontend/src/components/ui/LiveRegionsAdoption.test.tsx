import React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { SessionsPanel } from "@/components/auth/SessionsPanel";
import { MessageBubble } from "@/components/widget/MessageBubble";
import { WidgetBlockedCard } from "@/components/widget/WidgetBlockedCard";
import { TicketDetailView } from "@/components/staff/TicketDetailView";
import { TicketQueue } from "@/components/staff/TicketQueue";
import { DocumentEditorModal } from "@/components/portal/DocumentEditorModal";
import { DocumentDetailDrawer } from "@/components/portal/DocumentDetailDrawer";
import { KnowledgeQueryPanel } from "@/components/portal/KnowledgeQueryPanel";
import { BusinessApiCard } from "@/components/portal/config/BusinessApiCard";
import { FanpagePanel } from "@/components/portal/config/FanpagePanel";
import { authService } from "@/services/authService";
import { portalKbService } from "@/services/portalKbService";
import { portalConfigService } from "@/services/portalConfigService";
import { StaffTicketDetailResponse } from "@/types/staffTicket";

describe("Feature panel live-region adoption", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("SessionsPanel announces loading politely via SrLiveRegion and errors via role='alert'", async () => {
    vi.spyOn(authService, "listSessions").mockRejectedValue(new Error("Mất kết nối phiên"));

    render(<SessionsPanel />);
    expect(screen.getByRole("status")).toHaveTextContent("Đang tải danh sách phiên...");

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Mất kết nối phiên");
  });

  it("MessageBubble announces copy confirmation via SrLiveRegion without moving focus", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", {
      value: { writeText },
      configurable: true,
    });

    render(
      <MessageBubble
        message={{
          id: "m1",
          sender: "agent",
          text: "Xin chào quý khách",
          timestamp: "2026-12-20T10:00:00Z",
        }}
      />
    );

    const status = screen.getByRole("status");
    expect(status).toHaveTextContent("");

    const copyBtn = screen.getByRole("button", { name: "Sao chép tin nhắn" });
    copyBtn.focus();
    fireEvent.click(copyBtn);

    await waitFor(() => {
      expect(status).toHaveTextContent("Đã sao chép tin nhắn");
    });
    expect(document.activeElement).toBe(copyBtn);
  });

  it("WidgetBlockedCard renders its blocked notice with role='alert' after opening", () => {
    render(
      <WidgetBlockedCard
        title="Tạm thời chưa thể kết nối khung chat"
        detail="Cửa hàng đang cập nhật hệ thống hỗ trợ. Anh/chị vui lòng thử lại sau ít phút."
      />
    );

    expect(screen.queryByRole("alert")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Mở khung chat hỗ trợ" }));

    const alert = screen.getByRole("alert");
    expect(alert).toHaveTextContent("Tạm thời chưa thể kết nối khung chat");
  });

  it("TicketDetailView announces phone copy confirmation via SrLiveRegion without moving focus", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", {
      value: { writeText },
      configurable: true,
    });

    const detail: StaffTicketDetailResponse = {
      ticket: {
        ticket_id: "TK-100",
        workspace_id: "moc-mien-florist",
        category: "order_problem",
        priority: "normal",
        priority_reason: "normal",
        summary: "Khách hỏi đơn",
        details: "Cần hỗ trợ",
        status: "open",
        status_label: "open",
        customer_ref: "0912345678",
        customer_phone: "0912345678",
        verified_customer_info: {},
        created_at: "2026-01-01T00:00:00+00:00",
        updated_at: "2026-01-01T00:00:00+00:00",
        history: [],
      },
    };

    render(
      <TicketDetailView
        detailResponse={detail}
        isLoading={false}
        isSubmitting={false}
        onTransition={vi.fn(async () => true)}
        onReply={vi.fn(async () => true)}
      />
    );

    const status = screen.getByRole("status");
    expect(status).toHaveTextContent("");

    const copyBtn = screen.getByRole("button", { name: "Sao chép SĐT" });
    copyBtn.focus();
    fireEvent.click(copyBtn);

    await waitFor(() => {
      expect(status).toHaveTextContent("Đã sao chép SĐT");
    });
    expect(document.activeElement).toBe(copyBtn);
  });

  it("TicketQueue announces loading state via mounted SrLiveRegion", () => {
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
        isLoading={true}
      />
    );

    expect(screen.getByRole("status")).toHaveTextContent("Đang tải danh sách ticket...");
  });

  it("DocumentEditorModal exposes role='status' while fetching and role='alert' on fetch error", async () => {
    vi.spyOn(portalKbService, "readVersionContent").mockRejectedValue(
      new Error("Không đọc được tài liệu")
    );

    render(
      <DocumentEditorModal
        isOpen={true}
        onClose={vi.fn()}
        workspaceId="ws-1"
        docId="doc-1.md"
        activeVersion={1}
        latestVersion={1}
        ownerUsername="owner"
        onSaveSuccess={vi.fn()}
      />
    );

    expect(screen.getByRole("status")).toHaveTextContent("Đang tải nội dung tài liệu...");
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Không đọc được tài liệu");
  });

  it("DocumentDetailDrawer announces loading via SrLiveRegion and errors via role='alert'", async () => {
    vi.spyOn(portalKbService, "getDocument").mockRejectedValue(
      new Error("Không tải được chi tiết")
    );

    render(
      <DocumentDetailDrawer
        isOpen={true}
        onClose={vi.fn()}
        workspaceId="ws-1"
        docId="doc-1.md"
        onUploadNewVersionClick={vi.fn()}
        onReindexClick={vi.fn()}
        onRollbackClick={vi.fn()}
      />
    );

    expect(screen.getByRole("status")).toHaveTextContent("Đang tải chi tiết tài liệu...");
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Không tải được chi tiết");
  });

  it("KnowledgeQueryPanel announces query errors with role='alert' and retrieval summary with role='status'", async () => {
    const querySpy = vi
      .spyOn(portalKbService, "queryKnowledge")
      .mockRejectedValueOnce(new Error("Lỗi truy xuất"))
      .mockResolvedValueOnce({
        status: "RETRIEVED",
        workspace_id: "ws-1",
        relevance_threshold: 0.5,
        chunks: [],
      });

    render(<KnowledgeQueryPanel workspaceId="ws-1" />);

    const toggleBtn = screen.getByRole("button", { name: /Thử hỏi trợ lý/i });
    fireEvent.click(toggleBtn);

    const input = screen.getByPlaceholderText(/VD:/i);
    fireEvent.change(input, { target: { value: "chính sách đổi trả" } });
    fireEvent.click(screen.getByRole("button", { name: /Kiểm tra tìm kiếm/i }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Lỗi truy xuất");

    fireEvent.click(screen.getByRole("button", { name: /Kiểm tra tìm kiếm/i }));
    await waitFor(() => expect(querySpy).toHaveBeenCalledTimes(2));
    expect(await screen.findByRole("status")).toHaveTextContent("Đã tìm thấy");
  });

  it("BusinessApiCard exposes role='alert' on failed /meta check and role='status' on passing check", async () => {
    vi.spyOn(portalConfigService, "checkBusinessApi")
      .mockResolvedValueOnce({
        ok: false,
        checked_at: "2026-01-01T00:00:00+00:00",
        checks: [{ key: "reach", label: "Kết nối", ok: false, detail: "Timeout" }],
        capabilities: null,
        api_profile: {},
        generic_tools: [],
      })
      .mockResolvedValueOnce({
        ok: true,
        checked_at: "2026-01-01T00:00:01+00:00",
        checks: [{ key: "reach", label: "Kết nối", ok: true, detail: "" }],
        capabilities: null,
        api_profile: {},
        generic_tools: [],
      });
    vi.spyOn(portalConfigService, "getBusinessApi").mockResolvedValue({
      connected: true,
      business_api_url: "https://api.example.com",
      token_saved: true,
      meta_synced: true,
      api_profile: {},
      capabilities: null,
      generic_tools: [],
    });

    render(
      <BusinessApiCard
        workspaceId="ws-1"
        view={{
          connected: true,
          business_api_url: "https://api.example.com",
          token_saved: true,
          meta_synced: false,
          api_profile: {},
          capabilities: null,
          generic_tools: [],
        }}
        onViewChange={vi.fn()}
        onSynced={vi.fn(async () => {})}
      />
    );

    const checkBtn = screen.getByRole("button", { name: /Kiểm tra & Đồng bộ/i });
    fireEvent.click(checkBtn);
    const alerts = await screen.findAllByRole("alert");
    expect(alerts.some((el) => el.textContent?.includes("Chưa đồng bộ được cấu hình API"))).toBe(true);

    fireEvent.click(checkBtn);
    await waitFor(() => {
      const statuses = screen.getAllByRole("status");
      expect(statuses.some((el) => el.textContent?.includes("Đã đồng bộ thành công"))).toBe(true);
    });
  });

  it("FanpagePanel exposes role='alert' on failed connection check and role='status' on passing check", async () => {
    const baseFanpage = {
      connected: true,
      page_id: "123",
      page_name: "Shop Demo",
      token_saved: true,
      token_updated_at: "2026-01-01T00:00:00+00:00",
      callback_url: "https://hook.example.com/webhook",
      callback_path: "/webhook",
      app_secret_configured: true,
      verify_token_configured: true,
      webhook_verified_at: null,
      page_subscribed: true,
      last_check_at: null,
      last_check_ok: null,
      last_checks: [],
      last_message_at: null,
      recent_sends: [],
    };
    vi.spyOn(portalConfigService, "getFanpage")
      .mockResolvedValueOnce(baseFanpage)
      .mockResolvedValueOnce({
        ...baseFanpage,
        last_check_at: "2026-01-01T00:00:00+00:00",
        last_check_ok: false,
        last_checks: [{ key: "token", label: "Token", ok: false, detail: "Expired" }],
      })
      .mockResolvedValueOnce({
        ...baseFanpage,
        last_check_at: "2026-01-01T00:00:01+00:00",
        last_check_ok: true,
        last_checks: [{ key: "token", label: "Token", ok: true, detail: "" }],
      });
    vi.spyOn(portalConfigService, "checkFanpage")
      .mockResolvedValueOnce({
        ok: false,
        checked_at: "2026-01-01T00:00:00+00:00",
        checks: [{ key: "token", label: "Token", ok: false, detail: "Expired" }],
      })
      .mockResolvedValueOnce({
        ok: true,
        checked_at: "2026-01-01T00:00:01+00:00",
        checks: [{ key: "token", label: "Token", ok: true, detail: "" }],
      });

    render(<FanpagePanel workspaceId="ws-1" />);

    const checkBtn = await screen.findByRole("button", { name: "Kiểm tra kết nối" });
    fireEvent.click(checkBtn);
    expect(await screen.findByRole("alert")).toHaveTextContent("Chưa kết nối được");

    fireEvent.click(checkBtn);
    expect(await screen.findByRole("status")).toHaveTextContent("Kết nối hoạt động");
  });
});
