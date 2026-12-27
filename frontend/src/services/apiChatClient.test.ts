import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { CHAT_CONSTANTS } from "@/config/constants";
import type { ChatStreamPart, ChatStreamStatus } from "./apiChatClient";

type ApiChatClientModule = typeof import("./apiChatClient");

let WIDGET_SESSION_HEADER: ApiChatClientModule["WIDGET_SESSION_HEADER"];
let createSupportTicketApi: ApiChatClientModule["createSupportTicketApi"];
let fetchApiChatUpdates: ApiChatClientModule["fetchApiChatUpdates"];
let fetchTicketNotifications: ApiChatClientModule["fetchTicketNotifications"];
let fetchWidgetConfig: ApiChatClientModule["fetchWidgetConfig"];
let getWidgetSession: ApiChatClientModule["getWidgetSession"];
let sendApiChatMessage: ApiChatClientModule["sendApiChatMessage"];
let setWidgetSession: ApiChatClientModule["setWidgetSession"];
let subscribeApiChatEvents: ApiChatClientModule["subscribeApiChatEvents"];

async function resetApiChatClient(): Promise<void> {
  vi.resetModules();
  window.localStorage.clear();
  ({
    WIDGET_SESSION_HEADER,
    createSupportTicketApi,
    fetchApiChatUpdates,
    fetchTicketNotifications,
    fetchWidgetConfig,
    getWidgetSession,
    sendApiChatMessage,
    setWidgetSession,
    subscribeApiChatEvents,
  } = await import("./apiChatClient"));
}

function makeSseStream(chunks: string[]): ReadableStream<Uint8Array> {
  const encoder = new TextEncoder();
  return new ReadableStream({
    start(controller) {
      for (const chunk of chunks) {
        controller.enqueue(encoder.encode(chunk));
      }
      controller.close();
    },
  });
}

