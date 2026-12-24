import { afterEach, describe, expect, it } from "vitest";
import {
  AUTH_TOKEN_STORAGE_KEY,
  buildAuthHeaders,
  parseApiError,
} from "./apiClient";
import { parseApiError as authServiceParseApiError } from "./authService";

function jsonResponse(body: unknown, status = 400): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

describe("buildAuthHeaders", () => {
  afterEach(() => {
    localStorage.clear();
  });

  it("omits Authorization and Content-Type when token is missing and json is not set", () => {
    const headers = buildAuthHeaders("ws-demo");
    expect(headers).toEqual({
      "X-Workspace-ID": "ws-demo",
    });
    expect(headers["Authorization"]).toBeUndefined();
    expect(headers["Content-Type"]).toBeUndefined();
  });

  it("attaches Bearer Authorization when token is stored in localStorage", () => {
    localStorage.setItem(AUTH_TOKEN_STORAGE_KEY, "secret-token-42");

    const headers = buildAuthHeaders("ws-demo");
    expect(headers).toEqual({
      "X-Workspace-ID": "ws-demo",
      Authorization: "Bearer secret-token-42",
    });
  });

  it("attaches Content-Type: application/json only when json is true", () => {
    localStorage.setItem(AUTH_TOKEN_STORAGE_KEY, "tok-1");

    expect(buildAuthHeaders("ws-demo", { json: true })).toEqual({
      "X-Workspace-ID": "ws-demo",
      "Content-Type": "application/json",
      Authorization: "Bearer tok-1",
    });

    expect(buildAuthHeaders("ws-demo", { json: false })["Content-Type"]).toBeUndefined();
  });

  it("merges extra headers alongside workspace and auth headers", () => {
    localStorage.setItem(AUTH_TOKEN_STORAGE_KEY, "tok-sse");

    const headers = buildAuthHeaders("ws-kb", {
      extraHeaders: {
        Accept: "text/event-stream",
        "X-Request-ID": "req-99",
      },
    });
    expect(headers).toEqual({
      "X-Workspace-ID": "ws-kb",
      Accept: "text/event-stream",
      "X-Request-ID": "req-99",
      Authorization: "Bearer tok-sse",
    });
  });

  it("supports a custom getToken reader", () => {
    localStorage.setItem(AUTH_TOKEN_STORAGE_KEY, "ignored-storage-token");

    const withCustom = buildAuthHeaders("ws-custom", {
      getToken: () => "custom-token",
    });
    expect(withCustom.Authorization).toBe("Bearer custom-token");

    const withNull = buildAuthHeaders("ws-custom", {
      getToken: () => null,
    });
    expect(withNull.Authorization).toBeUndefined();
  });
});

describe("parseApiError", () => {
  it("is re-exported from authService for backward compatibility", () => {
    expect(authServiceParseApiError).toBe(parseApiError);
  });

  it("parses RFC 9457 error.invalid_params and strips 'Value error, ' prefix", async () => {
    const res = jsonResponse(
      {
        error: {
          detail: "Validation failed",
          invalid_params: [
            { name: "body.email", reason: "Value error, Invalid email format" },
            { name: "body.password", reason: "Must be at least 8 characters" },
          ],
        },
      },
      422
    );

    await expect(parseApiError(res, "Request failed")).resolves.toBe(
      "Invalid email format; Must be at least 8 characters"
    );
  });

  it("supports includeFieldName and custom separator for portal validation formatting", async () => {
    const res = jsonResponse(
      {
        error: {
          invalid_params: [
            { name: "body.hotline", reason: "Value error, Invalid phone number" },
            { name: "body", reason: "Value error, At least one field is required" },
            { name: "greeting", reason: "Too long" },
          ],
        },
      },
      422
    );

    await expect(
      parseApiError(res, "Save failed", {
        includeFieldName: true,
        separator: " · ",
      })
    ).resolves.toBe(
      "hotline: Invalid phone number · At least one field is required · greeting: Too long"
    );
  });

  it("parses error.detail string", async () => {
    const res = jsonResponse({ error: { detail: "Truy cập bị từ chối" } }, 403);
    await expect(parseApiError(res, "Forbidden")).resolves.toBe("Truy cập bị từ chối");
  });

  it("parses detail.message object", async () => {
    const res = jsonResponse(
      { detail: { code: "INVALID_TRANSITION", message: "Cannot reopen closed ticket" } },
      409
    );
    await expect(parseApiError(res, "Transition failed")).resolves.toBe(
      "Cannot reopen closed ticket"
    );
  });

  it("parses top-level string detail", async () => {
    const res = jsonResponse({ detail: "Ticket not found" }, 404);
    await expect(parseApiError(res, "Not found")).resolves.toBe("Ticket not found");
  });

  it("stringifies non-string detail without a message property", async () => {
    const detail = { code: "CONFLICT", allowed: ["resolved", "closed"] };
    const res = jsonResponse({ detail }, 409);
    await expect(parseApiError(res, "Conflict")).resolves.toBe(JSON.stringify(detail));
  });

  it("falls back to status text on non-JSON responses", async () => {
    const res = new Response("<html>502 Bad Gateway</html>", {
      status: 502,
      headers: { "Content-Type": "text/html" },
    });
    await expect(parseApiError(res, "Server error")).resolves.toBe("Server error (502)");
  });

  it("falls back to status text when JSON payload has no usable error fields", async () => {
    const res = jsonResponse({ error: { detail: "   " } }, 500);
    await expect(parseApiError(res, "Internal error")).resolves.toBe(
      "Internal error (500)"
    );
  });
});
