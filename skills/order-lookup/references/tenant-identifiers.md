# Tenant Identifier and Code Patterns

This reference provides exact regular expressions, prefixes, and identifier rules for supported tenants.

## 1. Iron Việt Fitness (`iron-viet-fitness`)

| Identifier Type | Field Name | Prefix | Format Regex | Example Values |
| :--- | :--- | :--- | :--- | :--- |
| **Membership Order / Registration** | `order_code` | `MS` | `^MS[a-zA-Z0-9]{4,12}$` | `MS0001`, `MS0002`, `MS12AB34CD` |
| **Member ID** | `member_id` | `MB` | `^MB[a-zA-Z0-9]{4,12}$` | `MB0001`, `MB12AB34CD` |
| **PT / Class Booking Code** | `booking_code` | `BK`, `BKS` | `^BK[a-zA-Z0-9]{4,12}$` | `BK0001`, `BK0002`, `BKS001` |
| **Subscription Code** | `subscription_code` | `SUB` | `^SUB[a-zA-Z0-9]{4,12}$` | `SUB0001`, `SUB0002` |

### Notes:
- In the gym domain, "order" refers to a membership registration, not a physical retail shipment.
- Personal training (PT) sessions and group workout classes use `booking_code`.

---

## 2. Mộc Miên Florist (`moc-mien-florist`)

| Identifier Type | Field Name | Prefix | Format Regex | Example Values |
| :--- | :--- | :--- | :--- | :--- |
| **Flower Order Code** | `order_code` | `MM` | `^MM\d{4,8}$` | `MM10001`, `MM10002`, `MM10131` |
| **Consultation Booking Code** | `booking_code` | `TV` | `^TV\d{4,8}$` | `TV2001`, `TV2002` |
| **Product SKU** | `sku` | Alphanumeric | `^[A-Z0-9_-]{3,16}$` | `BH02`, `HH01` |

### Notes:
- Flower delivery orders use `order_code` (`MM...`).
- Wedding and event consultations (online or at Studio Ninh Kiều) use `booking_code` (`TV...`).

---

## 3. Customer Phone Number Normalization

All customer phone numbers must be formatted to standard 10-digit Vietnamese format:
- **Format:** `^0[35789]\d{8}$`
- **Transformation Rules:**
  - Strip spaces, periods, dashes, parentheses: `0912 345 678` -> `0912345678`.
  - Replace leading `+84` or `84`: `+84912345678` -> `0912345678`.
  - Reject non-10-digit numbers or invalid network prefixes.
