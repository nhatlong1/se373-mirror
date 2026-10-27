# Read-Only API Endpoints Reference

This reference details the available read-only query endpoints, base URLs, and response expectations.

## 1. Base URLs by Workspace

Endpoints are scoped per workspace based on environment configuration or internal routing:
- **`iron-viet-fitness`:** `http://127.0.0.1:8001` (default local port)
- **`moc-mien-florist`:** `http://127.0.0.1:8010` (default local port)

---

## 2. Endpoints

### 2.1 Order & Registration Lookup
- **Method & Path:** `GET /orders/{order_code}`
- **Query Parameters:**
  - `phone` (string, required for customer identity verification): Customer phone number.
  - `member_id` (string, optional): Member identifier for gym registration scoping.
- **Success Response (200 OK):**
  ```json
  {
    "order": {
      "code": "MM10131",
      "status": "delivering",
      "status_label": "Đang giao",
      "customer": {
        "name": "Trần Văn A",
        "phone": "0393826437"
      },
      "fulfillment": {
        "window_label": "08:00–10:00"
      },
      "total_amount": 450000
    }
  }
  ```

### 2.2 Appointment & Class Booking Lookup
- **Method & Path:** `GET /bookings/{booking_code}`
- **Query Parameters:**
  - `phone` (string, required for customer identity verification): Customer phone number.
- **Success Response (200 OK):**
  ```json
  {
    "booking": {
      "code": "BK0001",
      "status": "confirmed",
      "status_label": "Đã xác nhận",
      "service": "Personal Training 1-on-1",
      "date": "2026-10-22",
      "time_slot": "18:00–19:00",
      "location": "Chi nhánh Quận 7"
    }
  }
  ```

### 2.3 Member Profile Lookup (Gym)
- **Method & Path:** `GET /members/{member_id}`
- **Query Parameters:**
  - `phone` (string, optional): Verification phone number.
- **Success Response (200 OK):** Returns active plan, registration date, and card suspension status.

### 2.4 Available Slots Lookup
- **Method & Path:** `POST /list_available_slots`
- **Body:** `{"date": "YYYY-MM-DD", "service_id": "studio|class|pt"}`
- **Success Response (200 OK):** Returns list of slots with remaining availability.

### 2.5 Stock Check Lookup (Florist & Gym Merchandise)
- **Method & Path:** `POST /check_stock`
- **Body:** `{"query": "hoa hồng đỏ"}` or `{"sku": "BH02"}`
- **Success Response (200 OK):** Returns inventory items, pricing, and advance booking requirements.

---

## 3. Error Handling and Status Codes

- **404 Not Found:**
  - Record does not exist in the tenant database.
  - Agent action: Treat as `not_found`, inform customer politely in Vietnamese that the order/booking cannot be found, and invite them to double-check their code.
- **403 / Identity Mismatch:**
  - Code exists but the provided phone number does not match the registrant's phone.
  - Agent action: Do not reveal any details of the order. Ask for the ordering phone number.
- **500 / 502 / 503 / 504 (Server Errors):**
  - Handled by `BusinessApiClient` retry policy (max 2 retries, 5s timeout).
  - Agent action: If all retries fail, return friendly error message and suggest creating a ticket or waiting.
