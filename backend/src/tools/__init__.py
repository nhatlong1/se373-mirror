"""UC-03 agent tools: ONE tool set shared by every business, with no business-specific code.

Each tool calls the endpoint of the same name in the Business API standard (business_api/, docs/business-api/).
What differs between businesses (labels, sample codes, services, custom fields, which tools are enabled) is read from /meta.
Shared text helpers live in utils/text.py; PII masking (pii_mask) lives in utils/pii_mask.py.

    get_order, get_booking            lookups; code + phone must match (identity.py)
    list_available_slots, check_stock public data
    create / reschedule / cancel_booking  writes; must pass the confirmation gate (confirmation.py)
    create / get / list / update_ticket   UC-04 tickets stored by BizCare (ticket_service.py,
                                          ticket_rules.py, ticket_store.py; schema: schemas/ticket.py)

Usage in the graph (on every customer message):

    gate = ConfirmationGate(                                                 # created once
        PendingActionStore("data/pending_actions.db"), checkpointer=checkpointer
    )
    guard = IdentityGuard("data/identity_attempts.db")                       # created once
    service = ToolService(load_workspace(workspace_id), gate, guard)
    ctx = TurnContext(workspace_id, conversation_id, turn_id, customer_message, run_id)
    outcome = service.answer_pending(ctx)   # before the LLM: is the customer answering a pending write proposal?
    tools = build_tools(ctx, service) + build_ticket_tools(ctx, default_ticket_service())

After the LLM drafts its reply: find_ungrounded_facts(reply, tool_outputs) blocks made-up information.
"""

from tools.confirmation import (
    ConfirmationGate,
    PendingAction,
    PendingActionStore,
    PendingWrite,
    ReplyOutcome,
    TurnContext,
    classify_confirmation,
    confirmation_question,
)
from tools.grounding import find_ungrounded_facts, grounding_evidence
from tools.identity import IdentityGuard, VerificationAttempt
from tools.langchain_tools import (
    TICKET_TOOLS,
    UC03_TOOLS,
    build_ticket_tools,
    build_tools,
)
from tools.result import ToolResult
from tools.service import ToolService
from tools.ticket_service import (
    InvalidTransition,
    TicketService,
    default_ticket_service,
)
from tools.ticket_store import TicketStore, TicketStoreUnavailable
from tools.workspace import Workspace, WorkspaceUnavailable, load_workspace

__all__ = [
    "TICKET_TOOLS",
    "UC03_TOOLS",
    "ConfirmationGate",
    "IdentityGuard",
    "InvalidTransition",
    "PendingAction",
    "PendingActionStore",
    "PendingWrite",
    "ReplyOutcome",
    "TicketService",
    "TicketStore",
    "TicketStoreUnavailable",
    "ToolResult",
    "ToolService",
    "TurnContext",
    "VerificationAttempt",
    "Workspace",
    "WorkspaceUnavailable",
    "build_ticket_tools",
    "build_tools",
    "classify_confirmation",
    "confirmation_question",
    "default_ticket_service",
    "find_ungrounded_facts",
    "grounding_evidence",
    "load_workspace",
]
