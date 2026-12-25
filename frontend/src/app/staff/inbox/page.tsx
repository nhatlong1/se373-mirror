"use client";

import React, { useCallback, useEffect, useId, useMemo, useRef, useState, useSyncExternalStore } from "react";
import { StaffAuthGate } from "@/components/staff/StaffAuthGate";
import { StaffReviewsPanel } from "@/components/staff/StaffReviewsPanel";
import { TicketDetailView } from "@/components/staff/TicketDetailView";
import { TicketQueue } from "@/components/staff/TicketQueue";
import { WorkspaceSwitcher } from "@/components/staff/WorkspaceSwitcher";
import { STAFF_UI_TEXT } from "@/config/constants";
import { authService } from "@/services/authService";
import { staffReviewService } from "@/services/staffReviewService";
import { staffTicketService } from "@/services/staffTicketService";
import { User, WorkspaceInfo } from "@/types/auth";
import {
  StaffTicketDetailResponse,
  StaffTicketSummary,
  STATUS_LABELS_VI,
  TicketPriority,
  TicketStatus,
} from "@/types/staffTicket";
import { AuroraBackground } from "@/components/ui/AuroraBackground";
import { Button } from "@/components/ui/Button";
import { SlideDrawer } from "@/components/ui/SlideDrawer";
import {
  SlidingTabs,
  SlidingTabItem,
  getSlidingTabId,
  getSlidingTabPanelId,
} from "@/components/ui/SlidingTabs";
import { SkipLink } from "@/components/ui/SkipLink";
import { ToastItem, ToastStack } from "@/components/ui/ToastStack";
import { Spinner } from "@/components/ui/Spinner";
import { cn } from "@/utils";
import { startVisibilityGuardedPoll } from "@/utils/visibilityPoll";

type InboxTab = "tickets" | "reviews";
const DESKTOP_BREAKPOINT_QUERY = "(min-width: 768px)";
const TICKET_PAGE_SIZE = 50;
const SEARCH_DEBOUNCE_MS = 300;
const emptySubscribe = () => () => {};

function isAbortError(err: unknown): boolean {
  return (
    (err instanceof DOMException && err.name === "AbortError") ||
    (err instanceof Error && err.name === "AbortError")
  );
}

function isInboxTab(value: string | null): value is InboxTab {
  return value === "tickets" || value === "reviews";
}

function getUrlInboxTab(): InboxTab | null {
  const tab = new URLSearchParams(window.location.search).get("tab");
  return isInboxTab(tab) ? tab : null;
}

export default function StaffInboxPage() {
  const [auth, setAuth] = useState<{ user: User; workspaces: WorkspaceInfo[] } | null>(null);
  const isHydrated = useSyncExternalStore(emptySubscribe, () => true, () => false);
  const token = isHydrated ? authService.getToken() : null;
  const storedUser = isHydrated ? authService.getCurrentUser() : null;
  const hasStoredSession = Boolean(
    token && (!storedUser || storedUser.role === "staff" || storedUser.role === "owner")
  );
  const [sessionResolved, setSessionResolved] = useState(false);

  useEffect(() => {
    if (!hasStoredSession) return;
    let cancelled = false;
    Promise.all([authService.getMe(), authService.getWorkspaces()])
      .then(([liveUser, workspaces]) => {
        if (cancelled) return;
        if (liveUser.role === "staff" || liveUser.role === "owner") {
          setAuth({ user: liveUser, workspaces });
        } else {
          authService.clearSession();
        }
      })
      .catch(() => {
        if (!cancelled) authService.clearSession();
      })
      .finally(() => {
        if (!cancelled) setSessionResolved(true);
      });
    return () => {
      cancelled = true;
    };
  }, [hasStoredSession]);

  const isCheckingSession = !isHydrated || (hasStoredSession && !sessionResolved);

  if (isCheckingSession) {
    return (
      <AuroraBackground className="grid place-items-center">
        <main id="main-content" tabIndex={-1} className="focus:outline-none">
          <h1 className="sr-only">Hộp thư nhân viên BizCare</h1>
          <div className="flex items-center gap-2.5 text-[13px] text-ink-soft" role="status">
            <Spinner size="sm" decorative />
            {STAFF_UI_TEXT.SESSION_CHECKING}
          </div>
        </main>
      </AuroraBackground>
    );
  }

  if (!auth) {
    return (
      <StaffAuthGate
        onAuthenticated={(user, workspaces) => {
          setAuth({ user, workspaces });
        }}
      />
    );
  }

  return (
    <StaffInboxContent
      user={auth.user}
      workspaces={auth.workspaces}
      onLogout={async () => {
        await authService.logout();
        setAuth(null);
      }}
    />
  );
}

