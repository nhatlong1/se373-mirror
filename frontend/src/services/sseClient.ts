/**
 * Shared Server-Sent Events (SSE) frame parser, UTF-8 stream reader, and fetch subscription helper.
 */

import { SseHttpError } from "@/utils/managedSse";

export interface ParsedSseFrame {
  event: string;
  data: string;
}

export interface ReadSseStreamOptions {
  /**
   * When true, flushes any remaining decoder state and parses a trailing partial
   * frame at stream end even if it was not terminated by a blank line.
   */
  flushTrailing?: boolean;
}

export type SubscribeSseStreamOptions = (
  | {
      url: string;
      headers?: HeadersInit;
      loadResponse?: undefined;
    }
  | {
      url?: undefined;
      headers?: undefined;
      loadResponse: (signal?: AbortSignal) => Promise<Response>;
    }
) & {
  signal?: AbortSignal;
  onOpen?: () => void;
  onError?: (err: unknown) => void;
  onFrame: (frame: ParsedSseFrame) => void;
  buildHttpError?: (response: Response) => Promise<Error> | Error;
  flushTrailing?: boolean;
};

/**
 * Extract complete SSE frames delimited by blank lines, keeping any trailing partial frame.
 */
export function extractSseFrames(buffer: string): {
  frames: ParsedSseFrame[];
  remainder: string;
} {
  const normalized = buffer.replaceAll("\r\n", "\n");
  const blocks = normalized.split("\n\n");
  const remainder = blocks.pop() ?? "";
  const frames: ParsedSseFrame[] = [];

  for (const block of blocks) {
    if (!block.trim()) {
      continue;
    }

    let eventName = "message";
    const dataLines: string[] = [];

    for (const rawLine of block.split("\n")) {
      if (!rawLine || rawLine.startsWith(":")) {
        continue;
      }
      if (rawLine.startsWith("event:")) {
        eventName = rawLine.slice(6).trim() || "message";
      } else if (rawLine.startsWith("data:")) {
        const value = rawLine.slice(5);
        dataLines.push(value.startsWith(" ") ? value.slice(1) : value);
      }
    }

    if (dataLines.length > 0) {
      frames.push({ event: eventName, data: dataLines.join("\n") });
    }
  }

  return { frames, remainder };
}

/**
 * Extract complete SSE `data:` payloads delimited by blank lines, keeping any trailing remainder.
 */
export function extractSseDataPayloads(buffer: string): {
  payloads: string[];
  remainder: string;
} {
  const { frames, remainder } = extractSseFrames(buffer);
  return {
    payloads: frames.map((frame) => frame.data),
    remainder,
  };
}

/**
 * Decode a UTF-8 SSE ReadableStream into complete frames and dispatch each frame to `onFrame`.
 */
export async function readSseStream(
  body: ReadableStream<Uint8Array>,
  onFrame: (frame: ParsedSseFrame) => void,
  options: ReadSseStreamOptions = {}
): Promise<void> {
  const { flushTrailing = false } = options;
  const reader = body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";

  while (true) {
    const { done, value } = await reader.read();
    if (done) {
      if (flushTrailing) {
        buffer += decoder.decode();
      }
      break;
    }
    buffer += decoder.decode(value, { stream: true });
    const { frames, remainder } = extractSseFrames(buffer);
    buffer = remainder;

    for (const frame of frames) {
      onFrame(frame);
    }
  }

  if (flushTrailing && buffer.trim()) {
    const { frames } = extractSseFrames(`${buffer}\n\n`);
    for (const frame of frames) {
      onFrame(frame);
    }
  }
}

/**
 * Open an SSE stream via `fetch` (or custom `loadResponse`), invoke `onOpen`, read frames,
 * suppress caller-initiated aborts, and forward transport/HTTP errors to `onError`.
 */
export async function subscribeSseStream(
  options: SubscribeSseStreamOptions
): Promise<void> {
  const {
    signal,
    onOpen,
    onError,
    onFrame,
    buildHttpError,
    flushTrailing = false,
  } = options;

  try {
    const response = options.loadResponse
      ? await options.loadResponse(signal)
      : await fetch(options.url, {
          method: "GET",
          headers: options.headers,
          signal,
          cache: "no-store",
        });

    if (!response.ok) {
      if (buildHttpError) {
        throw await buildHttpError(response);
      }
      throw new SseHttpError(
        `SSE request failed: ${response.status} ${response.statusText}`,
        response.status
      );
    }

    if (!response.body) {
      return;
    }

    onOpen?.();
    await readSseStream(response.body, onFrame, { flushTrailing });
  } catch (err: unknown) {
    if (signal?.aborted) {
      return;
    }
    onError?.(err);
  }
}
