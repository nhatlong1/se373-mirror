"use client";

import type { Dispatch, SetStateAction } from "react";
import { useCallback, useEffect, useRef, useState } from "react";

export interface UseWorkspaceResourceOptions<T> {
  workspaceId: string;
  fetcher: (workspaceId: string) => Promise<T>;
  onSuccess: (data: T) => void;
  onError?: (error: unknown, message: string) => void;
  onWorkspaceChange?: () => void;
  onBeforeReload?: () => void;
}

export interface UseWorkspaceResourceResult {
  loading: boolean;
  loadError: string | null;
  setLoadError: Dispatch<SetStateAction<string | null>>;
  reload: () => Promise<void>;
  runGuarded: <R>(fn: (isCurrent: () => boolean) => Promise<R>) => Promise<R>;
}

/**
 * Loads a workspace-scoped resource with render-time workspace resets,
 * monotonic sequence guards against stale responses, guarded retry, and unmount invalidation.
 */
export function useWorkspaceResource<T>({
  workspaceId,
  fetcher,
  onSuccess,
  onError,
  onWorkspaceChange,
  onBeforeReload,
}: UseWorkspaceResourceOptions<T>): UseWorkspaceResourceResult {
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const reqSeqRef = useRef(0);
  const callbacksRef = useRef({
    fetcher,
    onSuccess,
    onError,
    onBeforeReload,
  });

  const [prevWorkspaceId, setPrevWorkspaceId] = useState(workspaceId);
  if (prevWorkspaceId !== workspaceId) {
    setPrevWorkspaceId(workspaceId);
    setLoadError(null);
    setLoading(true);
    onWorkspaceChange?.();
  }

  useEffect(() => {
    callbacksRef.current = {
      fetcher,
      onSuccess,
      onError,
      onBeforeReload,
    };
  });

  const runFetch = useCallback(() => {
    const reqId = ++reqSeqRef.current;
    return callbacksRef.current
      .fetcher(workspaceId)
      .then((data) => {
        if (reqId !== reqSeqRef.current) return;
        callbacksRef.current.onSuccess(data);
        setLoadError(null);
      })
      .catch((error: unknown) => {
        if (reqId !== reqSeqRef.current) return;
        const message = error instanceof Error ? error.message : String(error);
        callbacksRef.current.onError?.(error, message);
        setLoadError(message);
      })
      .finally(() => {
        if (reqId === reqSeqRef.current) {
          setLoading(false);
        }
      });
  }, [workspaceId]);

  const reload = useCallback(async () => {
    setLoading(true);
    callbacksRef.current.onBeforeReload?.();
    await runFetch();
  }, [runFetch]);

  const runGuarded = useCallback(
    async <R,>(fn: (isCurrent: () => boolean) => Promise<R>): Promise<R> => {
      const reqId = ++reqSeqRef.current;
      return fn(() => reqId === reqSeqRef.current);
    },
    []
  );

  useEffect(() => {
    void runFetch();
    return () => {
      reqSeqRef.current += 1;
    };
  }, [runFetch]);

  return { loading, loadError, setLoadError, reload, runGuarded };
}
