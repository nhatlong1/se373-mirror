/**
 * Mock Staff Tickets Dataset & In-Memory Service for Checkpoint 01/11 Demo (DoD §3).
 */

import {
  ALLOWED_STAFF_TRANSITIONS,
  AgentTraceData,
  StaffTicketDetail,
  StaffTicketDetailResponse,
  StaffTicketSummary,
  TicketPriority,
  TicketStatus,
} from "@/types/staffTicket";

const INITIAL_MOCK_TICKETS: StaffTicketDetail[] = [
  // 1. Mộc Miên Florist Tickets
  {
    ticket_id: "TK-MM-001",
    workspace_id: "moc-mien-florist",
    category: "health_safety",
    priority: "urgent",
    priority_reason: "Khách phản ánh dị ứng mẩn đỏ sau khi nhận hoa",
    summary: "Khách dị ứng phấn hoa sau khi nhận bó hoa MM10001",
    details: "Khách gọi đến hotline báo sau khi cắm bó hoa hồng Ecuador thì bị nổi mẩn ngứa ở hai cổ tay. Cần nhân viên gọi lại hỗ trợ đổi loại hoa không mùi và xử lý gấp.",
    related_order_or_booking: "MM10001",
    status: "open",
    status_label: "received, waiting for staff",
    customer_ref: "0912345678",
    customer_phone: "0912 xxx 678",
    verified_customer_info: {
      customer_phone: "0912 xxx 678",
      order_or_booking: "MM10001",
      customer_name: "Nguyễn Văn An",
    },
    conversation_id: "conv-mm-001",
    run_id: "run-mm-001",
    created_at: new Date(Date.now() - 35 * 60 * 1000).toISOString(),
    updated_at: new Date(Date.now() - 35 * 60 * 1000).toISOString(),
    history: [
      {
        at: new Date(Date.now() - 35 * 60 * 1000).toISOString(),
        actor: "agent",
        action: "created",
        note: "Tạo ticket từ hội thoại: khách khiếu nại dị ứng phấn hoa MM10001",
      },
    ],
  },
  {
    ticket_id: "TK-MM-002",
    workspace_id: "moc-mien-florist",
    category: "order_problem",
    priority: "high",
    priority_reason: "Đơn giao trễ giờ tổ chức lễ tân gia",
    summary: "Đơn MM10002 giao trễ 45 phút chưa có shipper liên hệ",
    details: "Khách đặt giỏ hoa mừng tân gia giao trước 10h sáng. Đến 10h45 khách nhắn hỏi vẫn chưa thấy shipper. Khách yêu cầu thúc giục vận chuyển gấp.",
    related_order_or_booking: "MM10002",
    status: "in_progress",
    status_label: "staff is working on it",
    customer_ref: "0987654321",
    customer_phone: "0987 xxx 321",
    verified_customer_info: {
      customer_phone: "0987 xxx 321",
      order_or_booking: "MM10002",
      delivery_address_masked: "144/9 [ĐỊA CHỈ], Cần Thơ",
    },
    conversation_id: "conv-mm-002",
    run_id: "run-mm-002",
    created_at: new Date(Date.now() - 2 * 60 * 60 * 1000).toISOString(),
    updated_at: new Date(Date.now() - 25 * 60 * 1000).toISOString(),
    history: [
      {
        at: new Date(Date.now() - 2 * 60 * 60 * 1000).toISOString(),
        actor: "agent",
        action: "created",
      },
      {
        at: new Date(Date.now() - 25 * 60 * 1000).toISOString(),
        actor: "staff",
        action: "status_changed",
        from_status: "open",
        to_status: "in_progress",
        note: "Đã liên hệ với đội shipper đối tác để kiểm tra lộ trình.",
      },
    ],
  },
  {
    ticket_id: "TK-MM-003",
    workspace_id: "moc-mien-florist",
    category: "billing",
    priority: "normal",
    priority_reason: "Yêu cầu xuất hoá đơn đỏ công ty",
    summary: "Yêu cầu xuất hoá đơn VAT cho đơn hàng MM10003",
    details: "Khách hàng muốn cung cấp thông tin pháp nhân để tiệm xuất hoá đơn điện tử cho đơn hoa chúc mừng đối tác 1.800.000đ.",
    related_order_or_booking: "MM10003",
    status: "waiting_customer",
    status_label: "waiting for more information from the customer",
    customer_ref: "0903112233",
    customer_phone: "0903 xxx 233",
    verified_customer_info: {
      customer_phone: "0903 xxx 233",
      order_or_booking: "MM10003",
    },
    conversation_id: "conv-mm-003",
    run_id: "run-mm-003",
    created_at: new Date(Date.now() - 6 * 60 * 60 * 1000).toISOString(),
    updated_at: new Date(Date.now() - 1 * 60 * 60 * 1000).toISOString(),
    history: [
      {
        at: new Date(Date.now() - 6 * 60 * 60 * 1000).toISOString(),
        actor: "agent",
        action: "created",
      },
      {
        at: new Date(Date.now() - 1 * 60 * 60 * 1000).toISOString(),
        actor: "staff",
        action: "status_changed",
        from_status: "in_progress",
        to_status: "waiting_customer",
        note: "Đã nhắn khách gửi Mã số thuế và email nhận hoá đơn.",
      },
    ],
  },
  {
    ticket_id: "TK-MM-004",
    workspace_id: "moc-mien-florist",
    category: "refund_return",
    priority: "normal",
    priority_reason: "Giao sai màu hoa",
    summary: "Bó hoa hồng MM10004 giao sai tone màu pastel sang đỏ tươi",
    details: "Khách gửi ảnh qua Zalo chứng minh tone màu thực tế khác mẫu đã chọn. Nhân viên đã tặng voucher 20% và gửi bó hoa bù.",
    related_order_or_booking: "MM10004",
    status: "resolved",
    status_label: "resolved by staff",
    customer_ref: "0938445566",
    customer_phone: "0938 xxx 566",
    verified_customer_info: {
      customer_phone: "0938 xxx 566",
      order_or_booking: "MM10004",
    },
    conversation_id: "conv-mm-004",
    run_id: "run-mm-004",
    created_at: new Date(Date.now() - 18 * 60 * 60 * 1000).toISOString(),
    updated_at: new Date(Date.now() - 2 * 60 * 60 * 1000).toISOString(),
    history: [
      {
        at: new Date(Date.now() - 18 * 60 * 60 * 1000).toISOString(),
        actor: "agent",
        action: "created",
      },
      {
        at: new Date(Date.now() - 10 * 60 * 60 * 1000).toISOString(),
        actor: "staff",
        action: "status_changed",
        from_status: "open",
        to_status: "in_progress",
      },
      {
        at: new Date(Date.now() - 2 * 60 * 60 * 1000).toISOString(),
        actor: "staff",
        action: "status_changed",
        from_status: "in_progress",
        to_status: "resolved",
        note: "Đã giao lại hoa thay thế và khách đồng ý nghiệm thu.",
      },
      {
        at: new Date(Date.now() - 2 * 60 * 60 * 1000).toISOString(),
        actor: "staff",
        action: "customer_notified",
        note: "P2-T9 customer notification dispatched: status is now resolved",
      },
    ],
  },
  {
    ticket_id: "TK-MM-005",
    workspace_id: "moc-mien-florist",
    category: "other",
    priority: "low",
    priority_reason: "Hỏi tư vấn chăm sóc hoa",
    summary: "Hướng dẫn bảo quản hoa baby sấy khô không bị mốc ẩm",
    details: "Khách hỏi cách giữ hoa baby khô trong phòng máy lạnh mùa mưa.",
    status: "closed",
    status_label: "closed and archived",
    customer_ref: "0918776655",
    customer_phone: "0918 xxx 655",
    verified_customer_info: {
      customer_phone: "0918 xxx 655",
    },
    conversation_id: "conv-mm-005",
    run_id: "run-mm-005",
    created_at: new Date(Date.now() - 48 * 60 * 60 * 1000).toISOString(),
    updated_at: new Date(Date.now() - 24 * 60 * 60 * 1000).toISOString(),
    history: [
      {
        at: new Date(Date.now() - 48 * 60 * 60 * 1000).toISOString(),
        actor: "agent",
        action: "created",
      },
      {
        at: new Date(Date.now() - 24 * 60 * 60 * 1000).toISOString(),
        actor: "staff",
        action: "status_changed",
        from_status: "resolved",
        to_status: "closed",
        note: "Khách xác nhận đã nhận hướng dẫn và hài lòng.",
      },
    ],
  },

  // 2. Iron Việt Fitness Tickets (Tenant Isolation)
  {
    ticket_id: "TK-IV-001",
    workspace_id: "iron-viet-fitness",
    category: "booking_change",
    priority: "high",
    priority_reason: "Huấn luyện viên không đến ca tập sáng",
    summary: "HLV cá nhân vắng mặt ở buổi tập 7h sáng BKS20001",
    details: "Hội viên đến phòng tập lúc 6h55 nhưng HLV phụ trách không có mặt và không gọi trước. Khách yêu cầu bù buổi tập và hoàn điểm cọc.",
    related_order_or_booking: "BKS20001",
    status: "open",
    status_label: "received, waiting for staff",
    customer_ref: "0901234567",
    customer_phone: "0901 xxx 567",
    verified_customer_info: {
      customer_phone: "0901 xxx 567",
      order_or_booking: "BKS20001",
      membership_tier: "VIP Gold",
    },
    conversation_id: "conv-iv-001",
    run_id: "run-iv-001",
    created_at: new Date(Date.now() - 45 * 60 * 1000).toISOString(),
    updated_at: new Date(Date.now() - 45 * 60 * 1000).toISOString(),
    history: [
      {
        at: new Date(Date.now() - 45 * 60 * 1000).toISOString(),
        actor: "agent",
        action: "created",
        note: "Agent nhận diện khiếu nại dịch vụ phòng tập và tạo ticket.",
      },
    ],
  },
  {
    ticket_id: "TK-IV-002",
    workspace_id: "iron-viet-fitness",
    category: "account_data",
    priority: "normal",
    priority_reason: "Kích hoạt mã thẻ hội viên",
    summary: "Thẻ hội viên gia hạn 3 tháng chưa mở cổng quẹt vân tay",
    details: "Hội viên đã chuyển khoản gia hạn 3.500.000đ nhưng cổng check-in báo thẻ hết hạn.",
    related_order_or_booking: "MS30002",
    status: "in_progress",
    status_label: "staff is working on it",
    customer_ref: "0945678901",
    customer_phone: "0945 xxx 901",
    verified_customer_info: {
      customer_phone: "0945 xxx 901",
      order_or_booking: "MS30002",
    },
    conversation_id: "conv-iv-002",
    run_id: "run-iv-002",
    created_at: new Date(Date.now() - 3 * 60 * 60 * 1000).toISOString(),
    updated_at: new Date(Date.now() - 1 * 60 * 60 * 1000).toISOString(),
    history: [
      {
        at: new Date(Date.now() - 3 * 60 * 60 * 1000).toISOString(),
        actor: "agent",
        action: "created",
      },
      {
        at: new Date(Date.now() - 1 * 60 * 60 * 1000).toISOString(),
        actor: "staff",
        action: "status_changed",
        from_status: "open",
        to_status: "in_progress",
        note: "Lễ tân đang cập nhật hạn dùng trên phần mềm quản lý cửa tự động.",
      },
    ],
  },
];

