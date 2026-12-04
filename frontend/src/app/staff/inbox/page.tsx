"use client";

import React, { useCallback, useEffect, useState } from "react";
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

type InboxTab = "tickets" | "traces";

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
      .catch(() => authService.logout())
      .finally(() => setIsCheckingSession(false));
  }, []);

  if (isCheckingSession) {
    return (
      <main className="flex min-h-screen items-center justify-center bg-zinc-100 text-xs text-zinc-500 dark:bg-zinc-950">
        {STAFF_UI_TEXT.SESSION_CHECKING}
      </main>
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
      onLogout={() => {
        authService.logout();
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
  onLogout: () => void;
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

  return (
    <div className="flex flex-col h-screen w-full bg-zinc-100 dark:bg-zinc-950 text-zinc-900 dark:text-zinc-100 overflow-hidden font-sans">
      {/* Top Bar: Workspace Switcher, user, mock mode */}
      <WorkspaceSwitcher
        currentWorkspace={currentWorkspace}
        workspaces={workspaces}
        user={user}
        onWorkspaceChange={handleWorkspaceChange}
        onLogout={onLogout}
        isMockMode={isMockMode}
        onToggleMockMode={handleToggleMock}
      />

      {/* Tabs: I1–I4 tickets / I5 agent runs */}
      <div className="flex items-center gap-1 px-4 py-2 bg-white dark:bg-zinc-900 border-b border-zinc-200 dark:border-zinc-800">
        {(
          [
            { id: "tickets" as const, label: STAFF_UI_TEXT.TAB_TICKETS },
            { id: "traces" as const, label: STAFF_UI_TEXT.TAB_TRACES },
          ]
        ).map((tab) => (
          <button
            key={tab.id}
            type="button"
            onClick={() => setActiveTab(tab.id)}
            className={`px-3 py-1.5 rounded-md text-xs font-semibold transition-colors ${
              activeTab === tab.id
                ? "bg-blue-600 text-white shadow-sm"
                : "text-zinc-600 dark:text-zinc-400 hover:bg-zinc-100 dark:hover:bg-zinc-800"
            }`}
          >
            {tab.label}
          </button>
        ))}
      </div>

      {/* Notifications banner */}
      {errorMessage && (
        <div className="px-4 py-2 bg-red-500/10 border-b border-red-500/20 text-red-600 dark:text-red-400 text-xs flex items-center justify-between">
          <span>⚠️ {errorMessage}</span>
          <button
            onClick={() => setErrorMessage(null)}
            className="text-xs font-bold hover:underline"
          >
            Đóng
          </button>
        </div>
      )}
      {successMessage && (
        <div className="px-4 py-2 bg-emerald-500/10 border-b border-emerald-500/20 text-emerald-600 dark:text-emerald-400 text-xs flex items-center justify-between">
          <span>✓ {successMessage}</span>
          <button
            onClick={() => setSuccessMessage(null)}
            className="text-xs font-bold hover:underline"
          >
            Đóng
          </button>
        </div>
      )}

      {activeTab === "traces" ? (
        <div className="flex-1 overflow-hidden">
          <StaffTracePanel
            workspaceId={currentWorkspace}
            initialConversation={traceConversation}
          />
        </div>
      ) : (
        /* Main Split-View Area */
        <div className="flex-1 flex overflow-hidden">
          {/* Left column: Ticket Queue */}
          <div className="w-full md:w-[380px] lg:w-[420px] flex-shrink-0 h-full">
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
            />
          </div>

          {/* Right column: Ticket Detail + Actions + Trace */}
          <div className="hidden md:flex flex-1 h-full overflow-hidden">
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
  );
}
