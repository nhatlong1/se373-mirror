# Chuẩn API nghiệp vụ BizCare (v1.0)

Tài liệu cho doanh nghiệp muốn nối hệ thống của mình với agent BizCare.

Mọi doanh nghiệp cài **cùng một bộ endpoint**. Khi đăng ký, BizCare chỉ cần lưu `workspace_url` (và API key nếu có) của doanh nghiệp. Agent dùng chung một bộ tool cho mọi doanh nghiệp, mỗi tool gọi thẳng `{workspace_url}/<tên tool>`. Doanh nghiệp tự chuyển dữ liệu nội bộ (trạng thái, mã, bảng riêng...) sang dạng chuẩn dưới đây; BizCare không viết code riêng cho từng doanh nghiệp.

- Spec máy đọc (OpenAPI 3.1, mở bằng Swagger Editor / Postman, sinh được code server): [openapi.yaml](openapi.yaml)
- `/meta` mẫu của hai doanh nghiệp: [moc-mien-florist](../../mock_apis/data/moc-mien-florist/meta.json), [iron-viet-fitness](../../mock_apis/data/iron-viet-fitness/meta.json)
- API giả lập cài đúng chuẩn này (để tham khảo cách cài): [mock_apis/](../../mock_apis/README.md)
- Ví dụ request / response: [examples/exchanges.json](examples/exchanges.json)
- Nguồn của spec (không sửa tay `openapi.yaml`): [backend/src/business_api/contract.py](../../backend/src/business_api/contract.py)

```
Khách nhắn  ->  Agent chọn tool get_order(order_code, phone)
            ->  BizCare: POST {workspace_url}/get_order  {"order_code": "MM10001", "phone": "0912345678"}
            ->  Doanh nghiệp tra dữ liệu của mình, trả về dạng chuẩn
            ->  BizCare kiểm tra, agent trả lời khách
```

## 1. Quy ước chung

| Mục | Quy ước |
|---|---|
| Địa chỉ | `{workspace_url}/<endpoint>`, vd `https://api.mocmien.vn/bizcare/get_order` |
| Phương thức | `GET /meta`; mọi endpoint khác là `POST` với body JSON (SĐT nằm trong body, không lộ trên URL / log) |
| Xác thực | Header `X-Api-Key: <khoá doanh nghiệp cấp>` nếu doanh nghiệp yêu cầu; sai khoá trả `401 UNAUTHORIZED` |
| Tiền | Số nguyên VND, tên trường kết thúc bằng `_vnd` |
| Ngày, giờ | ISO 8601: ngày `2026-10-21`, giờ có múi giờ `2026-10-21T09:00:00+07:00` |
| SĐT | 10 số bắt đầu bằng 0; BizCare đã chuẩn hoá `+84...` trước khi gửi |
| Mã đơn / lịch | Không phân biệt hoa thường; BizCare gửi dạng chữ hoa, bỏ khoảng trắng (`tv 2003` → `TV2003`) |
| Trạng thái | Dùng các enum ở mục 8, kèm `status_label` tiếng Việt để hiển thị cho khách |
| Thời gian chờ | BizCare chờ tối đa **5 giây**. Lệnh đọc và lệnh preview (`dry_run: true`) được thử lại tối đa 2 lần khi lỗi 5xx / quá giờ. Lệnh ghi thật (không có `dry_run`) **không** được gửi lại nếu có thể đã tới server, để không ghi trùng |

## 2. Danh sách endpoint

Tên endpoint trùng tên tool của agent; body là tham số của tool. Mọi lệnh ghi chạy thật ngay khi được gọi; `dry_run: true` là tuỳ chọn, chỉ để BizCare xem trước (preview) khi lập phiếu hỏi khách.

| Endpoint | Nhóm | Việc | Cần mã + SĐT | Ghi, có `dry_run` |
|---|---|---|:---:|:---:|
| `GET /meta` | | Doanh nghiệp tự mô tả (mục 3) | | |
| `POST /get_order` | order | Tra đơn | ✓ | |
| `POST /get_booking` | booking | Tra lịch hẹn | ✓ | |
| `POST /list_available_slots` | booking | Khung giờ trong một ngày | | |
| `POST /create_booking` | booking | Đặt lịch | | ✓ |
| `POST /reschedule_booking` | booking | Đổi lịch | ✓ | ✓ |
| `POST /cancel_booking` | booking | Huỷ lịch | ✓ | ✓ |
| `POST /check_stock` | stock | Tồn kho | | |
| `POST /list_products` | product | Danh mục và giá sản phẩm (mục 7) | | |
| `POST /create_request` | request | Ghi nhận yêu cầu hoàn tiền / đổi trả / mã giảm giá | ✓ | ✓ |

Doanh nghiệp chỉ cần cài endpoint của các **nhóm** mình khai báo trong `/meta`; nhóm nào không khai báo thì agent không có tool của nhóm đó. Nên khai báo đủ nhóm nghiệp vụ thật của mình — ví dụ phòng gym bán phụ kiện và đồ drink tại quầy thì khai báo `stock` và cài `/check_stock`; muốn agent báo giá sản phẩm từ chính hệ thống của mình (thay vì tài liệu tri thức) thì khai báo `product` và cài `/list_products`.