const MOCK_TRACES: Record<string, AgentTraceData> = {
  "run-mm-001": {
    run_id: "run-mm-001",
    workspace_id: "moc-mien-florist",
    conversation_id: "conv-mm-001",
    started_at: new Date(Date.now() - 36 * 60 * 1000).toISOString(),
    finished_at: new Date(Date.now() - 35 * 60 * 1000).toISOString(),
    latency_ms: 1240,
    tokens_prompt: 420,
    tokens_completion: 145,
    ungrounded_facts_count: 0,
    tools_called: [
      {
        name: "get_order",
        arguments: { phone: "0912345678", order_id: "MM10001" },
        result_status: "ok",
      },
      {
        name: "create_ticket",
        arguments: {
          category: "health_safety",
          priority: "urgent",
          summary: "Khách dị ứng phấn hoa sau khi nhận hoa MM10001",
        },
        result_status: "done",
      },
    ],
    verified_info: {
      order_code: "MM10001",
      customer_phone: "0912 xxx 678",
      customer_name: "Nguyễn Văn An",
    },
  },
  "run-mm-002": {
    run_id: "run-mm-002",
    workspace_id: "moc-mien-florist",
    conversation_id: "conv-mm-002",
    started_at: new Date(Date.now() - 121 * 60 * 1000).toISOString(),
    finished_at: new Date(Date.now() - 120 * 60 * 1000).toISOString(),
    latency_ms: 980,
    tokens_prompt: 350,
    tokens_completion: 110,
    ungrounded_facts_count: 0,
    tools_called: [
      {
        name: "get_order",
        arguments: { phone: "0987654321", order_id: "MM10002" },
        result_status: "ok",
      },
      {
        name: "create_ticket",
        arguments: {
          category: "order_problem",
          priority: "high",
          summary: "Đơn MM10002 giao trễ 45 phút",
        },
        result_status: "done",
      },
    ],
  },
  "run-iv-001": {
    run_id: "run-iv-001",
    workspace_id: "iron-viet-fitness",
    conversation_id: "conv-iv-001",
    started_at: new Date(Date.now() - 46 * 60 * 1000).toISOString(),
    finished_at: new Date(Date.now() - 45 * 60 * 1000).toISOString(),
    latency_ms: 1150,
    tokens_prompt: 380,
    tokens_completion: 120,
    ungrounded_facts_count: 0,
    tools_called: [
      {
        name: "get_booking",
        arguments: { phone: "0901234567", booking_id: "BKS20001" },
        result_status: "ok",
      },
      {
        name: "create_ticket",
        arguments: {
          category: "booking_change",
          priority: "high",
          summary: "HLV không có mặt ở buổi tập 7h sáng",
        },
        result_status: "done",
      },
    ],
  },
};

