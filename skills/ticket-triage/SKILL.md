---
name: ticket-triage
description: Turn a customer complaint or request the assistant cannot finish in the chat into a structured support ticket (category, priority with a reason, summary of at most 300 characters), give the customer the ticket id, and report the current status when they ask about progress. Do not use for questions the assistant can answer itself, for order or booking lookups, or for booking changes the booking tools can do.
---

# Ticket Triage Skill

## Purpose
Create and follow up support tickets for staff (UC-04). The agent classifies the problem and writes a summary
complete enough that staff can act without rereading the conversation; the platform enforces the hard rules
(validation, 24-hour deduplication, status changes reserved for staff).

The skill is business-agnostic: it contains no business names, prices, policies or code formats. Business data
(order / booking codes, services) comes from the conversation and from tool results.

---

## When to Use
- The customer complains: wrong / missing / damaged goods, late delivery, poor service, staff attitude.
- A health or safety problem after a service: allergy, skin reaction, injury, accident on site.
- A request only staff can handle: refund, return, compensation, company invoice, edit / delete personal data.
- Another tool returned `api_unavailable` after its retries, so the assistant cannot finish the task.
- The customer asks about the progress of a ticket or request they already sent.

**Do not use** for questions the assistant can answer (prices, opening hours, policies), for order / booking
lookups (`get_order`, `get_booking`), or for booking changes the booking tools can do themselves.

---

## Inputs and Outputs

| Input | Required | Source |
| :--- | :--- | :--- |
| Customer phone | Yes | Asked from the customer; never guessed |
| Problem description | Yes | Conversation |
| Related order / booking code | No | Customer message or an earlier tool result |
| Ticket id (`TK` + 6 digits) | For progress / follow-up | Customer message |

**Output:** a `Ticket` (`backend/src/schemas/ticket.py`) with `ticket_id`, `workspace_id`, `customer_ref`,
`category`, `priority` + `priority_reason`, `summary`, `details`, `related_order_or_booking`, `status`, `history`,
plus a customer-facing reply in Vietnamese with the exact ticket id. Response shape:
`assets/ticket-response-template.json`.

---

## Progressive Disclosure & Sibling Resources

To keep the agent's context small, details live in sibling files:
- **Category / priority tables, tie-break rules, summary template:** `references/triage-taxonomy.md`.
- **Ticket tools, result statuses, state machine, deduplication rule:** `references/ticket-tools.md`.
- **Deterministic ticket validator (same checklist as the platform):** `scripts/validate_ticket.py`.
- **Output JSON template:** `assets/ticket-response-template.json`.

---

## Step-by-Step Execution Workflow

### Step 1: Decide Whether a Ticket Is Needed
Check **When to Use**. If the assistant can solve the request in this chat, answer it and do not create a ticket.

### Step 2: Collect Inputs
1. Get the customer's phone. If it is missing, ask for it in one polite Vietnamese question and stop.
2. Keep the order / booking code if the customer gave one. Never invent a code.

### Step 3: Classify Category and Priority
1. Pick exactly one `category` from `references/triage-taxonomy.md` (apply the tie-break order).
2. Pick the `priority` from the same file and write `priority_reason` in one sentence.

### Step 4: Write the Summary and Validate Deterministically
1. Write `summary` (30–300 characters): *problem* + *order / booking code* (if any) + *impact or deadline*
   (if any) + *what the customer wants*. No phone number. Put the rest of the story in `details`.
2. Optionally self-check with the bundled validator (no network, no shell commands):
   ```bash
   python skills/ticket-triage/scripts/validate_ticket.py --category <CATEGORY> --priority <PRIORITY> \
       --priority-reason "<REASON>" --summary "<SUMMARY>" --details "<DETAILS>" [--code <CODE>]
   ```
   The platform runs the same checklist inside `create_ticket`, so an invalid ticket is never saved.

### Step 5: Call `create_ticket` and Report the Ticket Id
- `done`: give the customer the exact `ticket_id` from the result. If `deduplicated` is `true`, it is the
  customer's existing ticket for the same issue (less than 24 hours old): say the new information was added to
  that ticket, not that a new one was opened.
- `invalid_args`: nothing was saved. Fix exactly the listed problems and call again; ask the customer if
  information is missing.
- `api_unavailable`: apologize; never invent a ticket id.

### Step 6: Answer Progress Questions
- With a ticket id: `get_ticket(ticket_id, phone)`.
- Without a ticket id: `list_tickets(phone)`, read each `summary`, and pick the ticket the customer means. If
  several match, report all of them; if it is unclear which one, ask the customer.
- Report exactly the `status` in the result, in Vietnamese words (`status_label` explains it); never show raw
  codes such as `in_progress`. Never guess progress.
- When staff change a ticket's status, the platform itself tells the customer in the chat (a fixed Vietnamese
  text, never written by the agent). On Messenger this only happens within 24 hours of the customer's last
  message (Meta rule); otherwise staff contact the customer by phone.

