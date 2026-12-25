/**
 * Shared visibility-aware SSE connection manager with full-jitter exponential backoff
 * and terminal auth-error handling.
 *
 * - Computes reconnect delays using full-jitter exponential backoff in
 *   `[0, Math.min(maxDelayMs, baseDelayMs * 2 ** attempt)]` (default: 1000 ms base, 30000 ms cap).
 * - Resets `attempt` to `0` whenever `onOpen` fires or when the tab resumes visibility.
 * - Pauses active streams and cancels pending reconnect timers while `document.visibilityState === "hidden"`.
 * - Stops reconnecting permanently (until restarted) when an error carries a terminal auth HTTP status (401 or 403).
 */

import { isDocumentVisible } from "./visibilityPoll";

export const DEFAULT_SSE_BASE_DELAY_MS = 1000;
export const DEFAULT_SSE_MAX_DELAY_MS = 30000;
export const DEFAULT_TERMINAL_SSE_STATUSES: readonly number[] = [401, 403];

export class SseHttpError extends Error {
  readonly status: number;

  constructor(message: string, status: number) {
    super(message);
    this.name = "SseHttpError";
    this.status = status;
  }
}

export function isTerminalSseAuthError(
  err: unknown,
  terminalStatuses: readonly number[] = DEFAULT_TERMINAL_SSE_STATUSES
): boolean {
  if (!err || typeof err !== "object" || !("status" in err)) {
    return false;
  }
  const status = (err as { status: unknown }).status;
  return typeof status === "number" && terminalStatuses.includes(status);
}

export function computeBackoffDelayMs(
  attempt: number,
  baseDelayMs: number = DEFAULT_SSE_BASE_DELAY_MS,
  maxDelayMs: number = DEFAULT_SSE_MAX_DELAY_MS,
  random: () => number = Math.random
): number {
  const safeAttempt = Math.max(0, attempt);
  const ceiling = Math.min(maxDelayMs, baseDelayMs * 2 ** safeAttempt);
  if (ceiling <= 0) {
    return 0;
  }
  const sample = Math.min(1, Math.max(0, random()));
  return Math.floor(sample * ceiling);
}

export interface ManagedSseConnectionCallbacks {
  signal: AbortSignal;
  onOpen: () => void;
  onError: (err: unknown) => void;
}

export interface ManagedSseOptions {
  /** Opens one SSE stream attempt. May return a Promise or void. */
  connect: (callbacks: ManagedSseConnectionCallbacks) => Promise<void> | void;
  /** Called when an active stream opens. `isReconnect` is true after any prior disconnect or visibility pause. */
  onOpen?: (context: { isReconnect: boolean }) => void;
  /** Called when the stream reports an error (not invoked for intentional pause/stop aborts). */
  onError?: (err: unknown, context: { terminal: boolean }) => void;
  /** Called when the stream disconnects due to error, stream end, or visibility pause. */
  onDisconnect?: () => void;
  /** Initial backoff base delay in ms. Defaults to 1000. */
  baseDelayMs?: number;
  /** Maximum backoff cap in ms. Defaults to 30000. */
  maxDelayMs?: number;
  /** HTTP status codes that halt reconnection permanently. Defaults to [401, 403]. */
  terminalStatuses?: readonly number[];
  /** Injectable RNG for deterministic testing. Defaults to Math.random. */
  random?: () => number;
}

