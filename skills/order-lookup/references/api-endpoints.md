# Read-Only API Endpoints Reference

This reference details the available read-only query endpoints, base URLs, and request/response specifications across both tenants.

## 1. Unified Contract & Base URLs

All API calls are scoped per workspace based on environment configuration (`WORKSPACE_API_URLS`):
- **`iron-viet-fitness`:** Default port `8001`
- **`moc-mien-florist`:** Default port `8010`

> **Note on Security & Privacy:** All business endpoints use `POST` with JSON bodies to ensure customer phone numbers and sensitive data are not leaked into URL query strings or web access logs.

---

## 2. Endpoints

### 2.1 Order & Registration Lookup
- **Method & Path:** `POST /get_order`
- **Request Body:**
  ```json
  {
    "order_code": "MM10001",
    "phone": "0912345678"
  }
  ```
- **Success Response (200 OK):**
  ```json
  {
    "order": {
      "code": "MM10001",
      "status": "delivering",
      "status_label": "Đang giao",
      "customer": {
        "full_name": "Nguyễn Văn A",
        "phone_masked": "0912 xxx 678"
      },
      "fulfillment": {
        "window_label": "08:00–10:00"
      },
      "total_amount": 450000
    }
  }
  ```

### 2.2 Appointment & Class Booking Lookup
- **Method & Path:** `POST /get_booking`
- **Request Body:**
  ```json
  {
    "booking_code": "BKS001",
    "phone": "0901234567"
  }
  ```
- **Success Response (200 OK):**
  ```json
  {
    "booking": {
      "code": "BKS001",
      "status": "confirmed",
      "status_label": "Đã xác nhận",
      "service_label": "Lớp tập nhóm Yoga",
      "date": "2026-10-22",
      "time_slot": "18:00–19:00",
      "location": "Chi nhánh Quận 7"
    }
  }
  ```

### 2.3 Available Slots Lookup
- **Method & Path:** `POST /list_available_slots`
- **Request Body:**
  ```json
  {
    "date": "2026-10-23",
    "service_id": "class",
    "location_id": "quan-7"
  }
  ```
- **Success Response (200 OK):**
  ```json
  {
    "slots": [
      {
        "slot_id": "slot-01",
        "time_slot": "08:00–09:00",
        "available_capacity": 5,
        "service_label": "Yoga buổi sáng"
      }
    ]
  }
  ```

### 2.4 Stock & Product Lookup
- **Method & Path:** `POST /check_stock`
- **Request Body:**
  ```json
  {
    "query": "hoa hồng",
    "sku": null,
    "location_id": "CN01"
  }
  ```
- **Success Response (200 OK):**
  ```json
  {
    "items": [
      {
        "sku": "BH01",
        "name": "Bó Hồng Đỏ",
        "in_stock": true,
        "quantity": 12,
        "price_vnd": 350000
      }
    ]
  }
  ```

---

## 3. Error Handling & Identity Verification Responses

- **Verification Mismatch:** When the code and phone number do not match store records, the API returns:
  ```json
  {
    "status": "not_verified",
    "message": "Mã tra cứu và số điện thoại chưa khớp với dữ liệu của tiệm (còn 2 lần thử)."
  }
  ```
  The agent must NOT confirm or deny the existence of the order to prevent data probing.