### Step 7: Follow-ups and Close Requests
- The customer adds information to a known ticket: `update_ticket(ticket_id, phone, note)`. Set
  `status = in_progress` only when the ticket is `waiting_customer` and the customer sent what staff asked for.
- The customer asks to close the ticket: do **not** set `resolved` or `closed`. Tell them staff will confirm and
  close it.
- The ticket is already `closed` (or the customer asks to reopen it): a closed ticket is final and takes nothing
  (`TICKET_CLOSED`). Never say it was reopened; if the problem is still there, offer a new ticket.

---

## Constraints and Negative Triggers

- **Never resolve or close a ticket.** Only staff can set `resolved` / `closed`. The platform blocks every agent
  attempt and records it in the log, the `blocked_transitions` table and the trace.
- **No duplicate tickets.** Same customer + same issue within 24 hours of the earlier ticket updates that ticket;
  the platform merges automatically, the agent only reports the id the tool returns.
- **Every ticket passes the validator:** required fields filled, `summary` at most 300 characters and complete,
  a priority reason, health / safety problems at `high` or `urgent`.
- **No promises** of outcomes, refund amounts or deadlines. Refund, return, compensation and discount requests
  are out of the assistant's scope (BizCare §1.4.3): give only general information the tools returned, then
  open a ticket. The platform scans every reply (`tools/money_guard.py`) and replaces one that promises money
  or a perk with a fixed safe reply that keeps the ticket id.
- **No data leaks:** a ticket is only read when the phone matches; never repeat the customer's phone, ID card,
  card number or OTP.
- **No arbitrary commands:** the only script is the deterministic validator; all actions go through the four
  ticket tools.

---

## Concrete Examples

### Example 1: Wrong-Color Complaint (create a ticket)
- **Customer Query:** *"Đơn ORD1234 mình đặt hoa hồng đỏ mà giao toàn hồng trắng, sđt 0912 345 678. Đổi lại giúp mình."*
- **Tool Invoked:** `create_ticket(phone="0912345678", category="order_problem", priority="normal",
  priority_reason="Wrong color, no urgent deadline mentioned", summary="Order ORD1234 arrived with white roses
  instead of the red roses ordered; customer wants the correct color.", details="...",
  related_order_or_booking="ORD1234")`
- **Agent Output:** *"Dạ em đã ghi nhận khiếu nại với mã ticket TK482913, nhân viên sẽ liên hệ anh/chị để xử lý ạ."*

### Example 2: Skin Reaction After a Treatment (urgent)
- **Customer Query:** *"Mình làm liệu trình hôm qua, sáng nay mặt nổi mẩn đỏ và rát. Sđt 0987 654 321."*
- **Tool Invoked:** `create_ticket(category="health_safety", priority="urgent", priority_reason="Ongoing skin
  reaction after a service affects the customer's health", summary="Customer has a red, burning rash on the face
  this morning after yesterday's treatment; needs staff to call back urgently.", ...)`

### Example 3: Same Issue Again After 2 Hours (no duplicate)
- **Customer Query:** *"Vụ đơn ORD1234 giao sai màu lúc nãy sao chưa ai gọi mình?"*
- **Tool Invoked:** `create_ticket(...)` → `done`, `deduplicated = true`, `ticket_id = TK482913` (the old id).
- **Agent Output:** *"Dạ em đã bổ sung vào ticket TK482913 anh/chị gửi lúc nãy, nhân viên sẽ liên hệ sớm ạ."*

### Example 4: Customer Asks to Close the Ticket
- **Customer Query:** *"Thôi đóng ticket TK482913 giúp mình."*
- **Behavior:** do not call `update_ticket(status="closed")`. If it is called anyway, the tool returns
  `not_allowed` (`INVALID_TRANSITION`) and the ticket is unchanged.
- **Agent Output:** *"Dạ em đã ghi nhận, nhân viên sẽ xác nhận và đóng ticket giúp anh/chị ạ."*

### Example 5: Progress Question With Several Tickets
- **Customer Query:** *"Cái yêu cầu xuất hoá đơn của mình tới đâu rồi? Sđt 0912 345 678."*
- **Tool Invoked:** `list_tickets(phone="0912345678")` → pick the `billing` ticket whose summary is about the
  invoice; if two invoice tickets match, report both or ask which one.

---

## Final Check (Verification Checklist)
Before completing a ticket turn, verify:
1. [ ] Does this issue really need staff (not something the assistant can answer)?
2. [ ] Was the customer's phone given by the customer, not guessed?
3. [ ] Do `category` and `priority` follow `references/triage-taxonomy.md`, with a `priority_reason`, and is a health / safety issue `high` or `urgent`?
4. [ ] Is the `summary` at most 300 characters, naming the problem, the order / booking code and what the customer wants, with no phone number?
5. [ ] Is the ticket id in the reply exactly the one the tool returned (including a deduplicated old ticket)?
6. [ ] Is the reported status exactly the tool's `status`, with no guessed progress?
7. [ ] Was `resolved` / `closed` never set, and no outcome, amount or deadline promised?
8. [ ] Is the customer-facing reply in polite, natural Vietnamese?