export function startManagedSse(options: ManagedSseOptions): () => void {
  const {
    connect,
    onOpen,
    onError,
    onDisconnect,
    baseDelayMs = DEFAULT_SSE_BASE_DELAY_MS,
    maxDelayMs = DEFAULT_SSE_MAX_DELAY_MS,
    terminalStatuses = DEFAULT_TERMINAL_SSE_STATUSES,
    random = Math.random,
  } = options;

  let stopped = false;
  let terminalStopped = false;
  let attempt = 0;
  let hasDisconnected = false;
  let connectionSeq = 0;
  let activeController: AbortController | null = null;
  let reconnectTimer: ReturnType<typeof setTimeout> | null = null;

  const clearReconnectTimer = () => {
    if (reconnectTimer !== null) {
      clearTimeout(reconnectTimer);
      reconnectTimer = null;
    }
  };

  const abortActiveConnection = () => {
    if (activeController !== null) {
      const controllerToAbort = activeController;
      activeController = null;
      controllerToAbort.abort();
    }
  };

  const scheduleReconnect = () => {
    if (stopped || terminalStopped || !isDocumentVisible()) {
      return;
    }
    clearReconnectTimer();
    const delayMs = computeBackoffDelayMs(attempt, baseDelayMs, maxDelayMs, random);
    attempt += 1;
    reconnectTimer = setTimeout(() => {
      reconnectTimer = null;
      openStream();
    }, delayMs);
  };

  const openStream = () => {
    if (stopped || terminalStopped || !isDocumentVisible()) {
      return;
    }
    clearReconnectTimer();
    abortActiveConnection();

    const seq = ++connectionSeq;
    const controller = new AbortController();
    activeController = controller;

    let terminalForAttempt = false;
    let disconnectedForAttempt = false;

    const notifyDisconnectOnce = () => {
      if (disconnectedForAttempt) {
        return;
      }
      disconnectedForAttempt = true;
      hasDisconnected = true;
      onDisconnect?.();
    };

    const handleAttemptOpen = () => {
      if (stopped || seq !== connectionSeq || controller.signal.aborted) {
        return;
      }
      attempt = 0;
      disconnectedForAttempt = false;
      const isReconnect = hasDisconnected;
      hasDisconnected = false;
      onOpen?.({ isReconnect });
    };

    const handleAttemptError = (err: unknown) => {
      if (stopped || seq !== connectionSeq || controller.signal.aborted) {
        return;
      }
      const terminal = isTerminalSseAuthError(err, terminalStatuses);
      if (terminal) {
        terminalForAttempt = true;
        terminalStopped = true;
        clearReconnectTimer();
      }
      notifyDisconnectOnce();
      onError?.(err, { terminal });
    };

    let connectResult: Promise<void> | void;
    try {
      connectResult = connect({
        signal: controller.signal,
        onOpen: handleAttemptOpen,
        onError: handleAttemptError,
      });
    } catch (err: unknown) {
      connectResult = Promise.reject(err);
    }

    Promise.resolve(connectResult)
      .catch((err: unknown) => {
        handleAttemptError(err);
      })
      .finally(() => {
        if (activeController === controller) {
          activeController = null;
        }
        if (stopped || seq !== connectionSeq || controller.signal.aborted) {
          return;
        }
        notifyDisconnectOnce();
        if (terminalStopped || terminalForAttempt) {
          return;
        }
        scheduleReconnect();
      });
  };

  const handleVisibilityChange = () => {
    if (stopped) {
      return;
    }
    if (!isDocumentVisible()) {
      clearReconnectTimer();
      const hadActiveConnection = activeController !== null;
      abortActiveConnection();
      if (hadActiveConnection) {
        hasDisconnected = true;
        onDisconnect?.();
      }
      return;
    }
    if (terminalStopped) {
      return;
    }
    if (activeController === null) {
      clearReconnectTimer();
      attempt = 0;
      openStream();
    }
  };

  if (typeof document !== "undefined" && typeof document.addEventListener === "function") {
    document.addEventListener("visibilitychange", handleVisibilityChange);
  }

  if (isDocumentVisible()) {
    openStream();
  }

  return () => {
    stopped = true;
    clearReconnectTimer();
    if (typeof document !== "undefined" && typeof document.removeEventListener === "function") {
      document.removeEventListener("visibilitychange", handleVisibilityChange);
    }
    abortActiveConnection();
  };
}
