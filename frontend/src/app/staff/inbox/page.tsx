"use client";

import React, { useCallback, useEffect, useState } from "react";
import { TicketDetailView } from "@/components/staff/TicketDetailView";
import { TicketQueue } from "@/components/staff/TicketQueue";
import { WorkspaceSwitcher } from "@/components/staff/WorkspaceSwitcher";
import { staffTicketService } from "@/services/staffTicketService";
import {
  StaffTicketDetailResponse,
  StaffTicketSummary,
  TicketPriority,
  TicketStatus,
} from "@/types/staffTicket";

export default function StaffInboxPage() {
  const [currentWorkspace, setCurrentWorkspace] = useState("moc-mien-florist");
  const [isMockMode, setIsMockMode] = useState(false);

  // Filters
  const [statusFilter, setStatusFilter] = useState<TicketStatus | null>(null);
  const [priorityFilter, setPriorityFilter] = useState<TicketPriority | null>(null);
  const [searchTerm, setSearchTerm] = useState("");

  // Data
  const [tickets, setTickets] = useState<StaffTicketSummary[]>([]);
  const [selectedTicketId, setSelectedTicketId] = useState<string | null>(null);
  const [detailResponse, setDetailResponse] = useState<StaffTicketDetailResponse | null>(null);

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

  // Load ticket list
  const loadTickets = useCallback(async () => {
    setIsLoadingList(true);
    setErrorMessage(null);
    try {
      const res = await staffTicketService.listTickets(currentWorkspace, {
        status: statusFilter,
        priority: priorityFilter,
        search: searchTerm,
      });
      setTickets(res.tickets);

      // Select first ticket if none selected or current selected is not in list
      if (res.tickets.length > 0) {
        if (!selectedTicketId || !res.tickets.some((t) => t.ticket_id === selectedTicketId)) {
          setSelectedTicketId(res.tickets[0].ticket_id);
        }
      } else {
        setSelectedTicketId(null);
        setDetailResponse(null);
      }
    } catch (err: any) {
      setErrorMessage(err?.message || "Không thể tải danh sách ticket");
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
      } catch (err: any) {
        setErrorMessage(err?.message || "Không thể tải chi tiết ticket");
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

      // Refresh list & detail
      await loadTickets();
      await loadDetail(selectedTicketId);
    } catch (err: any) {
      setErrorMessage(err?.message || "Thao tác trạng thái thất bại");
    } finally {
      setIsSubmitting(false);
    }
  };

  return (
    <div className="flex flex-col h-screen w-full bg-zinc-100 dark:bg-zinc-950 text-zinc-900 dark:text-zinc-100 overflow-hidden font-sans">
      {/* Top Bar: Workspace Switcher & Mock Mode */}
      <WorkspaceSwitcher
        currentWorkspace={currentWorkspace}
        onWorkspaceChange={(ws) => {
          setCurrentWorkspace(ws);
          setSelectedTicketId(null);
          setDetailResponse(null);
        }}
        isMockMode={isMockMode}
        onToggleMockMode={handleToggleMock}
      />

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

      {/* Main Split-View Area */}
      <div className="flex-1 flex overflow-hidden">
        {/* Left column: Ticket Queue (40% max 440px) */}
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
          />
        </div>

        {/* Right column: Ticket Detail + Actions + Trace */}
        <div className="hidden md:flex flex-1 h-full overflow-hidden">
          <TicketDetailView
            detailResponse={detailResponse}
            isLoading={isLoadingDetail}
            isSubmitting={isSubmitting}
            onTransition={handleTransition}
          />
        </div>
      </div>
    </div>
  );
}