function StaffInboxContent({
  user,
  workspaces,
  onLogout,
}: {
  user: User;
  workspaces: WorkspaceInfo[];
  onLogout: () => void | Promise<void>;
}) {
  const initialWorkspace =
    workspaces.find((ws) => ws.workspace_id === authService.getActiveWorkspaceId())?.workspace_id ||
    workspaces[0]?.workspace_id ||
    "";

  const tabsIdPrefix = useId();
  const [currentWorkspace, setCurrentWorkspace] = useState(initialWorkspace);
  const [selectedTab, setSelectedTab] = useState<InboxTab | null>(null);
  const urlTab = useSyncExternalStore(emptySubscribe, getUrlInboxTab, () => null);
  const activeTab: InboxTab = selectedTab ?? urlTab ?? "tickets";
  const [pendingReviewCount, setPendingReviewCount] = useState(0);
  const [reviewSseConnected, setReviewSseConnected] = useState(false);
  const [reviewEventVersion, setReviewEventVersion] = useState(0);

  // Filters
  const [statusFilter, setStatusFilter] = useState<TicketStatus | null>(null);
  const [priorityFilter, setPriorityFilter] = useState<TicketPriority | null>(null);
  const [searchTerm, setSearchTerm] = useState("");
  const [debouncedSearchTerm, setDebouncedSearchTerm] = useState("");
  const searchDebounceTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const searchInputRef = useRef<HTMLInputElement | null>(null);
  const reviewSearchInputRef = useRef<HTMLInputElement | null>(null);

  // Data
  const [tickets, setTickets] = useState<StaffTicketSummary[]>([]);
  const [offset, setOffset] = useState(0);
  const [totalTickets, setTotalTickets] = useState(0);
  const [counts, setCounts] = useState<Partial<Record<TicketStatus, number>>>({});
  const listReqSeqRef = useRef(0);
  const listAbortControllerRef = useRef<AbortController | null>(null);
  const [selectedTicketId, setSelectedTicketId] = useState<string | null>(null);
  const selectedTicketIdRef = useRef<string | null>(null);
  const [detailResponse, setDetailResponse] = useState<StaffTicketDetailResponse | null>(null);
  const [isDesktop, setIsDesktop] = useState(true);
  const [mobileDetailOpen, setMobileDetailOpen] = useState(false);

  useEffect(() => {
    selectedTicketIdRef.current = selectedTicketId;
  }, [selectedTicketId]);

  // Track the 768px split-pane breakpoint safely after hydration.
  useEffect(() => {
    if (typeof window === "undefined" || typeof window.matchMedia !== "function") {
      return;
    }
    const mq = window.matchMedia(DESKTOP_BREAKPOINT_QUERY);
    const syncViewport = (matches: boolean) => {
      setIsDesktop(matches);
      if (matches) {
        setMobileDetailOpen(false);
      }
    };
    syncViewport(mq.matches);

    const handleChange = (event: MediaQueryListEvent) => {
      syncViewport(event.matches);
    };
    if (typeof mq.addEventListener === "function") {
      mq.addEventListener("change", handleChange);
      return () => mq.removeEventListener("change", handleChange);
    }
    mq.addListener(handleChange);
    return () => mq.removeListener(handleChange);
  }, []);

  // Loading & Error States
  const [isLoadingList, setIsLoadingList] = useState(false);
  const [isLoadingDetail, setIsLoadingDetail] = useState(false);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const isSubmittingRef = useRef(false);
  const [listError, setListError] = useState<string | null>(null);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [successMessage, setSuccessMessage] = useState<string | null>(null);

  useEffect(() => {
    isSubmittingRef.current = isSubmitting;
  }, [isSubmitting]);

  // ⌘K / Ctrl+K focuses the active tab's search input.
  useEffect(() => {
    const handleShortcut = (event: KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        if (activeTab === "reviews") {
          reviewSearchInputRef.current?.focus();
        } else {
          searchInputRef.current?.focus();
        }
      }
    };
    window.addEventListener("keydown", handleShortcut);
    return () => window.removeEventListener("keydown", handleShortcut);
  }, [activeTab]);

  const clearPendingSearchDebounce = () => {
    if (searchDebounceTimerRef.current !== null) {
      clearTimeout(searchDebounceTimerRef.current);
      searchDebounceTimerRef.current = null;
    }
  };

  useEffect(() => {
    return () => {
      if (searchDebounceTimerRef.current !== null) {
        clearTimeout(searchDebounceTimerRef.current);
        searchDebounceTimerRef.current = null;
      }
    };
  }, []);

  const handleWorkspaceChange = (ws: string) => {
    clearPendingSearchDebounce();
    setCurrentWorkspace(ws);
    authService.setActiveWorkspaceId(ws);
    setSearchTerm("");
    setDebouncedSearchTerm("");
    setOffset(0);
    setTotalTickets(0);
    setSelectedTicketId(null);
    setMobileDetailOpen(false);
    setDetailResponse(null);
    setPendingReviewCount(0);
  };

  const handleStatusFilterChange = (status: TicketStatus | null) => {
    setStatusFilter(status);
    setOffset(0);
  };

  const handlePriorityFilterChange = (priority: TicketPriority | null) => {
    setPriorityFilter(priority);
    setOffset(0);
  };

  const handleSearchChange = (search: string) => {
    setSearchTerm(search);
    clearPendingSearchDebounce();
    if (search === "") {
      setDebouncedSearchTerm("");
      setOffset(0);
      return;
    }
    searchDebounceTimerRef.current = setTimeout(() => {
      searchDebounceTimerRef.current = null;
      setDebouncedSearchTerm(search);
      setOffset(0);
    }, SEARCH_DEBOUNCE_MS);
  };

  const handlePageChange = (nextOffset: number) => {
    setOffset(Math.max(0, nextOffset));
  };

  const handleTabChange = (tab: InboxTab) => {
    setSelectedTab(tab);
    if (tab !== "tickets") {
      setMobileDetailOpen(false);
    }
    const url = new URL(window.location.href);
    if (tab === "tickets") url.searchParams.delete("tab");
    else url.searchParams.set("tab", tab);
    window.history.replaceState(null, "", url.toString());
  };

  const handleSelectTicket = (ticketId: string) => {
    setSelectedTicketId(ticketId);
    if (!isDesktop) {
      setMobileDetailOpen(true);
    }
  };

  // Shared workspace-level SSE subscription for staff reviews (feeds both badge and StaffReviewsPanel).
  useEffect(() => {
    if (!currentWorkspace || typeof staffReviewService.subscribeEvents !== "function") {
      return;
    }

    const controller = new AbortController();
    let reconnectTimer: ReturnType<typeof setTimeout> | null = null;
    let isDisposed = false;

    const scheduleReconnect = () => {
      if (isDisposed || controller.signal.aborted) return;
      if (reconnectTimer !== null) {
        clearTimeout(reconnectTimer);
      }
      reconnectTimer = setTimeout(() => {
        reconnectTimer = null;
        connect();
      }, 3000);
    };

    const connect = () => {
      if (isDisposed || controller.signal.aborted) return;
      Promise.resolve(
        staffReviewService.subscribeEvents(
          currentWorkspace,
          (ev) => {
            if (isDisposed) return;
            setPendingReviewCount(ev.pending);
            if (ev.type === "review_created" || ev.type === "review_decided") {
              setReviewEventVersion((v) => v + 1);
            }
          },
          {
            signal: controller.signal,
            onOpen: () => {
              if (!isDisposed) {
                setReviewSseConnected(true);
              }
            },
            onError: () => {
              if (!isDisposed) {
                setReviewSseConnected(false);
              }
            },
          }
        )
      ).finally(() => {
          if (!isDisposed) {
            setReviewSseConnected(false);
          }
          scheduleReconnect();
        });
    };

    connect();

    return () => {
      isDisposed = true;
      setReviewSseConnected(false);
      if (reconnectTimer !== null) {
        clearTimeout(reconnectTimer);
      }
      controller.abort();
    };
  }, [currentWorkspace]);

  // Fallback badge polling ONLY when on the tickets tab AND the workspace review SSE stream is disconnected.
  useEffect(() => {
    if (!currentWorkspace || activeTab !== "tickets" || reviewSseConnected) return;
    let cancelled = false;
    const stop = startVisibilityGuardedPoll(
      () =>
        staffReviewService
          .count(currentWorkspace)
          .then((res) => {
            if (!cancelled) setPendingReviewCount(res.pending);
          })
          .catch(() => {}),
      15000,
      { immediate: true }
    );
    return () => {
      cancelled = true;
      stop();
    };
  }, [currentWorkspace, activeTab, reviewSseConnected]);

  const inboxTabs = useMemo<SlidingTabItem<InboxTab>[]>(
    () => [
      { id: "tickets", label: STAFF_UI_TEXT.TAB_TICKETS },
      {
        id: "reviews",
        label: (
          <span className="inline-flex items-center gap-1.5">
            <span>{STAFF_UI_TEXT.TAB_REVIEWS}</span>
            {pendingReviewCount > 0 && (
              <span
                aria-label={`${pendingReviewCount} phản hồi chờ duyệt`}
                className="inline-flex min-w-[18px] items-center justify-center rounded-full border border-status-high/30 bg-status-high/15 px-1.5 py-0.5 font-mono text-[10px] font-semibold leading-none text-status-high tabular-nums"
              >
                {pendingReviewCount}
              </span>
            )}
          </span>
        ),
      },
    ],
    [pendingReviewCount]
  );

  // Load ticket list (async-only core so effects never call setState synchronously)
  const fetchTicketsAsync = useCallback(
    (options?: { silent?: boolean }) => {
      if (!currentWorkspace) return Promise.resolve<StaffTicketSummary[] | undefined>(undefined);
      const silent = options?.silent ?? false;
      if (silent && listAbortControllerRef.current !== null) {
        return Promise.resolve<StaffTicketSummary[] | undefined>(undefined);
      }
      listAbortControllerRef.current?.abort();
      const controller = new AbortController();
      listAbortControllerRef.current = controller;
      const seq = ++listReqSeqRef.current;
      return staffTicketService
        .listTickets(
          currentWorkspace,
          {
            status: statusFilter,
            priority: priorityFilter,
            search: debouncedSearchTerm,
            limit: TICKET_PAGE_SIZE,
            offset,
          },
          { signal: controller.signal }
        )
        .then((res) => {
          if (controller.signal.aborted || seq !== listReqSeqRef.current) return undefined;
          const resolvedTotal = typeof res.total === "number" ? res.total : res.tickets.length;
          const lastValidOffset =
            resolvedTotal > 0
              ? Math.floor((resolvedTotal - 1) / TICKET_PAGE_SIZE) * TICKET_PAGE_SIZE
              : 0;
          if (offset > lastValidOffset) {
            setListError(null);
            setTotalTickets(resolvedTotal);
            setCounts(res.counts);
            setOffset(lastValidOffset);
            return res.tickets;
          }

          setListError(null);
          setTickets(res.tickets);
          setTotalTickets(resolvedTotal);
          setCounts(res.counts);

          const currentSelected = selectedTicketIdRef.current;
          const stillInList =
            currentSelected !== null &&
            res.tickets.some((ticket) => ticket.ticket_id === currentSelected);
          if (!stillInList) {
            setMobileDetailOpen(false);
          }

          // Keep the current selection when it is still in the filtered list; otherwise
          // move to the first ticket. Using a functional update keeps `loadTickets`
          // independent of `selectedTicketId`, so selecting a ticket does not refetch
          // the whole queue (which caused the list to flash and re-animate).
          setSelectedTicketId((previous) => {
            if (previous && res.tickets.some((ticket) => ticket.ticket_id === previous)) {
              return previous;
            }
            return res.tickets[0]?.ticket_id ?? null;
          });
          if (res.tickets.length === 0) {
            setDetailResponse(null);
          }
          return res.tickets;
        })
        .catch((err: unknown) => {
          if (controller.signal.aborted || isAbortError(err) || seq !== listReqSeqRef.current) {
            return undefined;
          }
          if (!silent) {
            const message = err instanceof Error ? err.message : "Không thể tải danh sách ticket";
            setListError(message);
            setErrorMessage(message);
          }
          return [] as StaffTicketSummary[];
        })
        .finally(() => {
          if (listAbortControllerRef.current === controller) {
            listAbortControllerRef.current = null;
          }
          if (seq === listReqSeqRef.current && !silent) {
            setIsLoadingList(false);
          }
        });
    },
    [currentWorkspace, statusFilter, priorityFilter, debouncedSearchTerm, offset]
  );

  const fetchTicketsRef = useRef(fetchTicketsAsync);
  useEffect(() => {
    fetchTicketsRef.current = fetchTicketsAsync;
  }, [fetchTicketsAsync]);

  const loadTickets = useCallback(
    async (options?: { silent?: boolean }) => {
      if (!currentWorkspace) return;
      if (!options?.silent) {
        setIsLoadingList(true);
        setErrorMessage(null);
      }
      return fetchTicketsAsync(options);
    },
    [currentWorkspace, fetchTicketsAsync]
  );

  const ticketListKey = currentWorkspace
    ? `${currentWorkspace}\0${statusFilter ?? ""}\0${priorityFilter ?? ""}\0${debouncedSearchTerm}\0${offset}`
    : "";
  const [prevTicketListKey, setPrevTicketListKey] = useState("");
  if (ticketListKey && prevTicketListKey !== ticketListKey) {
    setPrevTicketListKey(ticketListKey);
    setIsLoadingList(true);
    setErrorMessage(null);
  }

  // Load selected ticket detail (async-only core so effects never call setState synchronously)
  const fetchDetailAsync = useCallback(
    (ticketId: string) => {
      return staffTicketService
        .getTicketDetail(currentWorkspace, ticketId)
        .then((data) => {
          setDetailResponse(data);
        })
        .catch((err: unknown) => {
          setErrorMessage(err instanceof Error ? err.message : "Không thể tải chi tiết ticket");
          setDetailResponse(null);
        })
        .finally(() => {
          setIsLoadingDetail(false);
        });
    },
    [currentWorkspace]
  );

  const loadDetail = useCallback(
    async (ticketId: string) => {
      setIsLoadingDetail(true);
      setErrorMessage(null);
      await fetchDetailAsync(ticketId);
    },
    [fetchDetailAsync]
  );

  const detailKey = selectedTicketId ? `${currentWorkspace}\0${selectedTicketId}` : "";
  const [prevDetailKey, setPrevDetailKey] = useState("");
  if (prevDetailKey !== detailKey) {
    setPrevDetailKey(detailKey);
    if (selectedTicketId) {
      setIsLoadingDetail(true);
      setErrorMessage(null);
    } else {
      setDetailResponse(null);
    }
  }

  // Initial load and filter change
  useEffect(() => {
    void fetchTicketsAsync();
    return () => {
      if (listAbortControllerRef.current) {
        listAbortControllerRef.current.abort();
        listAbortControllerRef.current = null;
      }
    };
  }, [fetchTicketsAsync]);

  // Silent background polling every 15s for the ticket list, guarded against hidden tab, submissions, and overlapping fetches.
  useEffect(() => {
    if (!currentWorkspace || activeTab !== "tickets") return;
    return startVisibilityGuardedPoll(() => {
      if (isSubmittingRef.current || listAbortControllerRef.current !== null) {
        return;
      }
      return fetchTicketsRef.current({ silent: true });
    }, 15000);
  }, [currentWorkspace, activeTab]);

  // When selected ticket changes
  useEffect(() => {
    if (selectedTicketId) {
      void fetchDetailAsync(selectedTicketId);
    }
  }, [selectedTicketId, fetchDetailAsync]);

  const refreshQueue = async () => {
    const currentSelected = selectedTicketIdRef.current;
    const refreshed = await loadTickets();
    if (currentSelected && refreshed?.some((t) => t.ticket_id === currentSelected)) {
      await loadDetail(currentSelected);
    }
  };

  // Handle transition
  const handleTransition = async (
    targetStatus: TicketStatus,
    note: string,
    notifyCustomer: boolean
  ): Promise<boolean> => {
    if (!selectedTicketId) return false;
    setIsSubmitting(true);
    setErrorMessage(null);
    setSuccessMessage(null);

    try {
      const updated = await staffTicketService.transitionTicket(
        currentWorkspace,
        selectedTicketId,
        targetStatus,
        note,
        notifyCustomer
      );

      setSuccessMessage(
        `Đã chuyển trạng thái ticket ${updated.ticket_id} sang "${STATUS_LABELS_VI[updated.status] ?? updated.status}".`
      );
      await refreshQueue();
      return true;
    } catch (err: unknown) {
      setErrorMessage(err instanceof Error ? err.message : "Thao tác trạng thái thất bại");
      return false;
    } finally {
      setIsSubmitting(false);
    }
  };

  const handleReply = async (message: string, notifyCustomer: boolean): Promise<boolean> => {
    if (!selectedTicketId) return false;
    setIsSubmitting(true);
    setErrorMessage(null);
    setSuccessMessage(null);
    try {
      await staffTicketService.replyToTicket(
        currentWorkspace,
        selectedTicketId,
        message,
        notifyCustomer
      );
      setSuccessMessage(STAFF_UI_TEXT.REPLY_SENT);
      await refreshQueue();
      return true;
    } catch (err: unknown) {
      setErrorMessage(err instanceof Error ? err.message : "Không gửi được phản hồi");
      return false;
    } finally {
      setIsSubmitting(false);
    }
  };

  const toasts: ToastItem[] = [];
  if (errorMessage) {
    toasts.push({ id: `staff-error-${errorMessage}`, tone: "error", message: errorMessage });
  }
  if (successMessage) {
    toasts.push({
      id: `staff-success-${successMessage}`,
      tone: "success",
      message: successMessage,
    });
  }

  const handleToastDismiss = (id: string) => {
    if (id.startsWith("staff-error-")) {
      setErrorMessage(null);
    } else if (id.startsWith("staff-success-")) {
      setSuccessMessage(null);
    }
  };

  const selectedTicket = tickets.find((t) => t.ticket_id === selectedTicketId) ?? null;
  const drawerTitle =
    detailResponse?.ticket.ticket_id ?? selectedTicket?.ticket_id ?? "Chi tiết ticket";
  const drawerSubtitle = detailResponse?.ticket.summary ?? selectedTicket?.summary;
  const drawerAriaLabel = selectedTicketId
    ? `Chi tiết ticket ${selectedTicketId}`
    : "Chi tiết ticket";

  return (
    <AuroraBackground className="h-screen overflow-hidden" contentClassName="h-full">
      <div className="flex h-full min-h-0 flex-col overflow-hidden">
        <SkipLink />
        {/* Top Bar: Workspace Switcher + user */}
        <WorkspaceSwitcher
          currentWorkspace={currentWorkspace}
          workspaces={workspaces}
          user={user}
          onWorkspaceChange={handleWorkspaceChange}
          onLogout={onLogout}
          onNotify={(tone, message) => {
            if (tone === "success") {
              setSuccessMessage(message);
            } else {
              setErrorMessage(message);
            }
          }}
        />

        {/* Tabs: ticket queue / review queue */}
        <div className="shrink-0 border-b border-edgeHair bg-surface px-5 sm:px-6">
          <SlidingTabs<InboxTab>
            tabs={inboxTabs}
            activeId={activeTab}
            onChange={handleTabChange}
            ariaLabel={STAFF_UI_TEXT.TAB_ARIA_LABEL}
            idPrefix={tabsIdPrefix}
          />
        </div>

        <ToastStack toasts={toasts} onDismiss={handleToastDismiss} />

        <main
          id="main-content"
          tabIndex={-1}
          className={cn(
            "flex min-h-0 flex-1 overflow-hidden focus:outline-none",
            activeTab === "reviews" && "flex-col"
          )}
        >
          {activeTab === "reviews" ? (
            <div
              role="tabpanel"
              id={getSlidingTabPanelId(tabsIdPrefix, "reviews")}
              aria-labelledby={getSlidingTabId(tabsIdPrefix, "reviews")}
              tabIndex={0}
              className="flex min-h-0 flex-1 flex-col overflow-hidden focus-visible:outline-none"
            >
            <StaffReviewsPanel
              key={currentWorkspace}
              workspaceId={currentWorkspace}
              sseConnected={reviewSseConnected}
              sseEventVersion={reviewEventVersion}
              searchInputRef={reviewSearchInputRef}
              onNotify={(tone, message) => {
                if (tone === "success") {
                  setSuccessMessage(message);
                } else {
                  setErrorMessage(message);
                }
              }}
              onPendingCountChange={setPendingReviewCount}
              emptyAction={
                <Button variant="outline" size="sm" onClick={() => handleTabChange("tickets")}>
                  Xem hàng đợi Ticket →
                </Button>
              }
            />
            </div>
          ) : (
            /* Main Split-View Area */
            <div
              role="tabpanel"
              id={getSlidingTabPanelId(tabsIdPrefix, "tickets")}
              aria-labelledby={getSlidingTabId(tabsIdPrefix, "tickets")}
              tabIndex={0}
              className="flex min-h-0 flex-1 overflow-hidden focus-visible:outline-none"
            >
              {(!detailResponse || (!isDesktop && !(mobileDetailOpen && selectedTicketId !== null))) && (
                <h1 className="sr-only">Hộp thư nhân viên — Hàng đợi Ticket</h1>
              )}
              {/* Left column: Ticket Queue */}
              <div className="flex h-full min-h-0 w-full flex-shrink-0 flex-col md:w-[328px] lg:w-[344px]">
                <TicketQueue
                  tickets={tickets}
                  selectedTicketId={selectedTicketId}
                  onSelectTicket={handleSelectTicket}
                  statusFilter={statusFilter}
                  onStatusFilterChange={handleStatusFilterChange}
                  priorityFilter={priorityFilter}
                  onPriorityFilterChange={handlePriorityFilterChange}
                  searchTerm={searchTerm}
                  onSearchChange={handleSearchChange}
                  isLoading={isLoadingList}
                  counts={counts}
                  searchInputRef={searchInputRef}
                  onRefresh={refreshQueue}
                  errorMessage={listError}
                  totalCount={totalTickets}
                  offset={offset}
                  pageSize={TICKET_PAGE_SIZE}
                  onPageChange={handlePageChange}
                />
              </div>

              {/* Right column on desktop (>=768px) or full-width SlideDrawer below 768px */}
              {isDesktop ? (
                <div className="hidden h-full min-h-0 min-w-0 flex-1 flex-col overflow-hidden md:flex">
                  <TicketDetailView
                    detailResponse={detailResponse}
                    isLoading={isLoadingDetail}
                    isSubmitting={isSubmitting}
                    onTransition={handleTransition}
                    onReply={handleReply}
                  />
                </div>
              ) : (
                <SlideDrawer
                  isOpen={mobileDetailOpen && selectedTicketId !== null}
                  onClose={() => setMobileDetailOpen(false)}
                  title={drawerTitle}
                  subtitle={drawerSubtitle}
                  ariaLabel={drawerAriaLabel}
                  maxWidthClassName="max-w-full"
                  bodyClassName="p-0"
                >
                  <TicketDetailView
                    detailResponse={detailResponse}
                    isLoading={isLoadingDetail}
                    isSubmitting={isSubmitting}
                    onTransition={handleTransition}
                    onReply={handleReply}
                  />
                </SlideDrawer>
              )}
            </div>
          )}
        </main>
      </div>
    </AuroraBackground>
  );
}
