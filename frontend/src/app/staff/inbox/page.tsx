"use client";

import React, { useCallback, useEffect, useRef, useState } from "react";
import { StaffAuthGate } from "@/components/staff/StaffAuthGate";
import { StaffTracePanel } from "@/components/staff/StaffTracePanel";
import { TicketDetailView } from "@/components/staff/TicketDetailView";
import { TicketQueue } from "@/components/staff/TicketQueue";
import { WorkspaceSwitcher } from "@/components/staff/WorkspaceSwitcher";
import { STAFF_UI_TEXT } from "@/config/constants";
import { authService } from "@/services/authService";
import { staffTicketService } from "@/services/staffTicketService";
import { User, WorkspaceInfo } from "@/types/auth";
import {
  StaffTicketDetailResponse,
  StaffTicketSummary,
  TicketPriority,
  TicketStatus,
} from "@/types/staffTicket";
import { AuroraBackground } from "@/components/ui/AuroraBackground";
import { SlidingTabs, SlidingTabItem } from "@/components/ui/SlidingTabs";
import { ToastItem, ToastStack } from "@/components/ui/ToastStack";
import { Spinner } from "@/components/ui/Spinner";

type InboxTab = "tickets" | "traces";

const INBOX_TABS: SlidingTabItem<InboxTab>[] = [
  { id: "tickets", label: STAFF_UI_TEXT.TAB_TICKETS },
  { id: "traces", label: STAFF_UI_TEXT.TAB_TRACES },
];

