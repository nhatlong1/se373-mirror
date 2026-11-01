"""Máy trạng thái ticket: chỉ cho phép các bước chuyển có trong bảng TRANSITIONS.

    open ──> in_progress <──> waiting_customer
                 │                  │
                 └──> resolved <────┘
                         │
                         ├──> closed          (hết vòng đời, không chuyển đi đâu nữa)
                         └──> in_progress     (nhân viên mở lại)

Agent (LLM) chỉ được đúng một bước: waiting_customer -> in_progress, khi khách đã gửi thông tin
nhân viên cần. resolved / closed chỉ nhân viên đặt (BizCare mục 3.6.a, de_tai_03 UC-04).
Code quyết định, không phải LLM: tool update_ticket luôn gọi với actor=AGENT.
"""

from __future__ import annotations

from tickets.schema import Actor, TicketStatus

S = TicketStatus
TRANSITIONS: dict[TicketStatus, frozenset[TicketStatus]] = {
    S.OPEN: frozenset({S.IN_PROGRESS}),
    S.IN_PROGRESS: frozenset({S.WAITING_CUSTOMER, S.RESOLVED}),
    S.WAITING_CUSTOMER: frozenset({S.IN_PROGRESS, S.RESOLVED}),
    S.RESOLVED: frozenset({S.CLOSED, S.IN_PROGRESS}),
    S.CLOSED: frozenset(),
}
AGENT_TRANSITIONS = frozenset({(S.WAITING_CUSTOMER, S.IN_PROGRESS)})
STAFF_ONLY = frozenset({S.RESOLVED, S.CLOSED})


def blocked_reason(
    current: TicketStatus, target: TicketStatus, actor: Actor
) -> str | None:
    """None nếu được chuyển; ngược lại là lý do bị chặn (ghi vào log / trace và báo LLM)."""
    if actor == Actor.AGENT and target in STAFF_ONLY:
        return f"Trợ lý không được tự đặt ticket sang '{target}'; chỉ nhân viên mới được giải quyết / đóng ticket."
    if target not in TRANSITIONS[current]:
        return f"Không thể chuyển ticket từ '{current}' sang '{target}'."
    if actor == Actor.AGENT and (current, target) not in AGENT_TRANSITIONS:
        return (
            f"Trợ lý không được chuyển ticket từ '{current}' sang '{target}'; trợ lý chỉ được chuyển "
            "waiting_customer -> in_progress sau khi khách đã gửi thông tin bổ sung."
        )
    return None
