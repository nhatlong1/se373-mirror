/**
 * Staff Ticket Service integrating with FastAPI backend and Mock fallback (BizCare §5.3, §6).
 */

import { ENV } from "@/config/env";
import {
  StaffTicketDetail,
  StaffTicketDetailResponse,
  StaffTicketSummary,
  TicketPriority,
  TicketStatus,
} from "@/types/staffTicket";
import {
  getMockTicketDetail,
  getMockTickets,
  transitionMockTicket,
} from "./mockStaffTickets";

export interface ListTicketsParams {
  status?: TicketStatus | null;
  priority?: TicketPriority | null;
  search?: string | null;
  limit?: number;
  offset?: number;
}

export class StaffTicketService {
  private useMock: boolean;

  constructor(useMock?: boolean) {
    this.useMock = useMock ?? ENV.USE_MOCK;
  }

  setMockMode(enabled: boolean) {
    this.useMock = enabled;
  }

  isMockMode(): boolean {
    return this.useMock;
  }

  async listTickets(
    workspaceId: string,
    params: ListTicketsParams = {}
  ): Promise<{ tickets: StaffTicketSummary[]; total: number }> {
    if (this.useMock) {
      const tickets = getMockTickets(workspaceId, params);
      return { tickets, total: tickets.length };
    }

    const query = new URLSearchParams();
    if (params.status) query.append("status", params.status);
    if (params.priority) query.append("priority", params.priority);
    if (params.search) query.append("search", params.search);
    if (params.limit) query.append("limit", String(params.limit));
    if (params.offset) query.append("offset", String(params.offset));

    const url = `${ENV.API_BASE_URL}/api/v1/staff/tickets?${query.toString()}`;

    const res = await fetch(url, {
      method: "GET",
      headers: {
        "Content-Type": "application/json",
        "X-Workspace-ID": workspaceId,
      },
    });

    if (!res.ok) {
      const errJson = await res.json().catch(() => ({}));
      const detail = errJson?.error?.detail || errJson?.detail || "Lỗi khi tải danh sách ticket";
      throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
    }

    const data = await res.json();
    return {
      tickets: data.tickets || [],
      total: data.total || 0,
    };
  }

  async getTicketDetail(
    workspaceId: string,
    ticketId: string
  ): Promise<StaffTicketDetailResponse> {
    if (this.useMock) {
      return getMockTicketDetail(workspaceId, ticketId);
    }

    const url = `${ENV.API_BASE_URL}/api/v1/staff/tickets/${ticketId}`;
    const res = await fetch(url, {
      method: "GET",
      headers: {
        "Content-Type": "application/json",
        "X-Workspace-ID": workspaceId,
      },
    });

    if (!res.ok) {
      const errJson = await res.json().catch(() => ({}));
      const detail = errJson?.error?.detail || errJson?.detail || "Không tìm thấy ticket";
      throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
    }

    return await res.json();
  }

  async transitionTicket(
    workspaceId: string,
    ticketId: string,
    targetStatus: TicketStatus,
    note?: string,
    notifyCustomer: boolean = true
  ): Promise<StaffTicketDetail> {
    if (this.useMock) {
      return transitionMockTicket(
        workspaceId,
        ticketId,
        targetStatus,
        note,
        notifyCustomer
      );
    }

    const url = `${ENV.API_BASE_URL}/api/v1/staff/tickets/${ticketId}/transition`;
    const res = await fetch(url, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-Workspace-ID": workspaceId,
      },
      body: JSON.stringify({
        target_status: targetStatus,
        note: note?.trim() || null,
        notify_customer: notifyCustomer,
      }),
    });

    if (!res.ok) {
      const errJson = await res.json().catch(() => ({}));
      const detail =
        errJson?.error?.detail ||
        errJson?.detail?.message ||
        errJson?.detail ||
        "Thao tác trạng thái không hợp lệ";
      throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
    }

    const data = await res.json();
    return data.ticket;
  }
}

export const staffTicketService = new StaffTicketService();