export default function StaffInboxPage() {
  const [auth, setAuth] = useState<{ user: User; workspaces: WorkspaceInfo[] } | null>(null);
  const [isCheckingSession, setIsCheckingSession] = useState(true);

  useEffect(() => {
    const user = authService.getCurrentUser();
    if (!user || (user.role !== "staff" && user.role !== "owner")) {
      setIsCheckingSession(false);
      return;
    }
    authService
      .getWorkspaces()
      .then((workspaces) => setAuth({ user, workspaces }))
      .catch(() => authService.clearSession())
      .finally(() => setIsCheckingSession(false));
  }, []);

  if (isCheckingSession) {
    return (
      <AuroraBackground className="grid place-items-center">
        <div className="flex items-center gap-2 rounded-2xl border border-slate-900/[0.08] bg-white/80 px-4 py-3 text-xs font-medium text-slate-600 shadow-glass backdrop-blur-md dark:border-white/[0.08] dark:bg-ink-900/85 dark:text-slate-400">
          <Spinner size="sm" />
          {STAFF_UI_TEXT.SESSION_CHECKING}
        </div>
      </AuroraBackground>
    );
  }

  if (!auth) {
    return (
      <StaffAuthGate
        onAuthenticated={(user, workspaces) => setAuth({ user, workspaces })}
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

  const [currentWorkspace, setCurrentWorkspace] = useState(initialWorkspace);
  const [isMockMode, setIsMockMode] = useState(false);
  const [activeTab, setActiveTab] = useState<InboxTab>("tickets");

  // Filters
  const [statusFilter, setStatusFilter] = useState<TicketStatus | null>(null);
  const [priorityFilter, setPriorityFilter] = useState<TicketPriority | null>(null);
  const [searchTerm, setSearchTerm] = useState("");
  const searchInputRef = useRef<HTMLInputElement | null>(null);

  // Data
  const [tickets, setTickets] = useState<StaffTicketSummary[]>([]);
  const [counts, setCounts] = useState<Partial<Record<TicketStatus, number>>>({});
  const [selectedTicketId, setSelectedTicketId] = useState<string | null>(null);
  const [detailResponse, setDetailResponse] = useState<StaffTicketDetailResponse | null>(null);
  const [traceConversation, setTraceConversation] = useState<string | null>(null);

  // Loading & Error States
  const [isLoadingList, setIsLoadingList] = useState(false);
  const [isLoadingDetail, setIsLoadingDetail] = useState(false);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [successMessage, setSuccessMessage] = useState<string | null>(null);

  // ⌘K / Ctrl+K focuses the queue search input.
  useEffect(() => {
    const handleShortcut = (event: KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        searchInputRef.current?.focus();
      }
    };
    window.addEventListener("keydown", handleShortcut);
    return () => window.removeEventListener("keydown", handleShortcut);
  }, []);

  // Sync mock service mode
  const handleToggleMock = (enabled: boolean) => {
    setIsMockMode(enabled);
    staffTicketService.setMockMode(enabled);
    loadTickets();
  };

  const handleWorkspaceChange = (ws: string) => {
    setCurrentWorkspace(ws);
    authService.setActiveWorkspaceId(ws);
    setSelectedTicketId(null);
    setDetailResponse(null);
    setTraceConversation(null);
  };

  // Load ticket list
  const loadTickets = useCallback(async () => {
    if (!currentWorkspace) return;
    setIsLoadingList(true);
    setErrorMessage(null);
    try {
      const res = await staffTicketService.listTickets(currentWorkspace, {
        status: statusFilter,
        priority: priorityFilter,
        search: searchTerm,
      });
      setTickets(res.tickets);
      setCounts(res.counts);

      // Select first ticket if none selected or current selected is not in list
      if (res.tickets.length > 0) {
        if (!selectedTicketId || !res.tickets.some((t) => t.ticket_id === selectedTicketId)) {
          setSelectedTicketId(res.tickets[0].ticket_id);
        }
      } else {
        setSelectedTicketId(null);
        setDetailResponse(null);
      }
    } catch (err: unknown) {
      setErrorMessage(err instanceof Error ? err.message : "Không thể tải danh sách ticket");
    } finally {
      setIsLoadingList(false);
    }
  }, [currentWorkspace, statusFilter, priorityFilter, searchTerm, selectedTicketId]);

  // Load selected ticket detail
  const loadDetail = useCallback(
    async (ticketId: string) => {
      setIsLoadingDetail(true);
      setErrorMessage(null);
      try {
        const data = await staffTicketService.getTicketDetail(currentWorkspace, ticketId);
        setDetailResponse(data);
      } catch (err: unknown) {
        setErrorMessage(err instanceof Error ? err.message : "Không thể tải chi tiết ticket");
        setDetailResponse(null);
      } finally {
        setIsLoadingDetail(false);
      }
    },
    [currentWorkspace]
  );

  // Initial load and filter change
  useEffect(() => {
    staffTicketService.setMockMode(isMockMode);
    loadTickets();
  }, [currentWorkspace, statusFilter, priorityFilter, isMockMode, loadTickets]);

  // When selected ticket changes
  useEffect(() => {
    if (selectedTicketId) {
      loadDetail(selectedTicketId);
    }
  }, [selectedTicketId, loadDetail]);

  const refreshTicket = async () => {
    if (!selectedTicketId) return;
    await loadTickets();
    await loadDetail(selectedTicketId);
  };

  // Handle transition
  const handleTransition = async (
    targetStatus: TicketStatus,
    note: string,
    notifyCustomer: boolean
  ) => {
    if (!selectedTicketId) return;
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
        `Đã chuyển trạng thái ticket ${updated.ticket_id} sang '${updated.status}' thành công.`
      );
      await refreshTicket();
    } catch (err: unknown) {
      setErrorMessage(err instanceof Error ? err.message : "Thao tác trạng thái thất bại");
    } finally {
      setIsSubmitting(false);
    }
  };

  const handleReply = async (message: string, notifyCustomer: boolean) => {
    if (!selectedTicketId) return;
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
      await refreshTicket();
    } catch (err: unknown) {
      setErrorMessage(err instanceof Error ? err.message : "Không gửi được phản hồi");
    } finally {
      setIsSubmitting(false);
    }
  };

  const handleOpenTrace = () => {
    const conversationId = detailResponse?.ticket.conversation_id;
    if (!conversationId) {
      setErrorMessage(STAFF_UI_TEXT.NO_CONVERSATION);
      return;
    }
    setTraceConversation(conversationId);
    setActiveTab("traces");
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

  return (
    <AuroraBackground className="h-screen" contentClassName="h-full">
      <div className="flex h-full flex-col overflow-hidden">
        {/* Top Bar: Workspace Switcher, user, mock mode */}
        <WorkspaceSwitcher
          currentWorkspace={currentWorkspace}
          workspaces={workspaces}
          user={user}
          onWorkspaceChange={handleWorkspaceChange}
          onLogout={onLogout}
          isMockMode={isMockMode}
          onToggleMockMode={handleToggleMock}
          onNotify={(tone, message) => {
            if (tone === "success") {
              setSuccessMessage(message);
            } else {
              setErrorMessage(message);
            }
          }}
        />

        {/* Tabs: I1–I4 tickets / I5 agent runs */}
        <div className="border-b border-slate-900/[0.08] bg-white/60 px-4 backdrop-blur-md dark:border-white/[0.08] dark:bg-ink-900/50">
          <SlidingTabs<InboxTab>
            tabs={INBOX_TABS}
            activeId={activeTab}
            onChange={setActiveTab}
            ariaLabel={STAFF_UI_TEXT.TAB_ARIA_LABEL}
            className="py-1"
          />
        </div>

        <ToastStack toasts={toasts} onDismiss={handleToastDismiss} />

        {activeTab === "traces" ? (
          <div className="flex-1 overflow-hidden">
            <StaffTracePanel
              workspaceId={currentWorkspace}
              initialConversation={traceConversation}
            />
          </div>
        ) : (
          /* Main Split-View Area */
          <div className="flex flex-1 overflow-hidden">
            {/* Left column: Ticket Queue */}
            <div className="h-full w-full flex-shrink-0 md:w-[380px] lg:w-[420px]">
              <TicketQueue
                tickets={tickets}
                selectedTicketId={selectedTicketId}
                onSelectTicket={setSelectedTicketId}
                statusFilter={statusFilter}
                onStatusFilterChange={setStatusFilter}
                priorityFilter={priorityFilter}
                onPriorityFilterChange={setPriorityFilter}
                searchTerm={searchTerm}
                onSearchChange={setSearchTerm}
                isLoading={isLoadingList}
                counts={counts}
                searchInputRef={searchInputRef}
              />
            </div>

            {/* Right column: Ticket Detail + Actions + Trace */}
            <div className="hidden h-full flex-1 overflow-hidden md:flex">
              <TicketDetailView
                detailResponse={detailResponse}
                isLoading={isLoadingDetail}
                isSubmitting={isSubmitting}
                onTransition={handleTransition}
                onReply={handleReply}
                onOpenTrace={handleOpenTrace}
              />
            </div>
          </div>
        )}
      </div>
    </AuroraBackground>
  );
}
