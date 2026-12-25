import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { SseHttpError } from "@/utils/managedSse";
import {
  SseSubscriptionConnectArgs,
  useSseSubscription,
} from "./useSseSubscription";

describe("useSseSubscription", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    Object.defineProperty(document, "visibilityState", {
      configurable: true,
      value: "visible",
    });
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it("gates subscription on enabled and cleans up AbortController on disable or unmount", () => {
    const signals: AbortSignal[] = [];
    const subscribe = vi.fn(({ signal }: SseSubscriptionConnectArgs) => {
      signals.push(signal);
      return new Promise<void>(() => {});
    });

    const { result, rerender, unmount } = renderHook(
      ({ enabled }: { enabled: boolean }) =>
        useSseSubscription({
          enabled,
          subscriptionKey: "ws-1",
          subscribe,
        }),
      { initialProps: { enabled: false } }
    );

    expect(subscribe).not.toHaveBeenCalled();
    expect(result.current.connected).toBe(false);

    rerender({ enabled: true });
    expect(subscribe).toHaveBeenCalledTimes(1);
    expect(signals[0]?.aborted).toBe(false);

    rerender({ enabled: false });
    expect(signals[0]?.aborted).toBe(true);
    expect(result.current.connected).toBe(false);

    rerender({ enabled: true });
    expect(subscribe).toHaveBeenCalledTimes(2);
    unmount();
    expect(signals[1]?.aborted).toBe(true);
  });

  it("does not reconnect when inline callbacks change across re-renders", () => {
    const subscribeSpy = vi.fn<(args: SseSubscriptionConnectArgs) => Promise<void>>(
      () => new Promise<void>(() => {})
    );

    const { rerender } = renderHook(
      ({ label }: { label: string }) =>
        useSseSubscription({
          enabled: true,
          subscriptionKey: "ws-1",
          subscribe: (args) => {
            void label;
            return subscribeSpy(args);
          },
          onOpen: () => {
            void label;
          },
        }),
      { initialProps: { label: "a" } }
    );

    expect(subscribeSpy).toHaveBeenCalledTimes(1);

    rerender({ label: "b" });
    rerender({ label: "c" });
    expect(subscribeSpy).toHaveBeenCalledTimes(1);
  });

  it("toggles connected state, reconnects after disconnect, and invokes onReconnect only on reopen", async () => {
    const onOpen = vi.fn();
    const onReconnect = vi.fn();
    const onDisconnect = vi.fn();

    let attempt = 0;
    let resolveFirst: (() => void) | null = null;

    const subscribe = vi.fn(({ onOpen: markOpen }: SseSubscriptionConnectArgs) => {
      attempt += 1;
      if (attempt === 1) {
        markOpen();
        return new Promise<void>((resolve) => {
          resolveFirst = resolve;
        });
      }
      markOpen();
      return new Promise<void>(() => {});
    });

    const { result } = renderHook(() =>
      useSseSubscription({
        enabled: true,
        subscriptionKey: "ws-1",
        subscribe,
        onOpen,
        onReconnect,
        onDisconnect,
        baseDelayMs: 1000,
        random: () => 1,
      })
    );

    expect(result.current.connected).toBe(true);
    expect(onOpen).toHaveBeenCalledTimes(1);
    expect(onOpen).toHaveBeenLastCalledWith(
      expect.objectContaining({ isReconnect: false })
    );
    expect(onReconnect).not.toHaveBeenCalled();

    // End the first stream cleanly -> disconnects and schedules reconnect
    await act(async () => {
      resolveFirst?.();
      await Promise.resolve();
    });

    expect(result.current.connected).toBe(false);
    expect(onDisconnect).toHaveBeenCalledTimes(1);

    // Advance timer for backoff reconnect
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1000);
    });

    expect(subscribe).toHaveBeenCalledTimes(2);
    expect(result.current.connected).toBe(true);
    expect(onOpen).toHaveBeenCalledTimes(2);
    expect(onOpen).toHaveBeenLastCalledWith(
      expect.objectContaining({ isReconnect: true })
    );
    expect(onReconnect).toHaveBeenCalledTimes(1);
  });

  it("wraps non-Promise subscribe mocks with Promise.resolve without throwing", async () => {
    const subscribe = vi.fn(({ onOpen }: SseSubscriptionConnectArgs) => {
      onOpen();
      // Intentionally returns undefined (void) like simple test mocks
    });

    const { result } = renderHook(() =>
      useSseSubscription({
        enabled: true,
        subscriptionKey: "ws-1",
        subscribe,
        baseDelayMs: 1000,
        random: () => 1,
      })
    );

    expect(subscribe).toHaveBeenCalledTimes(1);
    expect(result.current.connected).toBe(true);

    await act(async () => {
      await Promise.resolve();
    });
    // Stream resolved immediately -> marked disconnected
    expect(result.current.connected).toBe(false);
  });

  it("restarts subscription when subscriptionKey changes and resets connected immediately", () => {
    const signals: AbortSignal[] = [];
    const subscribe = vi.fn(({ signal, onOpen }: SseSubscriptionConnectArgs) => {
      signals.push(signal);
      if (signals.length === 1) {
        onOpen();
      }
      return new Promise<void>(() => {});
    });

    const { result, rerender } = renderHook(
      ({ wsId }: { wsId: string }) =>
        useSseSubscription({
          enabled: true,
          subscriptionKey: wsId,
          subscribe,
        }),
      { initialProps: { wsId: "ws-1" } }
    );

    expect(result.current.connected).toBe(true);

    rerender({ wsId: "ws-2" });
    expect(signals[0]?.aborted).toBe(true);
    expect(subscribe).toHaveBeenCalledTimes(2);
    expect(result.current.connected).toBe(false);
  });

  it("stops reconnecting on terminal HTTP 401/403 auth errors", async () => {
    const onError = vi.fn();
    const subscribe = vi.fn(({ onError: reportError }: SseSubscriptionConnectArgs) => {
      reportError(new SseHttpError("Unauthorized", 401));
      return Promise.resolve();
    });

    renderHook(() =>
      useSseSubscription({
        enabled: true,
        subscriptionKey: "ws-1",
        subscribe,
        onError,
      })
    );

    await act(async () => {
      await vi.advanceTimersByTimeAsync(60000);
    });

    expect(subscribe).toHaveBeenCalledTimes(1);
    expect(onError).toHaveBeenCalledWith(expect.any(SseHttpError), { terminal: true });
  });
});
