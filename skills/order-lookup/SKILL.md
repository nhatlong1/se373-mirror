---
name: order-lookup
description: Read-only lookup of a customer's order or booking (status, time, branch), open booking slots and stock, using the standard business API of the session's workspace after verifying the code together with the customer's phone. Do not use for creating, rescheduling or cancelling bookings, for policy questions / FAQs, or for complaints.
---

# Order and Booking Lookup Skill (UC-03)

## Purpose
Answer "where is my order / when is my booking" questions with data from the business's own system, without
ever showing a record to someone who cannot prove it is theirs.

The skill is business-agnostic: it contains no business names, code prefixes, branches or addresses. What the
business calls an order or a booking, its sample codes and branches come from the workspace `/meta`; the API
address and the timeout / retry limits come from the platform config.

---

## When to Use
- Intent `order_status` from UC-01, or the customer gives an order / booking code and asks about it.
- The customer asks which slots are free on a date, or whether a product is in stock.

**Do not use** for creating, rescheduling or cancelling a booking (booking tools + confirmation gate), for policy
questions (`policy-answer`), or for complaints and refund requests (`ticket-triage`).

---

## Inputs and Outputs

| Input | Required | Source |
| :--- | :--- | :--- |
| Order or booking code | For `get_order` / `get_booking` | Customer message; format from `/meta` |
| Customer phone | For `get_order` / `get_booking` | Customer message; never guessed |
| Date, service, branch | For `list_available_slots` | Customer message + `/meta` services / branches |
| Product name or SKU | For `check_stock` / `list_products` | Customer message |

**Output:** the tool result (`status` = `ok` / `not_verified` / `verification_locked` / `api_unavailable` /
`invalid_args`, plus verified `data`) and a Vietnamese reply in the workspace's brand voice. Response shape:
`assets/lookup-response-template.json`.

---

## Progressive Disclosure & Sibling Resources
- **Code formats and phone normalisation:** `references/identifiers.md`.
- **Endpoints, request / response shapes, error statuses:** `references/api-endpoints.md`.
- **Deterministic input validator:** `scripts/validate_lookup.py`.
- **Output JSON template:** `assets/lookup-response-template.json`.

---

## Step-by-Step Execution Workflow

### Step 1: Extract Identifiers
1. The workspace is the chat session's; never take a workspace from the message or from tool arguments.
2. Extract the code and the phone. Tell order from booking by the sample codes in `/meta`
   (`references/identifiers.md`).

### Step 2: Validate Preconditions Deterministically
```bash
python skills/order-lookup/scripts/validate_lookup.py --code <CODE> --phone <PHONE> \
    --order-example <order.code_example> --booking-example <booking.code_example>
```
- `valid: false` because the code or phone is missing / malformed → do **not** call the API; ask the customer for
  the missing field in one polite question. Never guess or derive a code from unrelated text.

### Step 3: Call the Read-Only Tool
- `get_order(order_code, phone)` for an order code; `get_booking(booking_code, phone)` for a booking code.
- `list_available_slots(date, service_id, location_id)` for open slots.
- `check_stock(query | sku)` for stock.
- `list_products(query, category, min_price_vnd, max_price_vnd)` for the catalog and prices (when `/meta` declares
  `product`).

### Step 4: Verify Identity and Answer
1. `not_verified` → say the code and phone do not match, with the fixed platform text; reveal nothing about the
   record. `verification_locked` → lookups are locked for this conversation; offer staff help.
2. `api_unavailable` → apologise and offer a ticket; never invent a status.
3. The business did not declare the group in `/meta` (no order / booking / stock tool) → say the request is not
   supported via chat yet, naming it, offer a ticket (ask for the phone), the "Gặp nhân viên" button and the
   hotline / Zalo the owner published; when the phone arrives, open the ticket with `create_ticket`.
4. `ok` → answer only from `data`, translate statuses into the business's own wording (`status_label`), mask
   phone numbers, follow the brand voice.

---

## Constraints
- **Read-only:** never call `create_booking`, `reschedule_booking`, `cancel_booking` from this skill.
- **No guessing:** a code without a phone → ask for the phone first.
- **No leaks:** a record is shown only after the code + phone match; never repeat the full phone number.
- **No business values here:** codes, labels, branches come from `/meta`; limits from `core/config.py`.

## Examples (fictional values)

### Example 1: Successful order lookup
- **Customer:** *"Đơn ORD1234 giao tới đâu rồi, sđt 0911 000 111"*
- **Validator:** `--code ORD1234 --phone "0911 000 111" --order-example ORD1234` → `valid: true`, `code_type: order`.
- **Tool:** `get_order(order_code="ORD1234", phone="0911000111")` → `ok`.
- **Reply:** *"Dạ đơn ORD1234 của anh/chị đang được giao, dự kiến 08:00–10:00 hôm nay ạ."*

### Example 2: Missing phone (clarification)
- **Customer:** *"Kiểm tra giúp mình đơn ORD1234 với"*
- **Validator:** `valid: false` (missing phone) → no API call.
- **Reply:** *"Dạ để kiểm tra chính xác, anh/chị cho em xin số điện thoại đã dùng khi đặt nhé ạ."*

### Example 3: Code and phone do not match
- **Tool:** `get_order(...)` → `not_verified` (2 attempts left).
- **Reply:** the fixed platform message; no detail about whether the code exists.

## Final Check
1. [ ] Was the code checked against the business's format from `/meta` before calling the tool?
2. [ ] Did the phone match the record before any detail was shown?
3. [ ] Are phone numbers and other PII masked in the reply?
4. [ ] Was no write tool called?
5. [ ] Is the reply in the workspace's brand voice, with statuses in the business's wording?
