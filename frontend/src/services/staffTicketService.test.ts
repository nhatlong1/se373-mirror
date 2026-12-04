import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { StaffTicketService } from "./staffTicketService";

describe("StaffTicketService", () => {
  beforeEach(() => {
    localStorage.setItem("bizcare_auth_token", "token-123");
  });

  afterEach(() => {
    localStorage.clear();
    vi.restoreAllMocks();
  });

  it("sends the Bearer token and X-Workspace-ID on a reply", async () => {
    const response = {
      ticket: {
        ticket_id: "TK-1",
        workspace_id: "moc-mien-florist",
        category: "order_problem",
        priority: "normal",
        priority_reason: "test",
        summary: "test",
        details: "test",
        status: "open",
        status_label: "open",
        customer_ref: "0912345678",
        customer_phone: "0912 xxx 678",
        verified_customer_info: {},
        history: [],
        created_at: "2026-01-01T00:00:00+00:00",
        updated_at: "2026-01-01T00:00:00+00:00",
      },
      message: "ok",
    };
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      json: async () => response,
    });
    vi.stubGlobal("fetch", fetchMock);

    const service = new StaffTicketService(false);
    const result = await service.replyToTicket("moc-mien-florist", "TK-1", "Xin chào");

    expect(result.message).toBe("ok");
    const [url, init] = fetchMock.mock.calls[0];
    expect(String(url)).toContain("/api/v1/staff/tickets/TK-1/reply");
    expect(init.headers.Authorization).toBe("Bearer token-123");
    expect(init.headers["X-Workspace-ID"]).toBe("moc-mien-florist");
  });

  it("surfaces the API error detail", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue({
        ok: false,
        status: 403,
        json: async () => ({ error: { detail: "Truy cập bị từ chối" } }),
      })
    );

    const service = new StaffTicketService(false);
    await expect(
      service.listTickets("iron-viet-fitness", {})
    ).rejects.toThrow("Truy cập bị từ chối");
  });
});