## 3. `GET /meta`: doanh nghiệp tự mô tả

Đây là phần giúp agent "hiểu" từng doanh nghiệp mà BizCare không phải viết code riêng:

| Trường | BizCare dùng để |
|---|---|
| `order.label`, `order.code_example`, `order.code_hint` | Viết mô tả tool `get_order` cho đúng cách tiệm gọi ("đơn hoa", "đăng ký gói tập"), để agent nhận ra mã khách đưa và biết hỏi khách tìm mã ở đâu |
| `booking.label`, `booking.code_example` | Mô tả các tool lịch hẹn ("lịch tư vấn hoa cưới", "lịch tập lớp nhóm / PT") |
| `booking.services` | Danh sách giá trị `service_id` agent được dùng khi xem giờ trống |
| `booking.customer_fields` | Khi đặt lịch, ngoài SĐT cần hỏi khách thêm gì (`full_name`, `member_code`, `email`) |
| `booking.extra_fields` | Trường riêng của tiệm khi đặt lịch (vd ngày cưới, địa điểm). BizCare thêm các trường này vào tham số tool `create_booking` và gửi trong `extra` |
| `stock.label`, `stock.note` | Mô tả tool `check_stock`; `null` thì tắt tool này |
| `product.label`, `product.note`, `product.categories` | Mô tả tool `list_products`; `categories` (id + tên nhóm) thành danh sách giá trị agent được dùng để lọc. `null` thì tắt tool này |
| `request_types` | Loại yêu cầu tiệm nhận qua `create_request` |
| `max_failed_verifications` | Số lần khách được nhập sai mã / SĐT trong một hội thoại trước khi bị khoá tra cứu (theo `policy.yaml`) |
| `locations` | Giá trị `location_id` hợp lệ và tên chi nhánh để đọc cho khách |

## 4. Xác minh danh tính (endpoint có dấu ✓)

1. So **cả mã và SĐT người đặt** với dữ liệu. SĐT người nhận hàng không dùng để xác minh.
2. Không có mã, hoặc có mã mà SĐT không khớp: **trả cùng một lỗi** `404 NOT_FOUND_OR_MISMATCH`, body giống hệt nhau, để không ai dò được mã nào có tồn tại.
3. Khi khớp, trả kèm `customer.phone_masked` dạng `0912 xxx 678`. BizCare đối chiếu lại lần nữa trước khi cho agent xem dữ liệu.
4. Việc đếm số lần sai và khoá hội thoại do BizCare làm, theo `max_failed_verifications`.

## 5. Lệnh ghi và `dry_run`

- Lệnh ghi **mặc định ghi thật**: BizCare chỉ gọi `create_booking` / `reschedule_booking` / `cancel_booking` / `create_request` sau khi khách đồng ý rõ ràng ở tin nhắn kế tiếp, với đúng tham số khách đã đồng ý.
- `dry_run` là trường **tuỳ chọn, mặc định `false`**. Khi BizCare cần số liệu để hỏi khách (phí, mức hoàn, việc cần duyệt), nó gửi `dry_run: true`: doanh nghiệp kiểm tra đủ mọi điều kiện (khung giờ, phí, mức hoàn tiền, việc cần duyệt) nhưng **không ghi gì**, rồi trả `outcome: "preview"`.
- `summary` do doanh nghiệp viết: agent đọc nguyên câu này để hỏi khách xác nhận, nên phải nêu đủ giờ, phí, mức hoàn tiền, việc cần duyệt.
- Kết quả ghi thật: `outcome: "done"`, hoặc `outcome: "pending_approval"` (HTTP 202) nếu cần nhân viên duyệt (vd huỷ mất cọc, hoàn tiền vượt ngưỡng). Khi chờ duyệt thì **chưa** được huỷ / đổi thật.

## 6. Khung giờ và `slot_id`

- `list_available_slots` trả **cả khung đã kín** (`available: false` kèm `reason`), để agent trả lời được câu "lớp này còn chỗ không".
- `slot_id` do doanh nghiệp tự đặt, miễn duy nhất (vd `studio@2026-10-21T09:00`, `ZUMBA01@2026-10-26T19:30`). BizCare truyền lại **nguyên văn** khi đặt hoặc đổi lịch.
- Khung đã kín lúc đặt / đổi: trả `409 SLOT_UNAVAILABLE` kèm `details.alternatives`, tối đa 5 khung còn trống gần giờ khách muốn nhất.

## 7. Danh mục sản phẩm (`list_products`)

