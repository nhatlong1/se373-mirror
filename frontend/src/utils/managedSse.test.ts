import { afterEach, describe, expect, it, vi } from "vitest";
import {
  DEFAULT_SSE_BASE_DELAY_MS,
  DEFAULT_SSE_MAX_DELAY_MS,
  SseHttpError,
  computeBackoffDelayMs,
  isTerminalSseAuthError,
  startManagedSse,
} from "./managedSse";

function setVisibilityState(state: "visible" | "hidden") {
  Object.defineProperty(document, "visibilityState", {
    configurable: true,
    value: state,
  });
  document.dispatchEvent(new Event("visibilitychange"));
}

function createSeededRandom(seed: number): () => number {
  let state = seed >>> 0;
  return () => {
    state = (1664525 * state + 1013904223) >>> 0;
    return state / 0x100000000;
  };
}

describe("managedSse helpers", () => {
  it("computes full-jitter exponential backoff bounded by [0, min(maxDelayMs, baseDelayMs * 2 ** attempt)]", () => {
    expect(computeBackoffDelayMs(0, 1000, 30000, () => 0)).toBe(0);
    expect(computeBackoffDelayMs(0, 1000, 30000, () => 0.5)).toBe(500);
    expect(computeBackoffDelayMs(0, 1000, 30000, () => 1)).toBe(1000);
    expect(computeBackoffDelayMs(1, 1000, 30000, () => 1)).toBe(2000);
    expect(computeBackoffDelayMs(2, 1000, 30000, () => 1)).toBe(4000);
    expect(computeBackoffDelayMs(3, 1000, 30000, () => 1)).toBe(8000);
    expect(computeBackoffDelayMs(4, 1000, 30000, () => 1)).toBe(16000);
    expect(computeBackoffDelayMs(5, 1000, 30000, () => 1)).toBe(30000);
    expect(computeBackoffDelayMs(10, 1000, 30000, () => 1)).toBe(30000);
    expect(DEFAULT_SSE_BASE_DELAY_MS).toBe(1000);
    expect(DEFAULT_SSE_MAX_DELAY_MS).toBe(30000);
  });

  it("identifies terminal 401 and 403 auth errors", () => {
    expect(isTerminalSseAuthError(new SseHttpError("Unauthorized", 401))).toBe(true);
    expect(isTerminalSseAuthError(new SseHttpError("Forbidden", 403))).toBe(true);
    expect(isTerminalSseAuthError({ status: 401 })).toBe(true);
    expect(isTerminalSseAuthError(new SseHttpError("Server Error", 503))).toBe(false);
    expect(isTerminalSseAuthError(new SseHttpError("Rate Limited", 429))).toBe(false);
    expect(isTerminalSseAuthError(new Error("Network error"))).toBe(false);
    expect(isTerminalSseAuthError(null)).toBe(false);
  });
});

