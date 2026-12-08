import { afterEach, describe, expect, it, vi } from "vitest";
import { sendApiChatMessage, ChatStreamStatus } from "./apiChatClient";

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
  afterEach(() => {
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

  it("rejects when stream emits an error event", async () => {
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

    await expect(
      sendApiChatMessage({ workspace_id: "moc-mien-florist", session_id: "s-3", message: "Hi" })
    ).rejects.toThrow("Backend error");
  });
});
