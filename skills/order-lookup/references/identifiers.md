# Identifier Formats (business-agnostic)

No business is listed here. Each business publishes what it calls its records and a sample code in its `/meta`
(the standard business API, `docs/business-api/`); the platform derives the accepted format from that sample.

## 1. Where the format comes from

| `/meta` field | Meaning | Example (fictional) |
| :--- | :--- | :--- |
| `order.label` | What the business calls an order | "đơn hàng" |
| `order.code_example` | One valid order code | `ORD1234` |
| `order.code_hint` | Where the customer finds the code | "trong tin nhắn xác nhận" |
| `booking.label` | What the business calls a booking | "lịch hẹn" |
| `booking.code_example` | One valid booking code | `BKG2001` |

Accepted code = the same first two letters as the sample code + 2–12 letters/digits
(`ORD1234` → `^OR[A-Z0-9]{2,12}$`). A sample without a letter prefix gives no local check: the API decides.
A code that does not match is treated as **missing** (ask again), never as an error to show the customer.

The two kinds are told apart by that prefix: an order code goes to `get_order`, a booking code to `get_booking`.
A business without orders or bookings has `order` / `booking` = `null` in `/meta`, and the matching tool is not
offered to the agent.

## 2. Customer Phone Number Normalization

All customer phone numbers are normalised to the 10-digit Vietnamese mobile format:
- **Format:** `^0[35789]\d{8}$`
- Strip spaces, periods, dashes, parentheses: `0911 000 111` → `0911000111`.
- Replace a leading `+84` or `84`: `+84911000111` → `0911000111`.
- Reject numbers that are not 10 digits or have an invalid network prefix.
