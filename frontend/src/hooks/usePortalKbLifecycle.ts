"use client";

import React, { useCallback, useEffect, useRef, useState } from "react";
import {
  DocumentError,
  IndexDocumentEntry,
  OperationEvent,
  OperationHandle,
} from "@/types/portal";
import {
  MAX_DOCUMENT_ERRORS_BATCH_SIZE,
  portalKbService,
} from "@/services/portalKbService";
import { useSseSubscription } from "@/hooks/useSseSubscription";
import { startVisibilityGuardedPoll } from "@/utils/visibilityPoll";
import {
  OperationBannerState,
  applyOperationEventToDocuments,
  createInitialQueuedEvent,
  formatActiveOperationsBanner,
  formatTerminalOperationBanner,
  isActiveOperationStatus,
  isNewerOperationEvent,
  isTerminalOperationStatus,
} from "@/components/portal/portalStatus";
import { ToastTone } from "@/components/ui/ToastStack";

const FETCH_DEBOUNCE_MS = 300;
const FETCH_MAX_WAIT_MS = 1500;
const FALLBACK_POLL_INTERVAL_MS = 2000;

export interface UsePortalKbLifecycleOptions {
  userId: string;
  userRole: string;
  workspaceId: string;
  isKbTabActive: boolean;
  pushAlert: (tone: ToastTone, message: string) => void;
  clearAlertToasts: () => void;
}

export interface UsePortalKbLifecycleResult {
  documents: IndexDocumentEntry[];
  latestOpsByDocId: Record<string, OperationEvent>;
  lastErrorsByDocId: Record<string, DocumentError>;
  loading: boolean;
  error: string | null;
  setError: React.Dispatch<React.SetStateAction<string | null>>;
  trackedOpIds: string[];
  activeOpBanner: OperationBannerState | null;
  dismissActiveOpBanner: () => void;
  sseConnected: boolean;
  fetchDocuments: () => Promise<void>;
  handleVisibleErroredDocIdsChange: (visibleDocIds: string[]) => void;
  trackNewOperation: (handle: OperationHandle, initialMessage: string) => void;
  waitForOperation: (opId: string, timeoutMs?: number) => Promise<OperationEvent>;
  resetKbState: () => void;
}

