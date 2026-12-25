import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { SseHttpError } from "@/utils/managedSse";
import {
  ParsedSseFrame,
  extractSseDataPayloads,
  extractSseFrames,
  readSseStream,
  subscribeSseStream,
} from "./sseClient";

function makeStream(chunks: (string | Uint8Array)[]): ReadableStream<Uint8Array> {
  const encoder = new TextEncoder();
  return new ReadableStream<Uint8Array>({
    start(controller) {
      for (const chunk of chunks) {
        controller.enqueue(typeof chunk === "string" ? encoder.encode(chunk) : chunk);
      }
      controller.close();
    },
  });
}

describe("sseClient", () => {
  const originalFetch = global.fetch;

  beforeEach(() => {
    vi.restoreAllMocks();
  });

  afterEach(() => {
    global.fetch = originalFetch;
  });

  describe("extractSseFrames & extractSseDataPayloads", () => {
    it("parses named and default events, multi-line data, CRLF, comments, and trailing remainder", () => {
      const raw = [
        ": keepalive",
        "",
        "event: status",
        'data: {"stage":"search"}',
        "",
        "data: line 1",
        "data:line 2",
        "",
        'event: done\r\ndata: {"reply":"ok"}\r\n\r\ndata: {"partial"',
      ].join("\n");

      const { frames, remainder } = extractSseFrames(raw);
      expect(frames).toEqual([
        { event: "status", data: '{"stage":"search"}' },
        { event: "message", data: "line 1\nline 2" },
        { event: "done", data: '{"reply":"ok"}' },
      ]);
      expect(remainder).toBe('data: {"partial"');

      const { payloads, remainder: payloadRemainder } = extractSseDataPayloads(raw);
      expect(payloads).toEqual([
        '{"stage":"search"}',
        "line 1\nline 2",
        '{"reply":"ok"}',
      ]);
      expect(payloadRemainder).toBe('data: {"partial"');
    });

    it("falls back to 'message' when event: line is empty and skips comment-only blocks", () => {
      const raw = ": heartbeat\n\nevent:   \ndata: hello\n\n";
      const { frames, remainder } = extractSseFrames(raw);
      expect(frames).toEqual([{ event: "message", data: "hello" }]);
      expect(remainder).toBe("");
    });
  });

  describe("readSseStream", () => {
    it("decodes chunked UTF-8 bytes across boundaries without dropping multi-byte characters", async () => {
      const fullBytes = new TextEncoder().encode(
        'event: status\ndata: {"message":"Xin chào 💐"}\n\n'
      );
      // Split right inside a multi-byte UTF-8 character
      const splitIndex = fullBytes.length - 7;
      const body = makeStream([
        fullBytes.slice(0, splitIndex),
        fullBytes.slice(splitIndex),
      ]);

      const received: ParsedSseFrame[] = [];
      await readSseStream(body, (frame) => received.push(frame));

      expect(received).toEqual([
        { event: "status", data: '{"message":"Xin chào 💐"}' },
      ]);
    });

    it("flushes trailing partial frame only when flushTrailing is true", async () => {
      const chunks = ['event: done\ndata: {"reply":"final"}'];

      const withoutFlush: ParsedSseFrame[] = [];
      await readSseStream(makeStream(chunks), (f) => withoutFlush.push(f));
      expect(withoutFlush).toEqual([]);

      const withFlush: ParsedSseFrame[] = [];
      await readSseStream(makeStream(chunks), (f) => withFlush.push(f), {
        flushTrailing: true,
      });
      expect(withFlush).toEqual([{ event: "done", data: '{"reply":"final"}' }]);
    });
  });

  describe("subscribeSseStream", () => {
    it("fetches URL with GET/no-store, calls onOpen, and dispatches frames", async () => {
      const fetchMock = vi.fn().mockResolvedValueOnce(
        new Response(makeStream(['event: ping\ndata: {"ok":true}\n\n']), {
          status: 200,
          headers: { "Content-Type": "text/event-stream" },
        })
      );
      global.fetch = fetchMock;

      const onOpen = vi.fn();
      const onError = vi.fn();
      const frames: ParsedSseFrame[] = [];

      await subscribeSseStream({
        url: "http://localhost:8000/events",
        headers: { Accept: "text/event-stream", "X-Workspace-ID": "ws-1" },
        onOpen,
        onError,
        onFrame: (frame) => frames.push(frame),
      });

      expect(fetchMock).toHaveBeenCalledWith(
        "http://localhost:8000/events",
        expect.objectContaining({
          method: "GET",
          cache: "no-store",
          headers: { Accept: "text/event-stream", "X-Workspace-ID": "ws-1" },
        })
      );
      expect(onOpen).toHaveBeenCalledTimes(1);
      expect(onError).not.toHaveBeenCalled();
      expect(frames).toEqual([{ event: "ping", data: '{"ok":true}' }]);
    });

    it("supports custom loadResponse and forwards buildHttpError / SseHttpError to onError", async () => {
      const onOpen = vi.fn();
      const onError = vi.fn();

      await subscribeSseStream({
        loadResponse: async () => new Response("Unauthorized", { status: 401 }),
        onOpen,
        onError,
        onFrame: vi.fn(),
        buildHttpError: (res) => new SseHttpError(`Custom ${res.status}`, res.status),
      });

      expect(onOpen).not.toHaveBeenCalled();
      expect(onError).toHaveBeenCalledTimes(1);
      const err = onError.mock.calls[0][0];
      expect(err).toBeInstanceOf(SseHttpError);
      expect((err as SseHttpError).status).toBe(401);
      expect((err as SseHttpError).message).toBe("Custom 401");
    });

    it("suppresses caller-initiated aborts and does not call onError", async () => {
      const controller = new AbortController();
      const onError = vi.fn();

      global.fetch = vi.fn().mockImplementation(async (_url, init?: RequestInit) => {
        controller.abort();
        if (init?.signal?.aborted) {
          throw new DOMException("Aborted", "AbortError");
        }
        return new Response(null, { status: 200 });
      });

      await subscribeSseStream({
        url: "http://localhost:8000/events",
        signal: controller.signal,
        onError,
        onFrame: vi.fn(),
      });

      expect(onError).not.toHaveBeenCalled();
    });

    it("forwards non-abort transport errors to onError", async () => {
      const onError = vi.fn();
      const networkError = new TypeError("Failed to fetch");
      global.fetch = vi.fn().mockRejectedValueOnce(networkError);

      await subscribeSseStream({
        url: "http://localhost:8000/events",
        onError,
        onFrame: vi.fn(),
      });

      expect(onError).toHaveBeenCalledWith(networkError);
    });
  });
});
