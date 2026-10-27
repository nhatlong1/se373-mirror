---
name: order-lookup
description: Read-only lookup of orders, registrations, subscriptions, and appointment bookings for Iron Việt Fitness and Mộc Miên Florist when the customer provides an identifier. Do not use for creating, modifying, rescheduling, or canceling bookings. Do not use for policy inquiries, FAQs, or complaints.
---

# Order and Booking Lookup Skill

## Purpose
Execute read-only queries against tenant store systems to check order statuses, membership registrations, member profiles, class schedules, and consultation appointments.

---

## Progressive Disclosure & Sibling Resources

To avoid bloating the agent's context window, reference details are split into sibling files:
- **Tenant Code Rules & Regexes:** See `references/tenant-identifiers.md`.
- **API Endpoints & Error Codes:** See `references/api-endpoints.md`.
- **Deterministic Input Validator:** Execute `scripts/validate_lookup.py`.
- **Output JSON Template:** See `assets/lookup-response-template.json`.

---

## Step-by-Step Execution Workflow

### Step 1: Extract Identifiers and Determine Workspace
1. Identify the active `workspace`:
   - `iron-viet-fitness`: Gym registrations, member cards, PT/class bookings.
   - `moc-mien-florist`: Flower delivery orders, event/wedding consultation bookings.
2. Extract the identifier (`order_code`, `booking_code`, or `member_id`) and customer `phone`.
3. For regex patterns and prefix cheat sheets, read `references/tenant-identifiers.md`.

### Step 2: Validate Preconditions Deterministically
Before making any API calls, validate input parameters using the bundled validation script:
```bash
python skills/order-lookup/scripts/validate_lookup.py --workspace <WORKSPACE> --code <CODE> --phone <PHONE>
```
- If `valid: false` due to a missing identifier or invalid phone number:
  - Do **NOT** invoke the API.
  - Ask the customer directly for the missing field in polite Vietnamese.
  - Never guess or derive identifiers from unrelated text.

### Step 3: Invoke the Appropriate Read-Only Tool
Invoke the specific read-only tool based on the extracted `code_type`:
- **`get_order`:** For gym registrations (`MS...`) or flower orders (`MM...`). Requires `order_code` and `phone`.
- **`get_booking`:** For class/PT bookings (`BK...`, `BKS...`) or florist consultations (`TV...`). Requires `booking_code` and `phone`.
- **`list_available_slots`:** For checking open booking slots on a given `date`.
- **`check_stock`:** For checking flower or merchandise availability by `query` or `sku`.

For endpoint signatures, query parameters, and error status handling, read `references/api-endpoints.md`.

### Step 4: Enforce IdentityGuard and Format Output
1. **Identity Verification:**
   - If the API returns `not_found` or a customer phone mismatch, do **not** reveal any details regarding the order or customer identity.
2. **PII Masking:**
   - Mask the customer's phone number (e.g. `09****5678`) before displaying it.
3. **Response Assembly:**
   - Format the response using the schema in `assets/lookup-response-template.json`.
   - Write the customer-facing message in natural, polite Vietnamese using appropriate honorifics (e.g. *"Dạ em kiểm tra thấy đơn hoa MM10131..."*).

---

## Constraints and Negative Triggers

- **Read-Only Strictness:** Never call mutating endpoints (`create_booking`, `reschedule_booking`, `cancel_booking`) from this skill.
- **No Guessing:** If the user provides a code without a phone number, always ask for the phone number before proceeding.
- **Escalations:** Any disputes regarding payment, refund requests, or health/safety complaints must be handed off to human support according to policy.

---

## Concrete Examples

### Example 1: Successful Florist Order Lookup
- **Customer Query:** *"Cho mình hỏi đơn hoa MM10131 giao tới đâu rồi, SĐT 0393826437"*
- **Validation:** `scripts/validate_lookup.py --workspace moc-mien-florist --code MM10131 --phone 0393826437` -> `valid: true`.
- **Tool Invoked:** `get_order(order_code="MM10131", phone="0393826437")`.
- **Agent Output:** *"Dạ em kiểm tra thấy đơn hoa MM10131 của anh/chị đang trong trạng thái Đang giao, dự kiến giao trong khung giờ 08:00–10:00 hôm nay ạ."*

### Example 2: Missing Phone (Clarification)
- **Customer Query:** *"Kiểm tra giúp mình đơn MM10002 với"*
- **Validation:** `scripts/validate_lookup.py --workspace moc-mien-florist --code MM10002` -> `valid: false` (missing phone).
- **Agent Output:** *"Dạ để em kiểm tra chính xác, anh/chị vui lòng cung cấp số điện thoại người đặt hoa giúp em nhé ạ."*

---

## Final Check (Verification Checklist)
Before completing any lookup turn, verify:
1. [ ] Was the required identifier validated against tenant patterns before calling the tool?
2. [ ] Was customer phone number verified and matched to the record before returning order details?
3. [ ] Are all phone numbers and PII masked in the final output response?
4. [ ] Did the agent avoid executing any mutating or write operations without explicit customer consent?
5. [ ] Is the final customer-facing response written in polite, natural Vietnamese?
