import { afterEach, describe, expect, it, vi } from "vitest";
import { ENV } from "@/config/env";
import { PortalApiError, portalConfigService } from "./portalConfigService";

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

describe("portalConfigService.getReadiness", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("fetches /health/ready with cache: no-store and parses ReadinessResponse JSON", async () => {
    const payload = {
      status: "ok",
      version: "1.2.3",
      timestamp: "2026-12-25T08:00:00Z",
      telemetry: {
        enabled: true,
        auth_verified: true,
        error_count: 0,
        last_error: null,
      },
    };
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(JSON.stringify(payload), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      })
    );

    const result = await portalConfigService.getReadiness();

    expect(fetchSpy).toHaveBeenCalledTimes(1);
    const [url, init] = fetchSpy.mock.calls[0];
    expect(url).toBe(`${ENV.API_BASE_URL}/health/ready`);
    expect(init).toEqual({ cache: "no-store" });
    expect(result).toEqual(payload);
  });

  it("throws PortalApiError with parsed message and status on non-OK HTTP responses", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(JSON.stringify({ detail: "Service unavailable" }), {
        status: 503,
        headers: { "Content-Type": "application/json" },
      })
    );

    await expect(portalConfigService.getReadiness()).rejects.toSatisfy((err: unknown) => {
      return (
        err instanceof PortalApiError &&
        err.status === 503 &&
        err.message.includes("Service unavailable")
      );
    });
  });
});
