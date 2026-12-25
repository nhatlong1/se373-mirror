import { afterEach, describe, expect, it, vi } from "vitest";
import { AUTH_TOKEN_STORAGE_KEY } from "./apiClient";
import { PortalApiError, portalConfigService } from "./portalConfigService";

describe("portalConfigService.listTraces", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    localStorage.clear();
  });

  it("omits query string when no params are provided", async () => {
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(JSON.stringify({ workspace_id: "ws-1", total: 0, runs: [] }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      })
    );

    await portalConfigService.listTraces("ws-1");

    expect(fetchSpy).toHaveBeenCalledTimes(1);
    const [url] = fetchSpy.mock.calls[0];
    expect(String(url)).toMatch(/\/api\/v1\/portal\/traces$/);
  });

  it("serializes conversation_id, use_case, q, and limit query parameters", async () => {
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(JSON.stringify({ workspace_id: "ws-1", total: 0, runs: [] }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      })
    );

    await portalConfigService.listTraces("ws-1", {
      conversationId: "conv-42",
      useCase: "UC-03",
      q: "đơn hàng",
      limit: 1000,
    });

    expect(fetchSpy).toHaveBeenCalledTimes(1);
    const [url] = fetchSpy.mock.calls[0];
    const parsed = new URL(String(url), "http://localhost");
    expect(parsed.pathname).toBe("/api/v1/portal/traces");
    expect(parsed.searchParams.get("conversation_id")).toBe("conv-42");
    expect(parsed.searchParams.get("use_case")).toBe("UC-03");
    expect(parsed.searchParams.get("q")).toBe("đơn hàng");
    expect(parsed.searchParams.get("limit")).toBe("1000");
  });
});

describe("portalConfigService.exportTraces", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    localStorage.clear();
  });

  it("attaches auth headers, cache no-store, and omits empty query params", async () => {
    localStorage.setItem(AUTH_TOKEN_STORAGE_KEY, "owner-jwt-token");
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response('{"run_id":"run-1"}\n', {
        status: 200,
        headers: {
          "Content-Type": "application/x-ndjson",
          "Content-Disposition": 'attachment; filename="custom-export.jsonl"',
        },
      })
    );

    const result = await portalConfigService.exportTraces("ws-1");

    expect(fetchSpy).toHaveBeenCalledTimes(1);
    const [url, init] = fetchSpy.mock.calls[0];
    expect(String(url)).toMatch(/\/api\/v1\/portal\/traces\/export$/);
    expect(init?.method).toBe("GET");
    expect(init?.cache).toBe("no-store");
    expect(init?.headers).toEqual({
      "X-Workspace-ID": "ws-1",
      Authorization: "Bearer owner-jwt-token",
    });
    expect(result.filename).toBe("custom-export.jsonl");
    expect(result.blob.type).toBe("application/x-ndjson");
    expect(await result.blob.text()).toBe('{"run_id":"run-1"}\n');
  });

  it("serializes since, until, and limit (including limit=0) and falls back to workspace filename", async () => {
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response('{"run_id":"run-2"}\n', {
        status: 200,
        headers: { "Content-Type": "application/x-ndjson" },
      })
    );

    const result = await portalConfigService.exportTraces("moc-mien-florist", {
      since: "2026-01-12T00:00:00.000Z",
      until: "2026-01-13T23:59:59.999Z",
      limit: 0,
    });

    const [url] = fetchSpy.mock.calls[0];
    const parsed = new URL(String(url), "http://localhost");
    expect(parsed.pathname).toBe("/api/v1/portal/traces/export");
    expect(parsed.searchParams.get("since")).toBe("2026-01-12T00:00:00.000Z");
    expect(parsed.searchParams.get("until")).toBe("2026-01-13T23:59:59.999Z");
    expect(parsed.searchParams.get("limit")).toBe("0");
    expect(result.filename).toBe("moc-mien-florist-traces.jsonl");
  });

  it("throws PortalApiError with parsed detail or Vietnamese fallback on non-OK response", async () => {
    vi.spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ detail: "Quá nhiều yêu cầu xuất dữ liệu" }), {
          status: 429,
          headers: { "Content-Type": "application/json" },
        })
      )
      .mockResolvedValueOnce(new Response("Unauthorized", { status: 401 }));

    await expect(portalConfigService.exportTraces("ws-1")).rejects.toMatchObject({
      name: "PortalApiError",
      status: 429,
      message: "Quá nhiều yêu cầu xuất dữ liệu",
    });

    try {
      await portalConfigService.exportTraces("ws-1");
      expect.unreachable("Expected exportTraces to reject on 401");
    } catch (err) {
      expect(err).toBeInstanceOf(PortalApiError);
      expect((err as PortalApiError).status).toBe(401);
      expect((err as PortalApiError).message).toBe("Xuất file trace thất bại (401)");
    }
  });
});