// In-memory mutable state for the session
let mockTickets: StaffTicketDetail[] = [...INITIAL_MOCK_TICKETS];

export function getMockTickets(
  workspaceId: string,
  options?: {
    status?: TicketStatus | null;
    priority?: TicketPriority | null;
    search?: string | null;
  }
): StaffTicketSummary[] {
  let list = mockTickets.filter((t) => t.workspace_id === workspaceId);

  if (options?.status) {
    list = list.filter((t) => t.status === options.status);
  }
  if (options?.priority) {
    list = list.filter((t) => t.priority === options.priority);
  }
  if (options?.search && options.search.trim()) {
    const q = options.search.toLowerCase().trim();
    list = list.filter(
      (t) =>
        t.ticket_id.toLowerCase().includes(q) ||
        t.summary.toLowerCase().includes(q) ||
        t.details.toLowerCase().includes(q) ||
        t.customer_phone.includes(q) ||
        (t.related_order_or_booking && t.related_order_or_booking.toLowerCase().includes(q))
    );
  }

  const rank: Record<TicketPriority, number> = { urgent: 3, high: 2, normal: 1, low: 0 };
  list = [...list].sort(
    (a, b) =>
      rank[b.priority] - rank[a.priority] ||
      new Date(b.updated_at).getTime() - new Date(a.updated_at).getTime()
  );

  return list.map((t) => ({
    ticket_id: t.ticket_id,
    workspace_id: t.workspace_id,
    category: t.category,
    priority: t.priority,
    priority_reason: t.priority_reason,
    summary: t.summary,
    status: t.status,
    status_label: t.status_label,
    customer_ref: t.customer_ref,
    customer_phone: t.customer_phone,
    related_order_or_booking: t.related_order_or_booking,
    created_at: t.created_at,
    updated_at: t.updated_at,
  }));
}