describe("sendApiChatMessage (SSE streaming)", () => {
  beforeEach(async () => {
    await resetApiChatClient();
  });

  afterEach(() => {
    window.localStorage.clear();
    vi.resetModules();
    vi.restoreAllMocks();
  });

  it("emits status updates and resolves on done event across chunk boundaries", async () => {
    const sseChunks = [
      'event: status\ndata: {"stage":"classify","message":"Đang phân tích yêu cầu của bạn"}\n\n: keep-alive\n\nevent: stat',
      'us\ndata: {"stage":"uc02","message":"Đang tra cứu tài liệu và chính sách"}\n\n',
      'event: done\ndata: {"reply":"Mở cửa 07:00-21:00","timestamp":"2026-12-07T00:00:00Z","run_id":"run-1","tool_calls_count":0,"handler":"uc02"}\n\n',
    ];

    const fetchMock = vi.fn().mockResolvedValue(
      new Response(makeSseStream(sseChunks), {
        status: 200,
        headers: { "Content-Type": "text/event-stream" },
      })
    );
    vi.stubGlobal("fetch", fetchMock);

    const statuses: ChatStreamStatus[] = [];
    const result = await sendApiChatMessage(
      { workspace_id: "moc-mien-florist", session_id: "s-1", message: "Giờ mở cửa?" },
      undefined,
      (s) => statuses.push(s)
    );

    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(String(fetchMock.mock.calls[0][0])).toContain("/api/chat/message/stream");
    expect(statuses).toEqual([
      { stage: "classify", message: "Đang phân tích yêu cầu của bạn" },
      { stage: "uc02", message: "Đang tra cứu tài liệu và chính sách" },
    ]);
    expect(result.reply).toBe("Mở cửa 07:00-21:00");
  });

  it("parses SSE part events across chunk boundaries and invokes onPartial before done", async () => {
    const sseChunks = [
      'event: status\ndata: {"stage":"uc02","message":"Đang tra cứu tài liệu"}\n\n',
      'event: pa',
      'rt\ndata: {"index":0,"handler":"uc02","text":"Tiệm có hoa tulip vàng ạ.","citations":[{"index":1,"doc_id":"san-pham.md","title":"Danh mục hoa"}]}\n\n',
      'event: part\ndata: {"index":1,"handler":"uc03","text":"Đơn MM10002 đang giao ạ.","citations":[]}\n\n',
      'event: done\ndata: {"reply":"Tiệm có hoa tulip vàng ạ.\\n\\nĐơn MM10002 đang giao ạ.","timestamp":"2026-12-07T00:00:00Z","run_id":"run-part-1","handler":"uc03","citations":[{"index":1,"doc_id":"san-pham.md","title":"Danh mục hoa"}]}\n\n',
    ];

    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        new Response(makeSseStream(sseChunks), {
          status: 200,
          headers: { "Content-Type": "text/event-stream" },
        })
      )
    );

    const parts: ChatStreamPart[] = [];
    const result = await sendApiChatMessage(
      { workspace_id: "moc-mien-florist", session_id: "s-part", message: "Hỏi giá và đơn" },
      undefined,
      undefined,
      (p) => parts.push(p)
    );

    expect(parts).toEqual([
      {
        index: 0,
        handler: "uc02",
        text: "Tiệm có hoa tulip vàng ạ.",
        citations: [{ index: 1, doc_id: "san-pham.md", title: "Danh mục hoa" }],
      },
      {
        index: 1,
        handler: "uc03",
        text: "Đơn MM10002 đang giao ạ.",
        citations: [],
      },
    ]);
    expect(result.reply).toBe("Tiệm có hoa tulip vàng ạ.\n\nĐơn MM10002 đang giao ạ.");
  });

  it("falls back to /api/chat/message when stream endpoint returns 404", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(new Response("Not Found", { status: 404 }))
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            reply: "Fallback OK",
            timestamp: "2026-12-07T00:00:00Z",
            run_id: "run-2",
          }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        )
      );
    vi.stubGlobal("fetch", fetchMock);

    const result = await sendApiChatMessage({
      workspace_id: "moc-mien-florist",
      session_id: "s-2",
      message: "Hi",
    });

    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(String(fetchMock.mock.calls[1][0])).toContain("/api/chat/message");
    expect(result.reply).toBe("Fallback OK");
  });

  it("rejects when stream emits an error event without status_code and omits err.status", async () => {
    const sseChunks = ['event: error\ndata: {"detail":"Backend error"}\n\n'];
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        new Response(makeSseStream(sseChunks), {
          status: 200,
          headers: { "Content-Type": "text/event-stream" },
        })
      )
    );

    let caught: (Error & { status?: number }) | undefined;
    try {
      await sendApiChatMessage({ workspace_id: "moc-mien-florist", session_id: "s-3", message: "Hi" });
    } catch (err) {
      caught = err as Error & { status?: number };
    }
    expect(caught).toBeInstanceOf(Error);
    expect(caught?.message).toBe("Backend error");
    expect(caught?.status).toBeUndefined();
  });

  it("attaches err.status when SSE error frame includes a finite numeric status_code", async () => {
    const sseChunks = [
      'event: error\ndata: {"detail":"Bạn gửi tin nhắn quá nhanh.","status_code":429}\n\n',
    ];
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        new Response(makeSseStream(sseChunks), {
          status: 200,
          headers: { "Content-Type": "text/event-stream" },
        })
      )
    );

    let caught: (Error & { status?: number }) | undefined;
    try {
      await sendApiChatMessage({ workspace_id: "moc-mien-florist", session_id: "s-429", message: "Hi" });
    } catch (err) {
      caught = err as Error & { status?: number };
    }
    expect(caught).toBeInstanceOf(Error);
    expect(caught?.message).toBe("Bạn gửi tin nhắn quá nhanh.");
    expect(caught?.status).toBe(429);
  });

  it("omits err.status when SSE error frame has a non-numeric status_code", async () => {
    const sseChunks = [
      'event: error\ndata: {"detail":"Invalid input","status_code":"422"}\n\n',
    ];
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        new Response(makeSseStream(sseChunks), {
          status: 200,
          headers: { "Content-Type": "text/event-stream" },
        })
      )
    );

    let caught: (Error & { status?: number }) | undefined;
    try {
      await sendApiChatMessage({ workspace_id: "moc-mien-florist", session_id: "s-str", message: "Hi" });
    } catch (err) {
      caught = err as Error & { status?: number };
    }
    expect(caught).toBeInstanceOf(Error);
    expect(caught?.message).toBe("Invalid input");
    expect(caught?.status).toBeUndefined();
  });

  it("aborts stalled requests after 60 seconds (CHAT_CONSTANTS.API_TIMEOUT_MS)", async () => {
    expect(CHAT_CONSTANTS.API_TIMEOUT_MS).toBe(60000);
    vi.useFakeTimers();
    try {
      const fetchMock = vi.fn().mockImplementation(
        (_url: string, init?: RequestInit) =>
          new Promise<Response>((_resolve, reject) => {
            init?.signal?.addEventListener("abort", () => {
              const err = new Error("Aborted");
              err.name = "AbortError";
              reject(err);
            });
          })
      );
      vi.stubGlobal("fetch", fetchMock);

      const promise = sendApiChatMessage({
        workspace_id: "moc-mien-florist",
        session_id: "s-timeout",
        message: "Stalled request",
      });
      // Attach rejection handler before advancing timers to avoid unhandled rejection warnings
      const assertion = expect(promise).rejects.toThrow("Chat API timeout: quá 60 giây chưa có phản hồi");
      await vi.advanceTimersByTimeAsync(60000);
      await assertion;
    } finally {
      vi.useRealTimers();
    }
  });
});

