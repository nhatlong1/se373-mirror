# Ticket Tools Reference

Tickets are stored by the BizCare platform (SQLite, isolated per workspace), not by the business API. The agent
reaches them through four tools; the workspace and the actor (`agent`) are bound by code, never by the LLM.
Every call has a 5-second DB timeout and at most 2 retries.

## 1. Tools

### 1.1 `create_ticket`
- **Arguments:** `phone`, `category`, `priority`, `priority_reason`, `summary`, `details`,
  `related_order_or_booking` (optional).
- **Flow:** validator → 24-hour deduplication → new ticket, or update of the customer's existing ticket.
- **Result `data`:** `ticket` (phone masked) and `deduplicated` (`true` when the old ticket was updated).

### 1.2 `get_ticket`
- **Arguments:** `ticket_id`, `phone`. Both must match; otherwise `not_found` with a fixed message that does not
  reveal whether the ticket exists.
- **Result `data`:** the full `ticket` including `history`, plus `status_label`.

### 1.3 `list_tickets`
- **Arguments:** `phone`, optional `status`, optional `related_order_or_booking`.
- **Result `data`:** `tickets`, newest first (at most 10), without `details` / `history`.

### 1.4 `update_ticket`
- **Arguments:** `ticket_id`, `phone`, `note` (what the customer added), optional `status`.
- **Rule:** the only status the agent may set is `in_progress`, and only from `waiting_customer`.
- **Closed ticket:** takes nothing, not even a note (`not_allowed`, `TICKET_CLOSED`); offer a new ticket instead.

## 2. Result Statuses

| Status | Meaning | What the agent does |
| :--- | :--- | :--- |
| `done` | Ticket created or updated | Give the exact `ticket_id`; promise no outcome |
| `ok` | Ticket(s) read | Report exactly the `status` |
| `not_found` | Ticket id and phone do not match | Do not reveal anything; ask to check the id and phone |
| `invalid_args` | Validator or schema problem; nothing saved | Fix the listed problems and call again |
| `not_allowed` | Status change blocked (`INVALID_TRANSITION`) or ticket closed (`TICKET_CLOSED`) | Nothing changed; explain why (staff resolve / close; a closed ticket needs a new ticket) |
| `api_unavailable` | Ticket DB down after retries | Apologize; never invent a ticket id |

## 3. State Machine

```
open ──> in_progress <──> waiting_customer
             │                  │
             └──> resolved <────┘
                     │
                     ├──> closed          (final)
                     └──> in_progress     (staff reopens)
```

- **Staff:** any step above.
- **Agent:** only `waiting_customer → in_progress`. `resolved` / `closed` are staff-only.
- Every blocked attempt (agent or staff) leaves the ticket unchanged and is written to the log, the
  `blocked_transitions` table and the trace.

## 4. Deduplication Rule

A new `create_ticket` updates an existing ticket instead of creating one when **all** hold:
1. Same workspace and same customer phone.
2. The existing ticket is not `closed`.
3. The existing ticket was created less than 24 hours ago.
4. Same issue: the same order / booking code; if either ticket has no code, the same `category`.