export function getMockTicketDetail(
  workspaceId: string,
  ticketId: string
): StaffTicketDetailResponse {
  const ticket = mockTickets.find(
    (t) => t.ticket_id === ticketId && t.workspace_id === workspaceId
  );
  if (!ticket) {
    throw new Error(`Ticket '${ticketId}' not found in workspace '${workspaceId}'`);
  }
  const trace = ticket.run_id ? MOCK_TRACES[ticket.run_id] : null;
  return {
    ticket,
    agent_trace: trace,
  };
}

export function transitionMockTicket(
  workspaceId: string,
  ticketId: string,
  targetStatus: TicketStatus,
  note?: string,
  notifyCustomer: boolean = true
): StaffTicketDetail {
  const ticket = mockTickets.find(
    (t) => t.ticket_id === ticketId && t.workspace_id === workspaceId
  );
  if (!ticket) {
    throw new Error(`Ticket '${ticketId}' not found in workspace '${workspaceId}'`);
  }

  // State machine enforcement
  const allowed = ALLOWED_STAFF_TRANSITIONS[ticket.status] || [];
  if (!allowed.includes(targetStatus)) {
    throw new Error(
      `INVALID_TRANSITION: Staff cannot transition ticket from '${ticket.status}' to '${targetStatus}'. Allowed: ${allowed.join(", ") || "none"}`
    );
  }

  const now = new Date().toISOString();
  const fromStatus = ticket.status;
  ticket.status = targetStatus;
  ticket.updated_at = now;

  if (note && note.trim()) {
    ticket.history.push({
      at: now,
      actor: "staff",
      action: "note",
      note: note.trim(),
    });
  }

  ticket.history.push({
    at: now,
    actor: "staff",
    action: "status_changed",
    from_status: fromStatus,
    to_status: targetStatus,
  });

  if (notifyCustomer) {
    ticket.history.push({
      at: now,
      actor: "staff",
      action: "customer_notified",
      note: `P2-T9 customer notification dispatched: status is now ${targetStatus}`,
    });
  }

  return ticket;
}

