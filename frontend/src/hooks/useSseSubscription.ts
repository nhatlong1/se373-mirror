"use client";

import { useEffect, useRef, useState } from "react";
import { startManagedSse } from "@/utils/managedSse";

export interface SseSubscriptionConnectArgs {
  signal: AbortSignal;
  onOpen: () => void;
  onError: (err: unknown) => void;
  /** Returns true while this subscription effect instance has not been cleaned up. */
  isActive: () => boolean;
}

export interface UseSseSubscriptionOptions {
  /** Whether the SSE subscription should be active. */
  enabled: boolean;
  /**
   * Optional identity key for the subscription (e.g. workspace ID or session key).
   * Changing this key tears down the previous stream and opens a fresh one.
   */
  subscriptionKey?: string | number | null;
  /** Opens one SSE stream attempt. May return a Promise or void. */
  subscribe: (args: SseSubscriptionConnectArgs) => Promise<void> | void;
  /** Called whenever a stream opens (initial connect or reconnect). */
  onOpen?: (context: { isReconnect: boolean; isActive: () => boolean }) => void;
  /** Called only when a stream reopens after a prior disconnect or visibility pause. */
  onReconnect?: (context: { isActive: () => boolean }) => void;
  /** Called when the stream disconnects due to error, stream end, visibility pause, or cleanup. */
  onDisconnect?: () => void;
  /** Called when the stream reports an error (not invoked for intentional pause/stop aborts). */
  onError?: (err: unknown, context: { terminal: boolean }) => void;
  /** Initial backoff base delay in ms (forwarded to startManagedSse). */
  baseDelayMs?: number;
  /** Maximum backoff cap in ms (forwarded to startManagedSse). */
  maxDelayMs?: number;
  /** HTTP status codes that halt reconnection permanently (forwarded to startManagedSse). */
  terminalStatuses?: readonly number[];
  /** Injectable RNG for deterministic testing (forwarded to startManagedSse). */
  random?: () => number;
}

export interface UseSseSubscriptionResult {
  connected: boolean;
}

/**
 * React hook managing an SSE subscription lifecycle on top of `startManagedSse`.
 * Stores caller callbacks in refs so unstable inline handlers do not trigger reconnects.
 */
export function useSseSubscription(
  options: UseSseSubscriptionOptions
): UseSseSubscriptionResult {
  const {
    enabled,
    subscriptionKey = null,
    subscribe,
    onOpen,
    onReconnect,
    onDisconnect,
    onError,
    baseDelayMs,
    maxDelayMs,
    terminalStatuses,
    random,
  } = options;

  const [connectionState, setConnectionState] = useState<{
    key: string | number | null;
    connected: boolean;
  }>({ key: null, connected: false });

  const subscribeRef = useRef(subscribe);
  const onOpenRef = useRef(onOpen);
  const onReconnectRef = useRef(onReconnect);
  const onDisconnectRef = useRef(onDisconnect);
  const onErrorRef = useRef(onError);
  const randomRef = useRef(random);

  useEffect(() => {
    subscribeRef.current = subscribe;
    onOpenRef.current = onOpen;
    onReconnectRef.current = onReconnect;
    onDisconnectRef.current = onDisconnect;
    onErrorRef.current = onError;
    randomRef.current = random;
  }, [subscribe, onOpen, onReconnect, onDisconnect, onError, random]);

  useEffect(() => {
    if (!enabled) {
      return;
    }

    let isDisposed = false;
    const isActive = () => !isDisposed;

    const stop = startManagedSse({
      connect: ({ signal, onOpen: handleOpen, onError: handleError }) =>
        Promise.resolve(
          subscribeRef.current({
            signal,
            onOpen: handleOpen,
            onError: handleError,
            isActive,
          })
        ),
      onOpen: ({ isReconnect }) => {
        if (isDisposed) {
          return;
        }
        setConnectionState({ key: subscriptionKey, connected: true });
        onOpenRef.current?.({ isReconnect, isActive });
        if (isReconnect) {
          onReconnectRef.current?.({ isActive });
        }
      },
      onDisconnect: () => {
        if (isDisposed) {
          return;
        }
        setConnectionState((prev) =>
          prev.connected ? { key: subscriptionKey, connected: false } : prev
        );
        onDisconnectRef.current?.();
      },
      onError: (err, context) => {
        if (isDisposed) {
          return;
        }
        onErrorRef.current?.(err, context);
      },
      baseDelayMs,
      maxDelayMs,
      terminalStatuses,
      random: () => (randomRef.current ?? Math.random)(),
    });

    return () => {
      isDisposed = true;
      stop();
      setConnectionState((prev) =>
        prev.connected ? { key: subscriptionKey, connected: false } : prev
      );
      onDisconnectRef.current?.();
    };
  }, [enabled, subscriptionKey, baseDelayMs, maxDelayMs, terminalStatuses]);

  return {
    connected:
      enabled &&
      connectionState.connected &&
      connectionState.key === subscriptionKey,
  };
}
