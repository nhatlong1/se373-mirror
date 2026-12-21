# Read-Only Endpoints of the Standard Business API

Every business implements the same contract (`docs/business-api/openapi.yaml`): endpoint path = tool name,
`POST` with a JSON body = the tool arguments. The platform finds each business's API address in its own config
(`WORKSPACE_API_URLS`, later the portal); a skill never contains an address or a port. Every call has the
platform timeout and retry limits (`TOOL_TIMEOUT_SECONDS`, `TOOL_MAX_RETRIES`, `backend/src/core/config.py`).

> Phone numbers and codes travel in the JSON body, never in the URL, so they do not end up in access logs.

All values below are fictional.

## 1. `POST /get_order`
Request:
```json
{"order_code": "ORD1234", "phone": "0911000111"}
```
Response `200`:
```json
{
  "order": {
    "code": "ORD1234",
    "status": "delivering",
    "status_label": "Đang giao",
    "customer": {"full_name": "Khách Demo", "phone_masked": "0911 xxx 111"},
    "fulfillment": {"window_label": "08:00–10:00"},
    "total_vnd": 450000
  }
}
```

## 2. `POST /get_booking`
Request:
```json
{"booking_code": "BKG2001", "phone": "0911000111"}
```
Response `200`:
```json
{
  "booking": {
    "code": "BKG2001",
    "status": "confirmed",
    "status_label": "Đã xác nhận",
    "service_label": "Dịch vụ A",
    "start_at": "2026-10-22T18:00:00+07:00",
    "location_id": "LOC1"
  }
}
```

## 3. `POST /list_available_slots`
Request: `{"date": "2026-10-23", "service_id": "service-a", "location_id": "LOC1"}` →
`{"slots": [{"slot_id": "slot-01", "service_id": "service-a", "service_label": "Dịch vụ A",
"start_at": "2026-10-23T08:00:00+07:00", "location_id": "LOC1"}]}`. The agent passes `slot_id` back unchanged
when booking.

## 4. `POST /check_stock`
Request: `{"query": "sản phẩm A", "sku": null, "location_id": null}` →
`{"items": [{"sku": "SKU01", "name": "Sản phẩm A", "price_vnd": 350000,
"stock": [{"location_id": "LOC1", "status": "in_stock", "quantity": 12}]}]}`.

## 5. `POST /list_products`
Request: `{"query": "sản phẩm A", "category": "group-a", "max_price_vnd": 500000}` (every field optional) →
`{"items": [{"sku": "SKU01", "name": "Sản phẩm A", "category": "group-a", "price_vnd": 350000, "unit": "cái",
"description": "...", "available": true}], "total": 1}`. Only enabled when `/meta` declares `product`; it answers
"what do you sell and at what price", while stock per branch stays with `check_stock`.

## 6. Errors and Identity Verification
- Code and phone do not match → `not_verified`. The tool returns a fixed message (it never repeats the API
  text), so the agent cannot confirm or deny that the code exists. After `max_failed_verifications` (from
  `/meta`) failures in one conversation, lookups are locked.
- Timeout / 5xx after the retries → `api_unavailable`: apologise and offer a ticket; never invent a status.
