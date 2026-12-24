import { afterEach, describe, expect, it, vi } from "vitest";
import {
  buildFrameAncestorsCsp,
  cleanHostDomain,
  extractHostFromHeader,
  resolveEffectiveHostDomain,
  sanitizeDomainForCsp,
  validateWidgetSecurity,
} from "./widgetSecurity";

describe("widgetSecurity helpers", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("extracts normalized hostnames from Origin and Referer headers", () => {
    expect(extractHostFromHeader("https://Allowed.Example.COM/embed?a=1")).toBe("allowed.example.com");
    expect(extractHostFromHeader("http://localhost:5500/moc-mien/")).toBe("localhost");
    expect(extractHostFromHeader("http://127.0.0.1:8080/test")).toBe("127.0.0.1");
    expect(extractHostFromHeader("null")).toBeNull();
    expect(extractHostFromHeader("javascript:alert(1)")).toBeNull();
    expect(extractHostFromHeader("not-a-url")).toBeNull();
    expect(extractHostFromHeader(undefined)).toBeNull();
  });

  it("prefers Origin then Referer over caller-supplied host_domain and never defaults to localhost", () => {
    expect(
      resolveEffectiveHostDomain({
        origin: "https://origin.example.com",
        referer: "https://referer.example.com/page",
        hostDomain: "allowed.example.com",
      })
    ).toBe("origin.example.com");

    expect(
      resolveEffectiveHostDomain({
        origin: null,
        referer: "https://untrusted.example/embed",
        hostDomain: "allowed.example.com",
      })
    ).toBe("untrusted.example");

    expect(
      resolveEffectiveHostDomain({
        origin: null,
        referer: null,
        hostDomain: "https://Allowed.Example.com:443/path",
      })
    ).toBe("allowed.example.com");

    expect(
      resolveEffectiveHostDomain({
        origin: null,
        referer: null,
        hostDomain: "",
      })
    ).toBe("");
  });

  it("sanitizes domains for CSP and rejects header injection payloads", () => {
    expect(sanitizeDomainForCsp("allowed.example.com")).toBe("allowed.example.com");
    expect(sanitizeDomainForCsp("https://Shop.MocMien.VN/home")).toBe("shop.mocmien.vn");
    expect(sanitizeDomainForCsp("localhost")).toBe("localhost");
    expect(sanitizeDomainForCsp("127.0.0.1")).toBe("127.0.0.1");

    // Injection and malformed entries must be rejected completely
    expect(sanitizeDomainForCsp("allowed.example.com; script-src 'unsafe-inline'")).toBeNull();
    expect(sanitizeDomainForCsp("allowed.example.com\r\nX-Injected: 1")).toBeNull();
    expect(sanitizeDomainForCsp("*.example.com")).toBeNull();
    expect(sanitizeDomainForCsp("bad domain.com")).toBeNull();
    expect(sanitizeDomainForCsp("-bad.example.com")).toBeNull();
    expect(sanitizeDomainForCsp("")).toBeNull();
  });

  it("builds strict CSP frame-ancestors directives and only allows localhost/127.0.0.1 when explicitly allowlisted", () => {
    expect(buildFrameAncestorsCsp(["allowed.example.com"])).toBe(
      "frame-ancestors 'self' https://allowed.example.com https://*.allowed.example.com"
    );

    expect(buildFrameAncestorsCsp(["localhost", "127.0.0.1", "mocmien.vn"])).toBe(
      "frame-ancestors 'self' http://localhost:* https://localhost:* http://127.0.0.1:* https://127.0.0.1:* https://mocmien.vn https://*.mocmien.vn"
    );

    // Malicious entries are stripped while valid domains remain
    expect(
      buildFrameAncestorsCsp([
        "allowed.example.com",
        "evil.com; object-src *",
        "evil.com\nX-Test: 1",
      ])
    ).toBe("frame-ancestors 'self' https://allowed.example.com https://*.allowed.example.com");

    // Empty or all-invalid lists fail closed
    expect(buildFrameAncestorsCsp([])).toBe("frame-ancestors 'none'");
    expect(buildFrameAncestorsCsp(["not valid;"])).toBe("frame-ancestors 'none'");
  });

  it("cleans host domains safely without defaulting empty strings", () => {
    expect(cleanHostDomain("https://MocMien.vn:8080/shop")).toBe("mocmien.vn");
    expect(cleanHostDomain("ftp://mocmien.vn")).toBe("");
    expect(cleanHostDomain("   ")).toBe("");
  });

  it("fails closed in validateWidgetSecurity when host_domain is empty without calling backend", async () => {
    const fetchSpy = vi.spyOn(globalThis, "fetch");
    const result = await validateWidgetSecurity("test-tenant", "pk_test_verify_key", "");

    expect(result.allowed).toBe(false);
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it("returns validated allowedDomains from backend /api/chat/widget-config", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          workspace_id: "test-tenant",
          public_key: "pk_test_verify_key",
          allowed: true,
          allowed_domains: ["allowed.example.com"],
          profile: { brand_name: "Test Tenant" },
        }),
        { status: 200, headers: { "Content-Type": "application/json" } }
      )
    );

    const result = await validateWidgetSecurity("test-tenant", "pk_test_verify_key", "allowed.example.com");

    expect(result.allowed).toBe(true);
    expect(result.allowedDomains).toEqual(["allowed.example.com"]);
    expect(result.profile).toEqual({ brand_name: "Test Tenant" });
  });
});
