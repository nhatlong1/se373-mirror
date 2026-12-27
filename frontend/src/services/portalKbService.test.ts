import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { extractSseDataPayloads, portalKbService } from "./portalKbService";
import { OperationEvent } from "@/types/portal";

function makeOpEvent(overrides: Partial<OperationEvent> = {}): OperationEvent {
  return {
    op_id: "op_abc12345",
    parent_id: null,
    kind: "retract",
    workspace_id: "ws-1",
    doc_id: "faq.md",
    seq: 1,
    at: "2026-01-01T00:00:05Z",
    status: "RUNNING",
    stage: "ACCEPTED",
    stage_index: 0,
    stage_count: 2,
    progress: null,
    failed_stage: null,
    error: null,
    doc_state: null,
    version: null,
    ...overrides,
  };
}

function createSseResponse(chunks: string[], status = 200): Response {
  const encoder = new TextEncoder();
  const stream = new ReadableStream<Uint8Array>({
    start(controller) {
      for (const chunk of chunks) {
        controller.enqueue(encoder.encode(chunk));
      }
      controller.close();
    },
  });
  return new Response(stream, {
    status,
    headers: { "Content-Type": "text/event-stream" },
  });
}

describe("portalKbService SSE helpers", () => {
  const originalFetch = global.fetch;

  beforeEach(() => {
    vi.restoreAllMocks();
  });

  afterEach(() => {
    global.fetch = originalFetch;
  });

  it("extractSseDataPayloads parses frames, ignores keepalive comments, and keeps remainder", () => {
    const raw =
      ': keepalive\n\ndata: {"op_id":"1"}\n\ndata: {"op_id":"2"}\n\ndata: {"partial"';
    const { payloads, remainder } = extractSseDataPayloads(raw);
    expect(payloads).toEqual(['{"op_id":"1"}', '{"op_id":"2"}']);
    expect(remainder).toBe('data: {"partial"');
  });

  it("subscribeOperationEvents streams events from /operations/{op_id}/events and calls onOpen", async () => {
    const runningEv = makeOpEvent({ seq: 1, status: "RUNNING" });
    const doneEv = makeOpEvent({
      seq: 2,
      status: "SUCCEEDED",
      stage: "RETRACTED",
      stage_index: 1,
      stage_count: 2,
      doc_state: "RETRACTED",
    });

    const fetchMock = vi.fn().mockResolvedValueOnce(
      createSseResponse([
        `data: ${JSON.stringify(runningEv)}\n\n`,
        `data: ${JSON.stringify(doneEv)}\n\n`,
      ])
    );
    global.fetch = fetchMock;

    const onOpen = vi.fn();
    const onError = vi.fn();
    const received: OperationEvent[] = [];

    await portalKbService.subscribeOperationEvents(
      "ws-1",
      "op_abc12345",
      (ev) => received.push(ev),
      { onOpen, onError }
    );

    expect(fetchMock).toHaveBeenCalledWith(
      expect.stringContaining("/api/v1/kb/operations/op_abc12345/events"),
      expect.objectContaining({
        method: "GET",
        headers: expect.objectContaining({
          Accept: "text/event-stream",
          "X-Workspace-ID": "ws-1",
        }),
      })
    );
    expect(onOpen).toHaveBeenCalledTimes(1);
    expect(onError).not.toHaveBeenCalled();
    expect(received).toHaveLength(2);
    expect(received[1].status).toBe("SUCCEEDED");
  });

  it("waitForOperation resolves from SSE terminal event without polling getOperation", async () => {
    const runningEv = makeOpEvent({ seq: 1, status: "RUNNING" });
    const doneEv = makeOpEvent({
      seq: 2,
      status: "SUCCEEDED",
      stage: "RETRACTED",
      stage_index: 1,
      stage_count: 2,
      doc_state: "RETRACTED",
    });

    global.fetch = vi.fn().mockResolvedValueOnce(
      createSseResponse([
        `data: ${JSON.stringify(runningEv)}\n\n`,
        `data: ${JSON.stringify(doneEv)}\n\n`,
      ])
    );

    const getOpSpy = vi.spyOn(portalKbService, "getOperation");
    const observed: OperationEvent[] = [];

    const result = await portalKbService.waitForOperation("ws-1", "op_abc12345", {
      timeoutMs: 5000,
      pollIntervalMs: 10,
      onEvent: (ev) => observed.push(ev),
    });

    expect(result.status).toBe("SUCCEEDED");
    expect(observed).toHaveLength(2);
    expect(getOpSpy).not.toHaveBeenCalled();
  });

  it("waitForOperation falls back to getOperation when SSE fails", async () => {
    const terminalEv = makeOpEvent({
      seq: 2,
      status: "SUCCEEDED",
      stage: "RETRACTED",
      stage_index: 1,
      stage_count: 2,
      doc_state: "RETRACTED",
    });

    global.fetch = vi
      .fn()
      // First call: SSE fails with 503
      .mockResolvedValueOnce(new Response("Service Unavailable", { status: 503 }))
      // Second call: fallback getOperation returns RUNNING
      .mockResolvedValueOnce(
        new Response(JSON.stringify(makeOpEvent({ seq: 1, status: "RUNNING" })), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        })
      )
      // Third call: fallback getOperation returns SUCCEEDED
      .mockResolvedValueOnce(
        new Response(JSON.stringify(terminalEv), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        })
      );

    const result = await portalKbService.waitForOperation("ws-1", "op_abc12345", {
      timeoutMs: 5000,
      pollIntervalMs: 5,
    });

    expect(result.status).toBe("SUCCEEDED");
    expect(global.fetch).toHaveBeenCalledTimes(3);
  });

  it("waitForOperation falls back to getOperation when SSE disconnects before terminal event", async () => {
    const runningEv = makeOpEvent({ seq: 1, status: "RUNNING" });
    const terminalEv = makeOpEvent({
      seq: 2,
      status: "SUCCEEDED",
      stage: "RETRACTED",
      stage_index: 1,
      stage_count: 2,
    });

    global.fetch = vi
      .fn()
      // SSE delivers only RUNNING then closes cleanly
      .mockResolvedValueOnce(
        createSseResponse([`data: ${JSON.stringify(runningEv)}\n\n`])
      )
      // Fallback getOperation returns terminal SUCCEEDED
      .mockResolvedValueOnce(
        new Response(JSON.stringify(terminalEv), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        })
      );

    const result = await portalKbService.waitForOperation("ws-1", "op_abc12345", {
      timeoutMs: 5000,
      pollIntervalMs: 5,
    });

    expect(result.status).toBe("SUCCEEDED");
    expect(global.fetch).toHaveBeenCalledTimes(2);
  });

  it("getDocumentErrors short-circuits on empty list and posts bounded doc_ids to /documents/errors", async () => {
    const fetchMock = vi.fn().mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          errors: {
            "broken.pdf": {
              stage: "index",
              message: "Embedding failed",
              at: "2026-01-01T00:00:00Z",
            },
          },
        }),
        { status: 200, headers: { "Content-Type": "application/json" } }
      )
    );
    global.fetch = fetchMock;

    const emptyResult = await portalKbService.getDocumentErrors("ws-1", []);
    expect(emptyResult).toEqual({});
    expect(fetchMock).not.toHaveBeenCalled();

    const errors = await portalKbService.getDocumentErrors("ws-1", [
      "broken.pdf",
      "broken.pdf",
    ]);
    expect(errors).toEqual({
      "broken.pdf": {
        stage: "index",
        message: "Embedding failed",
        at: "2026-01-01T00:00:00Z",
      },
    });
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(fetchMock).toHaveBeenCalledWith(
      expect.stringContaining("/api/v1/kb/documents/errors"),
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({ doc_ids: ["broken.pdf"] }),
      })
    );
  });

  it("getOperationsBatch short-circuits on empty list, deduplicates IDs, and chunks requests > 50", async () => {
    const fetchMock = vi.fn();
    global.fetch = fetchMock;

    const empty = await portalKbService.getOperationsBatch("ws-1", ["", "  "]);
    expect(empty).toEqual({ operations: {}, missing_op_ids: [] });
    expect(fetchMock).not.toHaveBeenCalled();

    const op0 = makeOpEvent({ op_id: "op_0", doc_id: "doc-0.md" });
    const op55 = makeOpEvent({ op_id: "op_55", doc_id: "doc-55.md" });

    fetchMock
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            operations: { op_0: op0 },
            missing_op_ids: ["op_49"],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        )
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            operations: { op_55: op55 },
            missing_op_ids: ["op_60"],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        )
      );

    // 65 unique IDs + 2 duplicates -> 2 POST requests (50 + 15)
    const opIds = [
      ...Array.from({ length: 65 }, (_, i) => `op_${i}`),
      "op_0",
      "op_55",
    ];
    const result = await portalKbService.getOperationsBatch("ws-1", opIds);

    expect(fetchMock).toHaveBeenCalledTimes(2);
    const firstBody = JSON.parse(String(fetchMock.mock.calls[0][1]?.body)) as {
      op_ids: string[];
    };
    const secondBody = JSON.parse(String(fetchMock.mock.calls[1][1]?.body)) as {
      op_ids: string[];
    };
    expect(firstBody.op_ids).toHaveLength(50);
    expect(secondBody.op_ids).toHaveLength(15);
    expect(fetchMock.mock.calls[0][0]).toContain("/api/v1/kb/operations/status");
    expect(result.operations).toEqual({ op_0: op0, op_55: op55 });
    expect(result.missing_op_ids).toEqual(["op_49", "op_60"]);
  });

  it("surfaces numeric HTTP status on failed SSE connection errors via onError", async () => {
    for (const status of [401, 403, 503]) {
      global.fetch = vi.fn().mockResolvedValueOnce(
        new Response(JSON.stringify({ detail: `Error ${status}` }), {
          status,
          headers: { "Content-Type": "application/json" },
        })
      );

      const onError = vi.fn();
      await portalKbService.subscribeWorkspaceEvents("ws-1", vi.fn(), { onError });

      expect(onError).toHaveBeenCalledTimes(1);
      const err = onError.mock.calls[0][0] as { status?: number };
      expect(err).toBeInstanceOf(Error);
      expect(err.status).toBe(status);
    }
  });
});
