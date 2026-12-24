import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { CustomerProfileApiError, customerProfileService } from "./customerProfileService";

describe("customerProfileService", () => {
  beforeEach(() => {
    localStorage.setItem("bizcare_auth_token", "token-profile-123");
  });

  afterEach(() => {
    localStorage.clear();
    vi.restoreAllMocks();
  });

  it("encodes workspaceId and customerId and sends X-Workspace-ID and Bearer token on GET", async () => {
    const profilePayload = {
      workspace_id: "ws/special 1",
      customer_id: "+84 912/345",
      full_name: "Nguyễn Văn An",
      salutation: "anh",
      preferred_services: ["Hoa hồng Ecuador"],
      ticket_history: ["TCK-MM-10131"],
      attributes: { preferred_branch: "Quận 1" },
      created_at: "2026-01-01T08:00:00Z",
      updated_at: "2026-01-02T08:00:00Z",
      last_interaction_at: "2026-01-03T08:00:00Z",
      retention_days: 30,
    };
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      json: async () => profilePayload,
    });
    vi.stubGlobal("fetch", fetchMock);

    const result = await customerProfileService.getProfile("ws/special 1", "+84 912/345");

    expect(result).toEqual(profilePayload);
    const [url, init] = fetchMock.mock.calls[0];
    expect(String(url)).toContain(
      "/api/v1/workspaces/ws%2Fspecial%201/customers/%2B84%20912%2F345/profile"
    );
    expect(init.method).toBe("GET");
    expect(init.headers["X-Workspace-ID"]).toBe("ws/special 1");
    expect(init.headers.Authorization).toBe("Bearer token-profile-123");
  });

  it("encodes path segments and sends headers on DELETE", async () => {
    const deletePayload = {
      status: "deleted",
      workspace_id: "moc-mien-florist",
      customer_id: "+84912345678",
      message: "Hồ sơ của khách hàng '+84912345678' đã được xóa hoàn toàn khỏi workspace 'moc-mien-florist'.",
    };
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      json: async () => deletePayload,
    });
    vi.stubGlobal("fetch", fetchMock);

    const result = await customerProfileService.deleteProfile("moc-mien-florist", "+84912345678");

    expect(result).toEqual(deletePayload);
    const [url, init] = fetchMock.mock.calls[0];
    expect(String(url)).toContain(
      "/api/v1/workspaces/moc-mien-florist/customers/%2B84912345678/profile"
    );
    expect(init.method).toBe("DELETE");
    expect(init.headers["X-Workspace-ID"]).toBe("moc-mien-florist");
    expect(init.headers.Authorization).toBe("Bearer token-profile-123");
  });

  it("parses RFC 9457 error.detail and preserves status 404", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue({
        ok: false,
        status: 404,
        json: async () => ({
          error: {
            detail:
              "Customer profile for '0912345678' was not found or has expired after retention window in workspace 'moc-mien-florist'.",
          },
        }),
      })
    );

    await expect(
      customerProfileService.getProfile("moc-mien-florist", "0912345678")
    ).rejects.toSatisfy((err: unknown) => {
      return (
        err instanceof CustomerProfileApiError &&
        err.status === 404 &&
        err.message.includes("was not found or has expired")
      );
    });
  });

  it("parses top-level detail and preserves status 403 for cross-tenant isolation errors", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue({
        ok: false,
        status: 403,
        json: async () => ({
          detail:
            "Cross-tenant access forbidden: caller workspace 'iron-viet-fitness' cannot access workspace 'moc-mien-florist'.",
        }),
      })
    );

    await expect(
      customerProfileService.deleteProfile("moc-mien-florist", "0912345678")
    ).rejects.toSatisfy((err: unknown) => {
      return (
        err instanceof CustomerProfileApiError &&
        err.status === 403 &&
        err.message.includes("Cross-tenant access forbidden")
      );
    });
  });
});
