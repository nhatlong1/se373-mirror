/**
 * Staff Ticket Service integrating with FastAPI backend and Mock fallback (BizCare §5.3, §6).
 */

import { ENV } from "@/config/env";
import { buildAuthHeaders, parseApiError } from "./apiClient";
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

export interface ListTicketsOptions {
  signal?: AbortSignal;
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
    params: ListTicketsParams = {},
    options?: ListTicketsOptions
  ): Promise<TicketListResult> {
    if (this.useMock) {
      if (options?.signal?.aborted) {
        throw new DOMException("Aborted", "AbortError");
      }
      const allTickets = getMockTickets(workspaceId, params);
      const offset = params.offset ?? 0;
      const tickets =
        params.limit !== undefined
          ? allTickets.slice(offset, offset + params.limit)
          : offset > 0
          ? allTickets.slice(offset)
          : allTickets;
      return { tickets, total: allTickets.length, counts: {} };
    }

    const query = new URLSearchParams();
    if (params.status) query.append("status", params.status);
    if (params.priority) query.append("priority", params.priority);
    if (params.search) query.append("search", params.search);
    if (params.limit !== undefined) query.append("limit", String(params.limit));
    if (params.offset !== undefined) query.append("offset", String(params.offset));

    const url = `${ENV.API_BASE_URL}/api/v1/staff/tickets?${query.toString()}`;

    const res = await fetch(url, {
      method: "GET",
      headers: buildAuthHeaders(workspaceId),
      signal: options?.signal,
    });

    if (!res.ok) {
      throw new Error(await parseApiError(res, "Lỗi khi tải danh sách ticket"));
    }

    const data = await res.json();
    return {
      tickets: data.tickets || [],
      total: data.total ?? 0,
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
      headers: buildAuthHeaders(workspaceId),
    });

    if (!res.ok) {
      throw new Error(await parseApiError(res, "Không tìm thấy ticket"));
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
      headers: buildAuthHeaders(workspaceId, { json: true }),
      body: JSON.stringify({
        target_status: targetStatus,
        note: note?.trim() || null,
        notify_customer: notifyCustomer,
      }),
    });

    if (!res.ok) {
      throw new Error(await parseApiError(res, "Thao tác trạng thái không hợp lệ"));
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
      headers: buildAuthHeaders(workspaceId, { json: true }),
      body: JSON.stringify({
        message: message.trim(),
        notify_customer: notifyCustomer,
      }),
    });

    if (!res.ok) {
      throw new Error(await parseApiError(res, "Không gửi được phản hồi cho khách"));
    }

    return await res.json();
  }
}

export const staffTicketService = new StaffTicketService();

