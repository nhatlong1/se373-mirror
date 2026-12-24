import { afterEach, describe, expect, it, vi } from "vitest";
import { NextRequest } from "next/server";
import { proxy } from "./proxy";

describe("Next.js widget CSP proxy", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("emits CSP frame-ancestors for validated allowed_domains on legitimate /widget requests", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          workspace_id: "test-tenant",
          public_key: "pk_test_verify_key",
          allowed: true,
          allowed_domains: ["allowed.example.com"],
          profile: {},
        }),
        { status: 200, headers: { "Content-Type": "application/json" } }
      )
    );

    const request = new NextRequest(
      "http://127.0.0.1:3000/widget?workspace_id=test-tenant&public_key=pk_test_verify_key&host_domain=allowed.example.com",
      {
        headers: {
          referer: "https://allowed.example.com/embed",
        },
      }
    );

    const response = await proxy(request);

    expect(response.headers.get("content-security-policy")).toBe(
      "frame-ancestors 'self' https://allowed.example.com https://*.allowed.example.com"
    );
    expect(response.headers.get("x-frame-options")).toBeNull();
  });

  it("rejects spoofed host_domain when Referer is untrusted and emits frame-ancestors 'none'", async () => {
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          error: { detail: "Tên miền 'untrusted.example' không nằm trong danh sách được phép nhúng" },
        }),
        { status: 403, headers: { "Content-Type": "application/json" } }
      )
    );

    const request = new NextRequest(
      "http://127.0.0.1:3000/widget?workspace_id=test-tenant&public_key=pk_test_verify_key&host_domain=allowed.example.com",
      {
        headers: {
          referer: "https://untrusted.example/embed",
        },
      }
    );

    const response = await proxy(request);

    expect(fetchSpy).toHaveBeenCalledTimes(1);
    const calledUrl = String(fetchSpy.mock.calls[0][0]);
    expect(calledUrl).toContain("domain=untrusted.example");
    expect(response.headers.get("content-security-policy")).toBe("frame-ancestors 'none'");
    expect(response.headers.get("x-frame-options")).toBe("DENY");
  });

  it("still enforces CSP frame-ancestors from server allowlist when Referer is omitted", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          workspace_id: "test-tenant",
          public_key: "pk_test_verify_key",
          allowed: true,
          allowed_domains: ["allowed.example.com"],
          profile: {},
        }),
        { status: 200, headers: { "Content-Type": "application/json" } }
      )
    );

    const request = new NextRequest(
      "http://127.0.0.1:3000/widget?workspace_id=test-tenant&public_key=pk_test_verify_key&host_domain=allowed.example.com"
    );

    const response = await proxy(request);

    expect(response.headers.get("content-security-policy")).toBe(
      "frame-ancestors 'self' https://allowed.example.com https://*.allowed.example.com"
    );
  });

  it("fails closed with frame-ancestors 'none' when host_domain and Referer/Origin are all missing", async () => {
    const fetchSpy = vi.spyOn(globalThis, "fetch");
    const request = new NextRequest(
      "http://127.0.0.1:3000/widget?workspace_id=test-tenant&public_key=pk_test_verify_key"
    );

    const response = await proxy(request);

    expect(fetchSpy).not.toHaveBeenCalled();
    expect(response.headers.get("content-security-policy")).toBe("frame-ancestors 'none'");
    expect(response.headers.get("x-frame-options")).toBe("DENY");
  });
});
