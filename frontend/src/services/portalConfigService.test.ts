import { afterEach, describe, expect, it, vi } from "vitest";
import { portalConfigService } from "./portalConfigService";

describe("portalConfigService.listTraces", () => {
  afterEach(() => {
    vi.restoreAllMocks();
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
