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

  it("forwards limit and offset query parameters (including offset=0) and returns total", async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      json: async () => ({
        tickets: [
          {
            ticket_id: "TK-51",
            workspace_id: "moc-mien-florist",
            category: "order_problem",
            priority: "normal",
            priority_reason: "normal",
            summary: "Ticket 51",
            status: "open",
            status_label: "open",
            customer_ref: "0912345678",
            customer_phone: "0912345678",
            created_at: "2026-01-01T00:00:00+00:00",
            updated_at: "2026-01-01T00:00:00+00:00",
          },
        ],
        total: 120,
        limit: 50,
        offset: 0,
        counts: { open: 120 },
      }),
    });
    vi.stubGlobal("fetch", fetchMock);

    const service = new StaffTicketService(false);
    const firstPage = await service.listTickets("moc-mien-florist", {
      status: "open",
      priority: "normal",
      search: "hoa",
      limit: 50,
      offset: 0,
    });

    expect(firstPage.total).toBe(120);
    expect(firstPage.tickets).toHaveLength(1);
    expect(firstPage.counts).toEqual({ open: 120 });

    const [firstUrl] = fetchMock.mock.calls[0];
    const firstParams = new URL(String(firstUrl), "http://localhost").searchParams;
    expect(firstParams.get("status")).toBe("open");
    expect(firstParams.get("priority")).toBe("normal");
    expect(firstParams.get("search")).toBe("hoa");
    expect(firstParams.get("limit")).toBe("50");
    expect(firstParams.get("offset")).toBe("0");

    await service.listTickets("moc-mien-florist", {
      limit: 50,
      offset: 50,
    });

    const [secondUrl] = fetchMock.mock.calls[1];
    const secondParams = new URL(String(secondUrl), "http://localhost").searchParams;
    expect(secondParams.get("limit")).toBe("50");
    expect(secondParams.get("offset")).toBe("50");
  });

  it("forwards AbortSignal to fetch in listTickets", async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      json: async () => ({
        tickets: [],
        total: 0,
        counts: {},
      }),
    });
    vi.stubGlobal("fetch", fetchMock);

    const controller = new AbortController();
    const service = new StaffTicketService(false);
    await service.listTickets("moc-mien-florist", { search: "hoa" }, { signal: controller.signal });

    const [, init] = fetchMock.mock.calls[0];
    expect(init.signal).toBe(controller.signal);
  });

  it("rejects with AbortError in mock mode when signal is already aborted", async () => {
    const controller = new AbortController();
    controller.abort();

    const service = new StaffTicketService(true);
    await expect(
      service.listTickets("moc-mien-florist", {}, { signal: controller.signal })
    ).rejects.toMatchObject({ name: "AbortError" });
  });
});