export function usePortalKbLifecycle(
  options: UsePortalKbLifecycleOptions
): UsePortalKbLifecycleResult {
  const {
    userId,
    userRole,
    workspaceId,
    isKbTabActive,
    pushAlert,
    clearAlertToasts,
  } = options;

  const isOwnerWithWorkspace = Boolean(
    userId && userRole === "owner" && workspaceId
  );

  // Documents & runtime index status state
  const [documents, setDocuments] = useState<IndexDocumentEntry[]>([]);
  const [latestOpsByDocId, setLatestOpsByDocId] = useState<
    Record<string, OperationEvent>
  >({});
  const [lastErrorsByDocId, setLastErrorsByDocId] = useState<
    Record<string, DocumentError>
  >({});
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Multi-operation tracking & active banner
  const [activeOpBanner, setActiveOpBanner] =
    useState<OperationBannerState | null>(null);
  const [trackedOpIds, setTrackedOpIds] = useState<string[]>([]);

  const fetchSeqRef = useRef<number>(0);
  const fetchAbortControllerRef = useRef<AbortController | null>(null);
  const fetchDebounceTimerRef = useRef<ReturnType<typeof setTimeout> | null>(
    null
  );
  const fetchMaxWaitTimerRef = useRef<ReturnType<typeof setTimeout> | null>(
    null
  );
  const sseConnectedRef = useRef<boolean>(false);
  const requestedErrorDocIdsRef = useRef<Set<string>>(new Set());
  const sessionActiveOpsRef = useRef<Set<string>>(new Set());
  const notifiedTerminalOpsRef = useRef<Set<string>>(new Set());
  const latestEventsByOpIdRef = useRef<Map<string, OperationEvent>>(new Map());
  const latestEventsByDocIdRef = useRef<Map<string, OperationEvent>>(new Map());

  const isKbTabActiveRef = useRef(isKbTabActive);
  useEffect(() => {
    isKbTabActiveRef.current = isKbTabActive;
  }, [isKbTabActive]);

  const trackedOpIdsRef = useRef(trackedOpIds);
  useEffect(() => {
    trackedOpIdsRef.current = trackedOpIds;
  }, [trackedOpIds]);

  const cancelScheduledFetch = useCallback(() => {
    if (fetchDebounceTimerRef.current !== null) {
      clearTimeout(fetchDebounceTimerRef.current);
      fetchDebounceTimerRef.current = null;
    }
    if (fetchMaxWaitTimerRef.current !== null) {
      clearTimeout(fetchMaxWaitTimerRef.current);
      fetchMaxWaitTimerRef.current = null;
    }
  }, []);

  // Fetch documents & hydrate persisted last_error only for has_error STORED documents via bounded batch endpoint
  const fetchDocumentsAsync = useCallback(() => {
    if (!isOwnerWithWorkspace) {
      return Promise.resolve();
    }
    fetchAbortControllerRef.current?.abort();
    const controller = new AbortController();
    fetchAbortControllerRef.current = controller;

    const reqSeq = ++fetchSeqRef.current;
    return portalKbService
      .listDocuments(workspaceId, { signal: controller.signal })
      .then((idx) => {
        if (controller.signal.aborted || reqSeq !== fetchSeqRef.current) return;
        setError(null);
        setDocuments(idx.documents);

        const erroredDocIds = idx.documents
          .filter(
            (d) =>
              d.has_error === true &&
              (d.state || "").toUpperCase() === "STORED"
          )
          .map((d) => d.doc_id);
        requestedErrorDocIdsRef.current = new Set();

        if (erroredDocIds.length === 0) {
          setLastErrorsByDocId({});
          return;
        }

        const batchIds = erroredDocIds.slice(0, MAX_DOCUMENT_ERRORS_BATCH_SIZE);
        for (const id of batchIds) {
          requestedErrorDocIdsRef.current.add(id);
        }

        return portalKbService
          .getDocumentErrors(workspaceId, batchIds)
          .catch(() => ({} as Record<string, DocumentError>))
          .then((nextErrors) => {
            if (controller.signal.aborted || reqSeq !== fetchSeqRef.current)
              return;
            setLastErrorsByDocId(nextErrors);
          });
      })
      .catch((err: unknown) => {
        if (
          controller.signal.aborted ||
          (err instanceof DOMException && err.name === "AbortError") ||
          reqSeq !== fetchSeqRef.current
        ) {
          return;
        }
        setError(
          err instanceof Error
            ? err.message
            : "Không thể tải danh sách tài liệu"
        );
      })
      .finally(() => {
        if (fetchAbortControllerRef.current === controller) {
          fetchAbortControllerRef.current = null;
        }
        if (reqSeq === fetchSeqRef.current) {
          setLoading(false);
        }
      });
  }, [isOwnerWithWorkspace, workspaceId]);

  const scheduleFetchDocuments = useCallback(() => {
    if (!isOwnerWithWorkspace || !isKbTabActiveRef.current) {
      return;
    }
    if (fetchDebounceTimerRef.current !== null) {
      clearTimeout(fetchDebounceTimerRef.current);
      fetchDebounceTimerRef.current = null;
    }
    const flush = () => {
      cancelScheduledFetch();
      void fetchDocumentsAsync();
    };
    fetchDebounceTimerRef.current = setTimeout(flush, FETCH_DEBOUNCE_MS);
    if (fetchMaxWaitTimerRef.current === null) {
      fetchMaxWaitTimerRef.current = setTimeout(flush, FETCH_MAX_WAIT_MS);
    }
  }, [isOwnerWithWorkspace, cancelScheduledFetch, fetchDocumentsAsync]);

  const scheduleFetchDocumentsRef = useRef(scheduleFetchDocuments);
  useEffect(() => {
    scheduleFetchDocumentsRef.current = scheduleFetchDocuments;
  }, [scheduleFetchDocuments]);

  const handleVisibleErroredDocIdsChange = useCallback(
    (visibleDocIds: string[]) => {
      if (!isOwnerWithWorkspace) {
        return;
      }
      const pendingIds = visibleDocIds
        .filter((id) => !requestedErrorDocIdsRef.current.has(id))
        .slice(0, MAX_DOCUMENT_ERRORS_BATCH_SIZE);
      if (pendingIds.length === 0) {
        return;
      }
      for (const id of pendingIds) {
        requestedErrorDocIdsRef.current.add(id);
      }
      const reqSeq = fetchSeqRef.current;
      void portalKbService
        .getDocumentErrors(workspaceId, pendingIds)
        .catch(() => ({} as Record<string, DocumentError>))
        .then((errors) => {
          if (reqSeq !== fetchSeqRef.current) return;
          if (Object.keys(errors).length === 0) return;
          setLastErrorsByDocId((prev) => ({ ...prev, ...errors }));
        });
    },
    [isOwnerWithWorkspace, workspaceId]
  );

  const fetchDocuments = useCallback(async () => {
    if (!isOwnerWithWorkspace) {
      return;
    }
    cancelScheduledFetch();
    setLoading(true);
    setError(null);
    await fetchDocumentsAsync();
  }, [isOwnerWithWorkspace, cancelScheduledFetch, fetchDocumentsAsync]);

  // Gate KB document fetching on the KB tab being active
  const docsFetchKey =
    isOwnerWithWorkspace && isKbTabActive ? `${userId}:${workspaceId}` : "";
  const [prevDocsFetchKey, setPrevDocsFetchKey] = useState(docsFetchKey);
  if (prevDocsFetchKey !== docsFetchKey) {
    setPrevDocsFetchKey(docsFetchKey);
    if (docsFetchKey) {
      setLoading(true);
      setError(null);
    }
  }

  useEffect(() => {
    if (!docsFetchKey) return;
    void fetchDocumentsAsync();
    return () => {
      cancelScheduledFetch();
      fetchAbortControllerRef.current?.abort();
      fetchAbortControllerRef.current = null;
    };
  }, [docsFetchKey, cancelScheduledFetch, fetchDocumentsAsync]);

  const getActiveSessionEvents = useCallback((): OperationEvent[] => {
    const active: OperationEvent[] = [];
    for (const [opId, opEv] of latestEventsByOpIdRef.current.entries()) {
      if (
        sessionActiveOpsRef.current.has(opId) &&
        isActiveOperationStatus(opEv.status)
      ) {
        active.push(opEv);
      }
    }
    return active;
  }, []);

  // Unified handler for incoming operation events (SSE + fallback batch polling)
  const handleOperationEvent = useCallback(
    (ev: OperationEvent) => {
      if (!workspaceId || ev.workspace_id !== workspaceId) {
        return;
      }

      const prevOpEv = latestEventsByOpIdRef.current.get(ev.op_id);
      const isNewerForOp = isNewerOperationEvent(ev, prevOpEv);
      if (isNewerForOp) {
        latestEventsByOpIdRef.current.set(ev.op_id, ev);
      }

      const prevDocEv = latestEventsByDocIdRef.current.get(ev.doc_id);
      const isNewerForDoc = isNewerOperationEvent(ev, prevDocEv);
      if (isNewerForDoc) {
        latestEventsByDocIdRef.current.set(ev.doc_id, ev);
      }

      setLatestOpsByDocId((prev) => {
        const existing = prev[ev.doc_id];
        if (!isNewerOperationEvent(ev, existing)) {
          return prev;
        }
        return {
          ...prev,
          [ev.doc_id]: ev,
        };
      });

      if (
        isNewerForOp &&
        isNewerForDoc &&
        (ev.document_entry || ev.doc_state || ev.version != null)
      ) {
        setDocuments((prev) =>
          applyOperationEventToDocuments(prev, ev, prevDocEv)
        );
      }

      const upperStatus = (ev.status || "").toUpperCase();
      const resolvedDocState = (
        ev.document_entry?.state ||
        ev.doc_state ||
        ""
      ).toUpperCase();
      if (
        isNewerForOp &&
        isNewerForDoc &&
        upperStatus === "FAILED" &&
        (ev.error || ev.document_entry?.has_error)
      ) {
        setLastErrorsByDocId((prev) => ({
          ...prev,
          [ev.doc_id]: {
            stage: ev.failed_stage || ev.stage,
            message: ev.error?.message || "Index tài liệu thất bại",
            at: ev.at,
          },
        }));
      } else if (
        isNewerForOp &&
        isNewerForDoc &&
        upperStatus === "SUCCEEDED" &&
        resolvedDocState === "ACTIVE"
      ) {
        setLastErrorsByDocId((prev) => {
          if (!(ev.doc_id in prev)) return prev;
          const next = { ...prev };
          delete next[ev.doc_id];
          return next;
        });
      }

      if (isActiveOperationStatus(ev.status)) {
        sessionActiveOpsRef.current.add(ev.op_id);
        if (upperStatus === "RUNNING") {
          const nextBanner = formatActiveOperationsBanner(
            getActiveSessionEvents(),
            ev
          );
          if (nextBanner) {
            setActiveOpBanner(nextBanner);
          }
        }
        return;
      }

      if (isTerminalOperationStatus(ev.status)) {
        setTrackedOpIds((prev) =>
          prev.includes(ev.op_id) ? prev.filter((id) => id !== ev.op_id) : prev
        );

        const wasObservedInSession = sessionActiveOpsRef.current.has(ev.op_id);
        if (
          wasObservedInSession &&
          !notifiedTerminalOpsRef.current.has(ev.op_id)
        ) {
          notifiedTerminalOpsRef.current.add(ev.op_id);
          sessionActiveOpsRef.current.delete(ev.op_id);
          const terminalBanner = formatTerminalOperationBanner(
            ev,
            sessionActiveOpsRef.current.size
          );
          pushAlert(terminalBanner.tone, terminalBanner.message);
          const remainingActive = getActiveSessionEvents();
          setActiveOpBanner(
            remainingActive.length > 0
              ? formatActiveOperationsBanner(remainingActive)
              : null
          );
          if (!sseConnectedRef.current || !ev.document_entry) {
            scheduleFetchDocuments();
          }
        }
      }
    },
    [workspaceId, getActiveSessionEvents, pushAlert, scheduleFetchDocuments]
  );

  const handleOperationEventRef = useRef(handleOperationEvent);
  useEffect(() => {
    handleOperationEventRef.current = handleOperationEvent;
  }, [handleOperationEvent]);

  // Real-time SSE subscription gated on (KB tab active || has tracked operations)
  const workspaceSessionKey = isOwnerWithWorkspace
    ? `${userId}:${workspaceId}`
    : "";
  const [prevWorkspaceSessionKey, setPrevWorkspaceSessionKey] =
    useState(workspaceSessionKey);
  if (prevWorkspaceSessionKey !== workspaceSessionKey) {
    setPrevWorkspaceSessionKey(workspaceSessionKey);
    if (workspaceSessionKey) {
      setLatestOpsByDocId({});
      setLastErrorsByDocId({});
      setTrackedOpIds([]);
      setActiveOpBanner(null);
      clearAlertToasts();
    }
  }

  useEffect(() => {
    if (!workspaceSessionKey) {
      return;
    }
    sessionActiveOpsRef.current.clear();
    notifiedTerminalOpsRef.current.clear();
    latestEventsByOpIdRef.current.clear();
    latestEventsByDocIdRef.current.clear();
    sseConnectedRef.current = false;

    return () => {
      sseConnectedRef.current = false;
    };
  }, [workspaceSessionKey]);

  const hasTrackedOps = trackedOpIds.length > 0;
  const sseEnabled = Boolean(workspaceSessionKey) && (isKbTabActive || hasTrackedOps);

  const { connected: sseConnected } = useSseSubscription({
    enabled: sseEnabled,
    subscriptionKey: workspaceSessionKey || null,
    subscribe: ({ signal, onOpen, onError, isActive }) =>
      portalKbService.subscribeWorkspaceEvents(
        workspaceId,
        (ev) => {
          if (isActive()) {
            handleOperationEventRef.current(ev);
          }
        },
        { signal, onOpen, onError }
      ),
    onOpen: () => {
      sseConnectedRef.current = true;
    },
    onReconnect: () => {
      scheduleFetchDocumentsRef.current();
    },
    onDisconnect: () => {
      sseConnectedRef.current = false;
    },
  });

  // Fallback batch polling ONLY while there are actively tracked in-flight operations,
  // SSE is disconnected, the browser tab is visible, and no previous poll batch is in flight.
  // Depends on `hasTrackedOps` (not `trackedOpIds`) so adding/completing ops does not restart the timer.
  useEffect(() => {
    if (!isOwnerWithWorkspace || !hasTrackedOps || sseConnected) {
      return;
    }

    return startVisibilityGuardedPoll(async () => {
      const currentOps = trackedOpIdsRef.current;
      if (currentOps.length === 0) {
        return;
      }
      try {
        const { operations, missing_op_ids } =
          await portalKbService.getOperationsBatch(workspaceId, currentOps);
        for (const ev of Object.values(operations)) {
          handleOperationEventRef.current(ev);
        }
        if (missing_op_ids.length > 0) {
          const missingSet = new Set(missing_op_ids);
          for (const id of missing_op_ids) {
            sessionActiveOpsRef.current.delete(id);
          }
          setTrackedOpIds((prev) => {
            const next = prev.filter((id) => !missingSet.has(id));
            return next.length === prev.length ? prev : next;
          });
        }
      } catch {
        // Keep tracked operations intact on transient network/server errors
      }
    }, FALLBACK_POLL_INTERVAL_MS);
  }, [isOwnerWithWorkspace, workspaceId, hasTrackedOps, sseConnected]);

  const trackNewOperation = useCallback(
    (handle: OperationHandle, initialMessage: string) => {
      // Handle race where SSE already delivered the terminal event before HTTP 202 returned
      const alreadySeen = latestEventsByOpIdRef.current.get(handle.op_id);
      if (alreadySeen && isTerminalOperationStatus(alreadySeen.status)) {
        if (!notifiedTerminalOpsRef.current.has(handle.op_id)) {
          notifiedTerminalOpsRef.current.add(handle.op_id);
          const terminalBanner = formatTerminalOperationBanner(
            alreadySeen,
            sessionActiveOpsRef.current.size
          );
          pushAlert(terminalBanner.tone, terminalBanner.message);
          if (!sseConnectedRef.current || !alreadySeen.document_entry) {
            scheduleFetchDocuments();
          }
        }
        return;
      }

      sessionActiveOpsRef.current.add(handle.op_id);
      setTrackedOpIds((prev) =>
        prev.includes(handle.op_id) ? prev : [...prev, handle.op_id]
      );
      const initialEvent = createInitialQueuedEvent(handle);
      if (isNewerOperationEvent(initialEvent, alreadySeen)) {
        latestEventsByOpIdRef.current.set(handle.op_id, initialEvent);
      }
      const prevDocEv = latestEventsByDocIdRef.current.get(handle.doc_id);
      if (isNewerOperationEvent(initialEvent, prevDocEv)) {
        latestEventsByDocIdRef.current.set(handle.doc_id, initialEvent);
      }
      setLatestOpsByDocId((prev) => {
        const existing = prev[handle.doc_id];
        if (!isNewerOperationEvent(initialEvent, existing)) {
          return prev;
        }
        return {
          ...prev,
          [handle.doc_id]: initialEvent,
        };
      });
      const activeEvents = getActiveSessionEvents();
      if (activeEvents.length > 1) {
        const summaryBanner = formatActiveOperationsBanner(
          activeEvents,
          initialEvent
        );
        if (summaryBanner) {
          setActiveOpBanner(summaryBanner);
        }
      } else {
        setActiveOpBanner({
          tone: "info",
          message: initialMessage,
        });
      }
      if (!sseConnectedRef.current) {
        scheduleFetchDocuments();
      }
    },
    [getActiveSessionEvents, pushAlert, scheduleFetchDocuments]
  );

  const waitForOperation = useCallback(
    async (opId: string, timeoutMs = 180000) => {
      const existing = latestEventsByOpIdRef.current.get(opId);
      if (existing && isTerminalOperationStatus(existing.status)) {
        return existing;
      }
      return portalKbService.waitForOperation(workspaceId, opId, {
        timeoutMs,
        onEvent: (ev) => handleOperationEventRef.current(ev),
      });
    },
    [workspaceId]
  );

  const dismissActiveOpBanner = useCallback(() => {
    setActiveOpBanner(null);
  }, []);

  const resetKbState = useCallback(() => {
    setDocuments([]);
    setLatestOpsByDocId({});
    setLastErrorsByDocId({});
    setTrackedOpIds([]);
    setActiveOpBanner(null);
    cancelScheduledFetch();
    fetchAbortControllerRef.current?.abort();
    fetchAbortControllerRef.current = null;
    sessionActiveOpsRef.current.clear();
    notifiedTerminalOpsRef.current.clear();
    latestEventsByOpIdRef.current.clear();
    latestEventsByDocIdRef.current.clear();
  }, [cancelScheduledFetch]);

  return {
    documents,
    latestOpsByDocId,
    lastErrorsByDocId,
    loading,
    error,
    setError,
    trackedOpIds,
    activeOpBanner,
    dismissActiveOpBanner,
    sseConnected,
    fetchDocuments,
    handleVisibleErroredDocIdsChange,
    trackNewOperation,
    waitForOperation,
    resetKbState,
  };
}