describe("startManagedSse", () => {
  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
    setVisibilityState("visible");
  });

  it("applies exponential backoff with jitter and resets attempt to 0 on onOpen", async () => {
    vi.useFakeTimers();
    const openContexts: Array<{ isReconnect: boolean }> = [];
    let callCount = 0;

    const connect = vi.fn().mockImplementation(({ onOpen }) => {
      callCount += 1;
      // Attempt 1..3 fail immediately; attempt 4 opens and then closes cleanly
      if (callCount === 4) {
        onOpen();
      }
      return Promise.resolve();
    });

    const stop = startManagedSse({
      connect,
      onOpen: (ctx) => openContexts.push(ctx),
      random: () => 1, // deterministic upper bound: 1000, 2000, 4000, then reset -> 1000
    });

    // Initial connect runs synchronously
    expect(connect).toHaveBeenCalledTimes(1);

    // Flush attempt 1 .finally() -> schedules 1000ms timer (attempt 0 -> 1)
    await vi.advanceTimersByTimeAsync(999);
    expect(connect).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(1);
    expect(connect).toHaveBeenCalledTimes(2);

    // Attempt 2 schedules 2000ms timer (attempt 1 -> 2)
    await vi.advanceTimersByTimeAsync(1999);
    expect(connect).toHaveBeenCalledTimes(2);
    await vi.advanceTimersByTimeAsync(1);
    expect(connect).toHaveBeenCalledTimes(3);

    // Attempt 3 schedules 4000ms timer (attempt 2 -> 3)
    await vi.advanceTimersByTimeAsync(3999);
    expect(connect).toHaveBeenCalledTimes(3);
    await vi.advanceTimersByTimeAsync(1);
    expect(connect).toHaveBeenCalledTimes(4);
    expect(openContexts).toEqual([{ isReconnect: true }]);

    // Attempt 4 called onOpen -> reset attempt to 0, so next reconnect is 1000ms (not 8000ms)
    await vi.advanceTimersByTimeAsync(999);
    expect(connect).toHaveBeenCalledTimes(4);
    await vi.advanceTimersByTimeAsync(1);
    expect(connect).toHaveBeenCalledTimes(5);

    stop();
  });

  it("pauses active stream and cancels pending timers when hidden, then reconnects immediately with attempt = 0 on visible", async () => {
    vi.useFakeTimers();
    const signals: AbortSignal[] = [];
    const onDisconnect = vi.fn();
    const openContexts: Array<{ isReconnect: boolean }> = [];

    const connect = vi.fn().mockImplementation(({ signal, onOpen }) => {
      signals.push(signal);
      onOpen();
      return new Promise<void>(() => {});
    });

    const stop = startManagedSse({
      connect,
      onOpen: (ctx) => openContexts.push(ctx),
      onDisconnect,
      random: () => 1,
    });

    expect(connect).toHaveBeenCalledTimes(1);
    expect(openContexts).toEqual([{ isReconnect: false }]);
    expect(signals[0].aborted).toBe(false);

    // Hide tab -> aborts active stream, notifies disconnect, issues 0 reconnects while hidden
    setVisibilityState("hidden");
    expect(signals[0].aborted).toBe(true);
    expect(onDisconnect).toHaveBeenCalledTimes(1);

    await vi.advanceTimersByTimeAsync(60000);
    expect(connect).toHaveBeenCalledTimes(1);

    // Show tab -> reconnects immediately with isReconnect: true
    setVisibilityState("visible");
    expect(connect).toHaveBeenCalledTimes(2);
    expect(signals[1].aborted).toBe(false);
    expect(openContexts).toEqual([{ isReconnect: false }, { isReconnect: true }]);

    stop();
    expect(signals[1].aborted).toBe(true);
  });

  it("cancels pending backoff timers on hide and issues 0 attempts when started while hidden", async () => {
    vi.useFakeTimers();
    const connect = vi.fn().mockResolvedValue(undefined);

    setVisibilityState("hidden");
    const stop = startManagedSse({ connect, random: () => 1 });

    await vi.advanceTimersByTimeAsync(60000);
    expect(connect).not.toHaveBeenCalled();

    // Become visible -> connects once, fails, schedules 1000ms backoff
    setVisibilityState("visible");
    expect(connect).toHaveBeenCalledTimes(1);
    await Promise.resolve();
    await Promise.resolve();

    // Hide before 1000ms backoff elapses -> cancels timer
    await vi.advanceTimersByTimeAsync(500);
    setVisibilityState("hidden");
    await vi.advanceTimersByTimeAsync(60000);
    expect(connect).toHaveBeenCalledTimes(1);

    // Become visible again -> reconnects immediately
    setVisibilityState("visible");
    expect(connect).toHaveBeenCalledTimes(2);

    stop();
  });

  it("stops reconnecting permanently on terminal HTTP 401 and 403 errors", async () => {
    for (const status of [401, 403]) {
      vi.useFakeTimers();
      const onError = vi.fn();
      const onDisconnect = vi.fn();
      const connect = vi.fn().mockImplementation(({ onError: reportError }) => {
        reportError(new SseHttpError(`HTTP ${status}`, status));
        return Promise.resolve();
      });

      const stop = startManagedSse({
        connect,
        onError,
        onDisconnect,
        random: () => 0.5,
      });

      expect(connect).toHaveBeenCalledTimes(1);
      expect(onError).toHaveBeenCalledWith(expect.any(SseHttpError), { terminal: true });
      expect(onDisconnect).toHaveBeenCalledTimes(1);

      // Advance 5 minutes -> 0 further attempts
      await vi.advanceTimersByTimeAsync(300000);
      expect(connect).toHaveBeenCalledTimes(1);

      // Hide and show tab -> still 0 further attempts
      setVisibilityState("hidden");
      setVisibilityState("visible");
      await vi.advanceTimersByTimeAsync(60000);
      expect(connect).toHaveBeenCalledTimes(1);

      stop();
      vi.useRealTimers();
    }
  });

  it("continues retrying on non-terminal HTTP errors such as 503", async () => {
    vi.useFakeTimers();
    const onError = vi.fn();
    const connect = vi.fn().mockImplementation(({ onError: reportError }) => {
      reportError(new SseHttpError("Service Unavailable", 503));
      return Promise.resolve();
    });

    const stop = startManagedSse({
      connect,
      onError,
      random: () => 1,
    });

    expect(connect).toHaveBeenCalledTimes(1);
    expect(onError).toHaveBeenCalledWith(expect.any(SseHttpError), { terminal: false });

    await vi.advanceTimersByTimeAsync(1000);
    expect(connect).toHaveBeenCalledTimes(2);

    stop();
  });

  it("cleans up AbortController, pending timer, and visibilitychange listener on stop()", async () => {
    vi.useFakeTimers();
    const addSpy = vi.spyOn(document, "addEventListener");
    const removeSpy = vi.spyOn(document, "removeEventListener");

    let activeSignal: AbortSignal | undefined;
    const connect = vi.fn().mockImplementation(({ signal }) => {
      activeSignal = signal;
      return new Promise<void>(() => {});
    });

    const stop = startManagedSse({ connect });
    expect(addSpy).toHaveBeenCalledWith("visibilitychange", expect.any(Function));
    const registeredListener = addSpy.mock.calls.find(
      ([eventName]) => eventName === "visibilitychange"
    )?.[1];

    stop();

    expect(activeSignal?.aborted).toBe(true);
    expect(removeSpy).toHaveBeenCalledWith("visibilitychange", registeredListener);

    setVisibilityState("hidden");
    setVisibilityState("visible");
    await vi.advanceTimersByTimeAsync(60000);
    expect(connect).toHaveBeenCalledTimes(1);
  });

  it("60-second outage simulation across 100 tabs spreads reconnects with jitter and eliminates hidden-tab retries", async () => {
    vi.useFakeTimers();

    // Baseline: 100 clients reconnecting every fixed 3000 ms during a 60s outage = 2000 attempts
    const CLIENT_COUNT = 100;
    const OUTAGE_MS = 60_000;
    const FIXED_INTERVAL_MS = 3_000;
    const baselineAttempts = CLIENT_COUNT * (OUTAGE_MS / FIXED_INTERVAL_MS);
    expect(baselineAttempts).toBe(2000);

    // Managed SSE: 100 visible clients during a 60s outage (initial connect opens, then drops at t=0)
    const rng = createSeededRandom(42);
    const attemptTimestampsMs: number[] = [];
    const stops: Array<() => void> = [];
    const dropTriggers: Array<() => void> = [];

    for (let i = 0; i < CLIENT_COUNT; i += 1) {
      let attemptIdx = 0;
      const stop = startManagedSse({
        random: rng,
        connect: ({ onOpen, onError }) => {
          attemptIdx += 1;
          if (attemptIdx === 1) {
            onOpen();
            return new Promise<void>((resolve) => {
              dropTriggers.push(() => {
                onError(new SseHttpError("Service Unavailable", 503));
                resolve();
              });
            });
          }
          attemptTimestampsMs.push(Date.now());
          onError(new SseHttpError("Service Unavailable", 503));
          return Promise.resolve();
        },
      });
      stops.push(stop);
    }

    // Simulate server deploy dropping all 100 streams simultaneously at t=0
    for (const triggerDrop of dropTriggers) {
      triggerDrop();
    }

    await vi.advanceTimersByTimeAsync(OUTAGE_MS);
    for (const stop of stops) {
      stop();
    }

    // Verify major reduction vs 2000 baseline attempts and jittered distribution (no synchronized 100-tab spikes)
    expect(attemptTimestampsMs.length).toBeLessThan(baselineAttempts * 0.5);
    expect(attemptTimestampsMs.length).toBeGreaterThan(200);

    // Check per-100ms bucket distribution: fixed 3000ms baseline hits all 100 clients in the same tick
    const buckets100ms = new Map<number, number>();
    for (const ts of attemptTimestampsMs) {
      const bucket = Math.floor(ts / 100);
      buckets100ms.set(bucket, (buckets100ms.get(bucket) ?? 0) + 1);
    }
    const maxAttemptsInAny100ms = Math.max(...buckets100ms.values());
    expect(maxAttemptsInAny100ms).toBeLessThan(CLIENT_COUNT / 2);

    // Hidden tabs: 100 hidden tabs over 60s issue 0 reconnect attempts
    setVisibilityState("hidden");
    let hiddenAttempts = 0;
    const hiddenStops: Array<() => void> = [];
    for (let i = 0; i < CLIENT_COUNT; i += 1) {
      hiddenStops.push(
        startManagedSse({
          random: rng,
          connect: () => {
            hiddenAttempts += 1;
            return Promise.resolve();
          },
        })
      );
    }
    await vi.advanceTimersByTimeAsync(OUTAGE_MS);
    for (const stop of hiddenStops) {
      stop();
    }
    expect(hiddenAttempts).toBe(0);
  });
});