- Mọi trường của body đều tuỳ chọn: `query` (từ khoá tên / thành phần, so khớp không phân biệt dấu và hoa thường), `category` (id trong `product.categories`), `sku`, `min_price_vnd`, `max_price_vnd`. Body rỗng `{}` = xem danh mục.
- Trả `items` (tối đa 20 sản phẩm khớp nhất) và `total` (tổng số sản phẩm khớp). Mỗi sản phẩm: `sku`, `name`, `category`, `price_vnd`, `unit`, `description`, tuỳ chọn `available` (còn bán / còn hàng ở ít nhất một chi nhánh).
- Đây là lệnh đọc: BizCare chờ tối đa 5 giây và thử lại khi lỗi 5xx / quá giờ như mọi lệnh đọc khác.
- Tồn kho từng chi nhánh vẫn là việc của `/check_stock`; `/list_products` chỉ trả lời "tiệm có gì, giá bao nhiêu".
- Khách hỏi giá có nêu tên sản phẩm thì BizCare tra danh mục này trước. Danh mục không có kết quả (vd khách hỏi gói dịch vụ, gói tập) hoặc API lỗi thì BizCare trả lời phần đó từ kho tri thức, nên tài liệu bảng giá vẫn nên giữ trong kho tri thức.

## 8. Enum

| Enum | Giá trị |
|---|---|
| `OrderStatus` | `pending` chờ xác nhận / thanh toán · `confirmed` · `processing` đang chuẩn bị · `delivering` · `completed` · `failed` giao không thành công · `active` gói đang hiệu lực · `expired` · `cancelled` · `refunded` |
| `PaymentStatus` | `unpaid` · `partially_paid` · `paid` · `refund_pending` · `partially_refunded` · `refunded` |
| `FulfillmentType` | `delivery` giao tận nơi · `pickup` khách tới lấy · `on_site` dùng dịch vụ tại cơ sở |
| `BookingStatus` | `confirmed` · `completed` · `cancelled` · `no_show` |
| `StockStatus` | `in_stock` · `low_stock` · `out_of_stock` |
| `RequestType` | `refund` · `exchange` · `discount` (khách gửi qua `create_request`) · `cancellation` · `reschedule` (tiệm tự tạo khi huỷ / đổi lịch cần duyệt) |
| `RequestStatus` | `pending_approval` · `approved` · `rejected` · `completed` |
| `WriteOutcome` | `preview` · `done` · `pending_approval` |

Trạng thái nội bộ khác thì quy về giá trị gần nhất về mặt nghiệp vụ và ghi đúng chữ của tiệm vào `status_label`. Ví dụ tiệm hoa: hợp đồng cưới đã ký, sự kiện chưa diễn ra → `confirmed` với `status_label` "Đã ký hợp đồng".

## 9. Lỗi

Mọi lỗi có dạng `{"error": {"code": "...", "message": "câu tiếng Việt", "details": {...}}}`.

| `code` | HTTP | Khi nào |
|---|---|---|
| `INVALID_INPUT` | 422 | Thiếu trường, sai định dạng, `slot_id` không tồn tại |
| `UNAUTHORIZED` | 401 | Sai hoặc thiếu `X-Api-Key` |
| `NOT_FOUND_OR_MISMATCH` | 404 | Sai mã **hoặc** sai SĐT (mục 4) |
| `SLOT_UNAVAILABLE` | 409 | Khung đã kín; `details.alternatives` là khung gợi ý |
| `NOT_ALLOWED` | 409 | Chính sách không cho phép: quá hạn đổi / huỷ, quá số lần đổi trong tháng... `message` nêu lý do và mã luật |
| `INTERNAL_ERROR` | 500 | Lỗi phía doanh nghiệp; BizCare thử lại rồi báo khách, không bịa trạng thái |

## 10. Ví dụ

Tra đơn, mã và SĐT khớp:

```http
POST {workspace_url}/get_order
{"order_code": "MM10131", "phone": "0393826437"}

200 {"order": {"code": "MM10131", "status": "delivering", "status_label": "Đang giao",
     "customer": {"full_name": "Quách Yến Thảo", "phone_masked": "0393 xxx 437"},
     "total_vnd": 2375000, "fulfillment": {"type": "delivery", "scheduled_date": "2026-10-16",
     "window_label": "08:00–10:00"}, ...}}
```

Cùng mã đó nhưng SĐT sai, hoặc mã không tồn tại:

```http
404 {"error": {"code": "NOT_FOUND_OR_MISMATCH",
     "message": "Không tìm thấy thông tin khớp với mã và số điện thoại đã cung cấp."}}
```

Thêm ví dụ khung giờ, đặt lịch preview (`dry_run: true`), huỷ cần duyệt, đổi sang lớp đã kín, xem danh mục theo nhóm + khoảng giá: [examples/exchanges.json](examples/exchanges.json).

## 11. Checklist cho doanh nghiệp mới

1. Viết `/meta`, khai báo các nhóm nghiệp vụ có hỗ trợ.
2. Cài các endpoint của nhóm đó theo [openapi.yaml](openapi.yaml).
3. Chạy bộ kiểm tra tuân chuẩn với địa chỉ API của mình (chỉ dựa vào `/meta`, không cần dữ liệu mẫu):
   ```
   BUSINESS_API_URL=https://api.tiem-cua-ban.vn/bizcare pytest backend/tests/business_api/test_conformance.py
   ```
4. Gửi `workspace_url` và API key cho BizCare qua portal.
