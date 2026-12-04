/**
 * Staff Ticket Service integrating with FastAPI backend and Mock fallback (BizCare §5.3, §6).
 */

import { ENV } from "@/config/env";
import { authService } from "./authService";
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

export interface TicketListResult {
  tickets: StaffTicketSummary[];
  total: number;
  counts: Partial<Record<TicketStatus, number>>;
}

function headers(workspaceId: string, json = false): Record<string, string> {
  const result: Record<string, string> = { "X-Workspace-ID": workspaceId };
  if (json) result["Content-Type"] = "application/json";
  const token = authService.getToken();
  if (token) result["Authorization"] = `Bearer ${token}`;
  return result;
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
  ): Promise<TicketListResult> {
    if (this.useMock) {
      const tickets = getMockTickets(workspaceId, params);
      return { tickets, total: tickets.length, counts: {} };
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
      headers: headers(workspaceId),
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
      counts: data.counts || {},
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
      headers: headers(workspaceId),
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
      headers: headers(workspaceId, true),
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

  async replyToTicket(
    workspaceId: string,
    ticketId: string,
    message: string,
    notifyCustomer: boolean = true
  ): Promise<{ ticket: StaffTicketDetail; message: string }> {
    if (this.useMock) {
      const { ticket } = getMockTicketDetail(workspaceId, ticketId);
      const now = new Date().toISOString();
      ticket.history = [
        ...ticket.history,
        { at: now, actor: "staff", action: "replied", note: message.trim() },
      ];
      ticket.updated_at = now;
      return { ticket, message: "Đã gửi phản hồi (mock)." };
    }

    const url = `${ENV.API_BASE_URL}/api/v1/staff/tickets/${ticketId}/reply`;
    const res = await fetch(url, {
      method: "POST",
      headers: headers(workspaceId, true),
      body: JSON.stringify({
        message: message.trim(),
        notify_customer: notifyCustomer,
      }),
    });

    if (!res.ok) {
      const errJson = await res.json().catch(() => ({}));
      const detail =
        errJson?.error?.detail ||
        errJson?.detail?.message ||
        errJson?.detail ||
        "Không gửi được phản hồi cho khách";
      throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
    }

    return await res.json();
  }
}

export const staffTicketService = new StaffTicketService();

