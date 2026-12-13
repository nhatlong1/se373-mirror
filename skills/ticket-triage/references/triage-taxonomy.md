# Ticket Triage Taxonomy

The category and priority values are shared by every workspace (tickets belong to the BizCare platform, not to a
business). They match the enums in `backend/src/schemas/ticket.py`.

## 1. Category

| Category | Use when |
| :--- | :--- |
| `order_problem` | Problem with an order or product: wrong color / model, missing, damaged, wilted, late, not delivered |
| `service_problem` | Problem with a service: session / consultation quality, staff attitude, a trainer or staff not showing up, dirty or broken facilities |
| `health_safety` | Health or safety: allergy, skin reaction after a treatment, injury, accident on site, harassment or being filmed without consent |
| `billing` | Payment, wrong or double charge (also auto-renewal), invoice request (VAT / company invoice) |
| `refund_return` | Money back, a return or compensation is what the customer mainly wants (staff must approve) |
| `booking_change` | Booking work the assistant cannot do itself: staff must book / move / cancel, booking system down |
| `account_data` | Account, membership card locked or not working, edit / delete personal data |
| `other` | None of the above |

**Tie-break order** when a problem fits several categories:
1. `health_safety` — anything that affects the customer's health or safety.
2. `refund_return` — money back or compensation is what the customer mainly wants (not when a redelivery, exchange
   or fix would do).
3. Otherwise the category that describes what actually happened.

## 2. Priority

| Priority | Use when |
| :--- | :--- |
| `urgent` | The customer's health or safety is affected: any allergy, skin or body reaction, injury, harassment or danger linked to the business's product, service or premises, even if it sounds mild; or their event in the next few hours is ruined |
| `high` | Money taken wrongly (double or disputed charge, paid but not delivered, refund short), repeated complaint, very upset or threatens to post publicly, event in the next 1–2 days affected |
| `normal` | Ordinary complaint or request that is not time-critical: a wrong, damaged or wilted item, rude staff, a missed session, broken facilities, a booking change. Having paid for the order does not by itself make it `high` |
| `low` | Information request, small feedback the customer says is fine, nothing is harmed if handled later |

Rules:
- `health_safety` is always `high` or `urgent` (the validator rejects anything lower).
- When the customer reports the same issue again, the platform may raise the stored priority but never lowers it.
- `priority_reason` is one sentence a staff member can check, e.g. *"Event starts in 3 hours and two bouquets are missing"*.

## 3. Summary Template

At most 300 characters, at least 30, no phone number:

> **<problem>** on **<order / booking code>** (if any); **<impact or deadline>** (if any); customer wants **<desired outcome>**.

Good: *"Order ORD1234 arrived with white roses instead of red; event tonight; customer wants the correct bouquet delivered before 6 pm."*

Too thin (rejected): *"Wrong color."* — no code, no impact, no desired outcome.

## 4. Ticket Status

`open` → `in_progress` ⇄ `waiting_customer` → `resolved` → `closed`. See `references/ticket-tools.md` for who may
change what.
