# Intent Taxonomy, Routes and Required Fields (UC-01)

Same tables as `backend/src/agents/uc01_intent_extraction/schemas.py` and `router.py`. Shared by every business;
a business that has no matching capability in its `/meta` (no orders, no bookings) answers that intent instead
(`unsupported_by_tenant`): the orchestrator names the request, offers a ticket (the customer's next message with a
phone number opens it in UC-03), the "Gặp nhân viên" button and the hotline / Zalo from the portal. When `/meta`
cannot be read this turn the step is `workspace_unavailable` instead, answered with the "system under maintenance"
reply, so a broken API is never presented as a missing feature.

## 1. Intents

| Intent | Meaning | Route when complete | Required entities |
| :--- | :--- | :--- | :--- |
| `faq` | General policy / information question (opening hours, rules, how things work) | `answer` | — |
| `pricing` | Price of a product or service | `answer` | — |
| `order_status` | Status of an existing order | `lookup` | `order_id`, `phone` |
| `booking` | Make a new appointment / class / consultation booking | `action` | `date_time` |
| `reschedule_cancel` | Change or cancel an existing booking | `action` | `booking_id`, `phone` |
| `complaint` | Something went wrong (goods, service, staff) | `ticket` | `phone` |
| `refund_return` | Refund, return, exchange (money: never promised) | `ticket` | `phone` |
| `discount_request` | Asks for a discount / voucher (money: never promised) | `ticket` | `phone` |
| `human_request` | Wants to talk to a staff member | `ticket` | `phone` |
| `chitchat` | Greeting, thanks, small talk | `answer` | — |
| `out_of_scope` | Not about this business (BizCare §3.3.a: handled with a ticket) | `ticket` | `phone` |

## 2. Entities

| Field | Format |
| :--- | :--- |
| `order_id`, `booking_id` | Must match the business's sample code shape from `/meta` (`code_example`, `code_hint`) |
| `phone` | Vietnamese mobile, normalised to 10 digits `0[35789]xxxxxxxx` |
| `email` | Plain address |
| `product`, `size`, `branch` | As written; `branch` is matched against the business's branches from `/meta` |
| `date_time` | ISO 8601 `YYYY-MM-DD` or `YYYY-MM-DDTHH:MM`, relative to today in the business time zone |

## 3. Sentiment
`positive`, `neutral`, `negative`, `angry`.

## 4. Routes
`answer`, `lookup`, `action`, `ticket`, `handoff`, `clarify` (one question for the first step with missing fields).