describe("widget session token storage and 401 re-bootstrap", () => {
  beforeEach(async () => {
    await resetApiChatClient();
  });

  afterEach(() => {
    window.localStorage.clear();
    vi.resetModules();
    vi.restoreAllMocks();
  });

  it("stores issued token from fetchWidgetConfig and attaches it to operational requests", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            workspace_id: "moc-mien-florist",
            public_key: "pk_live_moc_mien_florist_98f12",
            allowed: true,
            allowed_domains: ["localhost"],
            session_id: "wsess-server-001",
            session_token: "tok.sig1",
            session_expires_at: "2026-12-24T00:00:00Z",
          }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        )
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ updates: [] }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        })
      );
    vi.stubGlobal("fetch", fetchMock);

    await fetchWidgetConfig("moc-mien-florist", "pk_live_moc_mien_florist_98f12", "localhost");
    expect(getWidgetSession("moc-mien-florist")?.token).toBe("tok.sig1");

    await fetchApiChatUpdates("moc-mien-florist", "wsess-server-001");
    const updateInit = fetchMock.mock.calls[1][1] as RequestInit;
    expect((updateInit.headers as Record<string, string>)[WIDGET_SESSION_HEADER]).toBe("tok.sig1");
  });

  it("transparently re-bootstraps once on HTTP 401 across chat, notifications, and tickets", async () => {
    setWidgetSession({
      workspaceId: "moc-mien-florist",
      sessionId: "wsess-old",
      token: "expired.sig",
    });

    const sseDone = [
      'event: done\ndata: {"reply":"Refreshed OK","timestamp":"2026-12-07T00:00:00Z","run_id":"run-r1"}\n\n',
    ];
    const fetchMock = vi
      .fn()
      // 1. Initial stream call -> 401
      .mockResolvedValueOnce(new Response(JSON.stringify({ detail: "Expired" }), { status: 401 }))
      // 2. Re-bootstrap /widget-config -> 200 with fresh token
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            workspace_id: "moc-mien-florist",
            public_key: "pk_live_moc_mien_florist_98f12",
            allowed: true,
            allowed_domains: ["localhost"],
            session_id: "wsess-old",
            session_token: "fresh.sig",
            session_expires_at: "2026-12-24T01:00:00Z",
          }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        )
      )
      // 3. Retried stream call -> 200
      .mockResolvedValueOnce(
        new Response(makeSseStream(sseDone), {
          status: 200,
          headers: { "Content-Type": "text/event-stream" },
        })
      )
      // 4. Notifications call -> 200 with fresh token
      .mockResolvedValueOnce(
        new Response(JSON.stringify([{ notification_id: "n1", ticket_id: "TK1", text: "Updated", created_at: "2026-12-07T00:00:00Z" }]), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        })
      )
      // 5. Ticket call -> 201 with fresh token
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({ ticket_id: "TK2", message: "Created", status: "open", created_at: "2026-12-07T00:00:00Z" }),
          { status: 201, headers: { "Content-Type": "application/json" } }
        )
      );
    vi.stubGlobal("fetch", fetchMock);

    const res = await sendApiChatMessage({
      workspace_id: "moc-mien-florist",
      session_id: "wsess-old",
      message: "Hello",
    });
    expect(res.reply).toBe("Refreshed OK");
    expect(String(fetchMock.mock.calls[1][0])).toContain("/api/chat/widget-config");
    const retryHeaders = (fetchMock.mock.calls[2][1] as RequestInit).headers as Record<string, string>;
    expect(retryHeaders[WIDGET_SESSION_HEADER]).toBe("fresh.sig");

    const notes = await fetchTicketNotifications("moc-mien-florist", "wsess-old");
    expect(notes).toHaveLength(1);
    expect(
      ((fetchMock.mock.calls[3][1] as RequestInit).headers as Record<string, string>)[WIDGET_SESSION_HEADER]
    ).toBe("fresh.sig");

    const ticket = await createSupportTicketApi({
      workspace_id: "moc-mien-florist",
      session_id: "wsess-old",
      phone: "0912345678",
      summary: "Need help",
    });
    expect(ticket.ticket_id).toBe("TK2");
    expect(
      ((fetchMock.mock.calls[4][1] as RequestInit).headers as Record<string, string>)[WIDGET_SESSION_HEADER]
    ).toBe("fresh.sig");
  });

  it("subscribeApiChatEvents performs one 401 refresh and surfaces numeric HTTP status if auth still fails", async () => {
    setWidgetSession({
      workspaceId: "moc-mien-florist",
      sessionId: "wsess-expired",
      token: "expired.sig",
    });

    const fetchMock = vi
      .fn()
      // 1. Initial SSE attempt -> 401
      .mockResolvedValueOnce(new Response("Unauthorized", { status: 401, statusText: "Unauthorized" }))
      // 2. Single bootstrapWidgetSession refresh -> returns new token
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            session_id: "wsess-refreshed",
            session_token: "refreshed.sig",
            expires_at: "2026-12-08T00:00:00Z",
          }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        )
      )
      // 3. Retry SSE attempt -> still 401
      .mockResolvedValueOnce(new Response("Unauthorized", { status: 401, statusText: "Unauthorized" }));
    vi.stubGlobal("fetch", fetchMock);

    const onError = vi.fn();
    await subscribeApiChatEvents("moc-mien-florist", "wsess-expired", vi.fn(), { onError });

    expect(fetchMock).toHaveBeenCalledTimes(3);
    expect(String(fetchMock.mock.calls[1][0])).toContain("/api/chat/widget-config");
    expect(onError).toHaveBeenCalledTimes(1);
    const err = onError.mock.calls[0][0] as { status?: number };
    expect(err).toBeInstanceOf(Error);
    expect(err.status).toBe(401);
  });

  it("subscribeApiChatEvents surfaces HTTP 403 status without triggering a 401 refresh", async () => {
    setWidgetSession({
      workspaceId: "moc-mien-florist",
      sessionId: "wsess-forbidden",
      token: "tok.sig",
    });

    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(new Response("Forbidden", { status: 403, statusText: "Forbidden" }));
    vi.stubGlobal("fetch", fetchMock);

    const onError = vi.fn();
    await subscribeApiChatEvents("moc-mien-florist", "wsess-forbidden", vi.fn(), { onError });

    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(onError).toHaveBeenCalledTimes(1);
    const err = onError.mock.calls[0][0] as { status?: number };
    expect(err).toBeInstanceOf(Error);
    expect(err.status).toBe(403);
  });
});
