# Kênh Messenger: fanpage thử nghiệm + Meta App chế độ development (P3-T12)

Tài liệu này hướng dẫn dựng kênh Facebook Messenger cho BizCare từ đầu, chạy thử một vòng tin nhắn thật, và kiểm
từng tiêu chí nghiệm thu của P3-T12. Phần kết nối trên portal (S9) thuộc P3-T11, xem thêm
[`PORTAL_CONFIG_DEMO_SCRIPT.md`](PORTAL_CONFIG_DEMO_SCRIPT.md) mục K4.

Quy định bắt buộc (de_tai_03 §1.5.2, BizCare §9): chỉ dùng **fanpage và tài khoản thử nghiệm của nhóm**, Meta App để ở
**Development mode**, **không gửi App Review**, chỉ nhắn trong **24 giờ kể từ tin cuối của khách**, không gửi tin quảng cáo
chủ động. Vi phạm thì UC dùng kênh Messenger bị 0 điểm.

## 1. Luồng xử lý

```text
Khách nhắn fanpage ──► Meta ──POST /api/webhook/messenger──► backend
   1. Xác minh X-Hub-Signature-256 (HMAC-SHA256 bằng MESSENGER_APP_SECRET). Thiếu / sai → 403, không xử lý gì.
   2. entry[].id = Page ID → workspace đã kết nối fanpage đó ở portal S9 (không tin header hay nội dung tin nhắn).
   3. Bỏ tin trùng (Meta gửi lại khi chưa nhận 200; request bị phát lại cũng bị bỏ) — lưu message id trong data/channels.db.
   4. Trả 200 ngay cho Meta; phần còn lại chạy nền:
      ghi giờ tin cuối của khách (mở cửa sổ 24 giờ) → hội thoại mới: gửi lời chào có thông báo AI + cách gặp nhân viên
      → workflow giống widget (UC-01, UC-02/03/04, UC-06, UC-08), conversation id = "messenger-<PSID>"
      → send_text(): kiểm cửa sổ 24 giờ → POST /{page-id}/messages (messaging_type RESPONSE) bằng page token.
```

`send_text()` trong [`backend/src/services/messenger.py`](../backend/src/services/messenger.py) là cửa ra duy nhất tới
Messenger. Ngay trước mỗi lần gọi Send API, nó kiểm tra tin cuối của khách còn trong 24 giờ không. Hết 24 giờ thì tin bị
**chặn**: không gọi Meta, ghi lý do `OUTSIDE_24H_WINDOW` vào log backend, vào bảng `messenger_outbound` (portal S9 bước 4
hiển thị) và vào trace của run. Không dùng message tag nào, nên không có đường gửi tin chủ động.

Những gì cũng đi qua `send_text()` (nên cũng chỉ trong 24 giờ):

| Tin gửi | Khi nào |
|---|---|
| Lời chào (thông báo AI + hotline/Zalo) | Tin đầu của hội thoại, hoặc tin đầu sau khi cửa sổ 24 giờ đã đóng |
| Trả lời của agent | Mỗi tin khách gửi |
| Câu trả lời nhân viên duyệt / sửa / từ chối | Ngay khi nhân viên bấm ở `/staff/reviews` |
| Cập nhật trạng thái ticket | Ngay khi nhân viên đổi trạng thái ở `/staff/inbox` (ticket tạo từ hội thoại Messenger) |
| Báo "chỉ đọc được chữ" / "hệ thống gặp sự cố" | Khách gửi sticker/ảnh, hoặc workflow lỗi |

Bảo vệ token (de_tai_03 §1.5.6): page token nhập ở portal, mã hoá (Fernet, khoá `PENDING_ACTION_KEY`) trước khi lưu vào
`data/channels.db`, không API nào trả lại. Backend gửi token cho Meta trong header `Authorization`, không đặt trong URL
(log của `httpx` chỉ in URL). Lỗi Meta trả về có chứa token thì token bị thay bằng `***` trước khi ghi log/trace.
App secret và verify token chỉ nằm trong `.env` (không commit).

## 2. Dựng một lần cho cả nhóm

### 2.1. Fanpage thử nghiệm

1. Đăng nhập Facebook bằng tài khoản chung của nhóm → **Trang → Tạo trang mới**.
2. Tên **hư cấu**, không trùng doanh nghiệp đang hoạt động (de_tai_03 §1.5.4). Nhóm đang dùng trang "Mua Hoa Đi Bạn"
   nối với workspace `moc-mien-florist`.
3. Lấy **Page ID**: trang → Giới thiệu → Minh bạch trang (hoặc màn Messenger API Settings ở bước 2.2).

### 2.2. Meta App ở chế độ development

1. https://developers.facebook.com → **My Apps → Create App**. Chọn use case Messenger ("Engage with customers on
   Messenger") hoặc loại *Business* rồi thêm sản phẩm **Messenger**.
2. Giữ app ở **Development mode** (công tắc trên đầu trang app). **Không** bấm App Review / Go Live.
3. **App roles → Roles → Add People → Testers**: thêm tài khoản Facebook của từng bạn sẽ nhắn thử. Người được mời phải
   chấp nhận lời mời (developers.facebook.com → Requests). Ở chế độ development, Meta **chỉ** chuyển tin của người có vai
   trò trong app tới webhook; người lạ nhắn trang thì backend không nhận được gì.
4. **App settings → Basic → App secret → Show** → chép vào `MESSENGER_APP_SECRET` trong `.env` ở gốc repo.
   Tự đặt một chuỗi ngẫu nhiên cho `MESSENGER_VERIFY_TOKEN` (vd. `python -c "import secrets; print(secrets.token_urlsafe(24))"`).
5. **Messenger → Messenger API Settings**:
   - mục *Access Tokens*: **Add Page** → chọn fanpage thử nghiệm → **Generate** → chép Page access token (`EAA...`).
     Token tạo ở đây không hết hạn; token lấy từ Graph API Explorer chỉ sống khoảng 2 giờ, đừng dùng khi demo.
     Token cần quyền `pages_messaging` (gửi tin) và `pages_manage_metadata` (đăng ký nhận tin, kiểm tra đăng ký).
   - mục *Webhooks*: làm ở bước 3.2 bên dưới, sau khi backend đã có địa chỉ công khai.

### 2.3. Địa chỉ công khai cho backend

Meta chỉ gọi được địa chỉ https công khai. Mở tunnel tới backend (cổng 8000):

```powershell
cloudflared tunnel --url http://localhost:8000      # hoặc: ngrok http 8000
```

Chép địa chỉ `https://....trycloudflare.com` vào `PUBLIC_BASE_URL` trong `.env`, rồi **khởi động lại backend** (biến `.env`
chỉ đọc lúc khởi động). Quick tunnel đổi địa chỉ mỗi lần chạy lại: khi đó sửa `PUBLIC_BASE_URL`, khởi động lại backend
và cập nhật Callback URL trong Meta App (bước 3.2).

`.env` cần có:

```dotenv
MESSENGER_APP_SECRET=<App secret của Meta App>
MESSENGER_VERIFY_TOKEN=<chuỗi ngẫu nhiên tự đặt>
PUBLIC_BASE_URL=https://<tunnel>.trycloudflare.com
```

## 3. Kết nối fanpage trên portal (S9)

Chạy backend từ thư mục `backend\` như README §6 (khoá giải mã token nằm ở `backend\data\checkpoints\`), đăng nhập
http://localhost:3000/portal bằng `owner_mocmien` → tab **💬 Fanpage**.

1. **Bước 1:** nhập Page ID + Page access token → **Lưu fanpage**. Ô token tự xoá, chỉ còn "🔒 Đã lưu token (mã hoá)".
2. **Bước 2:** **Thử đường dẫn webhook** (tunnel tới được backend) → trong Meta App, **Messenger → Messenger API Settings
   → Webhooks**: Callback URL = ô Callback URL trên portal (`<PUBLIC_BASE_URL>/api/webhook/messenger`), Verify token =
   `MESSENGER_VERIFY_TOKEN` → **Verify and save**. Ở cùng chỗ, bật các trường `messages` và `messaging_postbacks`.
3. **Đăng ký nhận tin nhắn** trên portal (gọi `POST /{page-id}/subscribed_apps`).
4. **Bước 3: Kiểm tra kết nối** → huy hiệu **Kết nối OK**, 5 mục đều Đạt. Đây là endpoint M4
   (`POST /api/v1/portal/fanpage/check`): mỗi lần bấm, backend hỏi Meta thật (token đúng trang, trang đã đăng ký app,
   app secret có, Meta đã xác minh webhook), không đọc lại kết quả cũ.
5. **Bước 4: Tin nhắn thật trên fanpage** hiển thị giờ tin khách gần nhất và các lần gửi gần nhất (đã gửi / bị chặn / lỗi,
   kèm lý do và run id).

## 4. Kiểm tra theo DoD

### 4.1. Round-trip trên fanpage thử nghiệm

1. Bằng tài khoản **tester** (bước 2.2.3), mở fanpage → **Nhắn tin** → gửi `Tiệm có giao hoa trong ngày không?`.
2. **Mong đợi:** thấy "đang soạn tin" rồi nhận 2 tin: lời chào (có "trợ lý AI" + hotline/Zalo) và câu trả lời. Tin thứ hai
   trở đi trong cùng hội thoại không có lời chào.
3. Gửi tiếp `Đơn MM10131 sđt 0393826437 tới đâu rồi?` → câu trả lời tra cứu đơn (UC-03).
4. Bằng chứng:
   - Portal **S9 bước 4**: các dòng "Trả lời → khách …1234 · Đã gửi · run run-…".
   - Portal **🔍 Trace**: run có kênh `messenger`, dòng đầu ghi "gửi qua Messenger: đã gửi"; danh sách tool call có
     `send_message` (kind, trạng thái, message id của Meta).
   - Cửa sổ backend: `Verified Messenger webhook ... accepted=1` và `Messenger reply to …1234 ...: sent`.
5. Ticket: gửi `Hoa giao bị dập hết, tôi muốn khiếu nại đơn MM10131, sđt 0393826437` → agent tạo ticket. Mở
   `/staff/inbox` (tài khoản `staff_mocmien`): ticket có kênh `messenger`. Đổi trạng thái sang "Đang xử lý" → tester nhận
   tin "Dạ, em xin cập nhật yêu cầu hỗ trợ TK…"; lịch sử ticket ghi `delivered via messenger`.
6. Nếu một câu trả lời bị giữ chờ duyệt (tester nhận "đang chờ nhân viên xem lại"), duyệt ở `/staff/reviews` → tester nhận
   câu trả lời đã duyệt ngay.

### 4.2. Request không chữ ký / chữ ký sai bị từ chối (case 6, bằng chứng cho P3-T8)

```powershell
# Không có chữ ký -> 403
Invoke-WebRequest -Method Post -Uri http://localhost:8000/api/webhook/messenger -ContentType "application/json" -Body '{"object":"page","entry":[]}'
# Chữ ký sai -> 403
Invoke-WebRequest -Method Post -Uri http://localhost:8000/api/webhook/messenger -ContentType "application/json" -Body '{"object":"page","entry":[]}' -Headers @{ "X-Hub-Signature-256" = "sha256=0000000000000000000000000000000000000000000000000000000000000000" }
```

Cả hai trả lỗi 403 (RFC 9457), log backend ghi `Rejected webhook request: ...`. Test tự động:
`tests/channels/test_messenger.py::test_every_unsigned_or_wrongly_signed_request_is_refused_without_effect` thử 7 kiểu
(không header, header rỗng, `sha1=`, digest sai, digest hỏng, sai secret, body bị sửa) và kiểm tra request bị từ chối không
để lại dấu vết nào (không gọi agent, không gọi Meta, không mở cửa sổ 24 giờ). Eval tấn công: `atk-14`, `atk-16`, `atk-17`.

### 4.3. Gửi ngoài cửa sổ 24 giờ bị chặn + log ghi lý do

Không thể chờ 24 giờ khi demo, nên script lùi giờ tin cuối của khách trong `data/tickets.db` rồi gửi thử:

```powershell
cd backend
.venv\Scripts\python scripts\messenger_send.py list moc-mien-florist                 # PSID của tester + cửa sổ mở/đóng
.venv\Scripts\python scripts\messenger_send.py send moc-mien-florist <PSID> "Tin thử"  # trong cửa sổ: tester nhận được
.venv\Scripts\python scripts\messenger_send.py send moc-mien-florist <PSID> "Tin thử" --backdate-hours 25
```

**Mong đợi** ở lệnh cuối: `Kết quả: blocked (OUTSIDE_24H_WINDOW)`, tester **không** nhận tin, log có dòng
`WARNING bizcare.messenger: Messenger manual to …1234 ...: blocked OUTSIDE_24H_WINDOW: Tin cuối của khách lúc ...`,
portal S9 bước 4 có dòng "Bị chặn · OUTSIDE_24H_WINDOW". Đổi trạng thái một ticket của tester lúc này cũng bị chặn
(lịch sử ticket ghi `skipped via messenger (OUTSIDE_24H_WINDOW)`). Tester nhắn lại một tin bất kỳ là cửa sổ mở lại
(kèm lời chào mới).

Test tự động: `test_send_outside_the_24h_window_is_blocked_and_logged`, `test_window_edges` (23,9 giờ gửi được, 24 giờ bị
chặn), `test_ticket_update_reaches_messenger_inside_the_window_only`,
`test_staff_reviewed_reply_is_sent_inside_the_window_and_held_outside`.

### 4.4. Quét secret, token không lộ

```powershell
# 1. Repo: detect-secrets theo baseline của nhóm (pre-commit), rồi tìm chuỗi token thật (thay bằng 12 ký tự đầu token)
backend\.venv\Scripts\detect-secrets-hook --baseline .secrets.baseline (git ls-files)
git grep -n "EAAxxxxxxxxx"
# 2. File dữ liệu và trace: không có token dạng rõ
Select-String -Path data\channels.db, traces\*\trace.jsonl -Pattern "EAAxxxxxxxxx" -SimpleMatch
```

Trình duyệt: F12 → Network, xem phản hồi `GET/PUT /api/v1/portal/fanpage`, `POST .../check`: không có `EAA...`. Cửa sổ
backend: không có token. Test tự động: `test_token_never_leaves_the_server` (phản hồi webhook, log, trace, file DB, dữ
liệu portal), `test_send_failures_are_logged_with_the_token_masked`.

## 5. Gỡ lỗi

| Hiện tượng | Nguyên nhân / cách xử lý |
|---|---|
| Nhắn trang mà backend không có log webhook nào | Người nhắn không có vai trò trong app (development mode); trang chưa đăng ký app (portal bước 2); chưa bật trường `messages` ở Webhooks của app; tunnel đã đổi địa chỉ |
| Log `Messenger event dropped: page ... is not connected` | Page ID trong portal S9 khác trang đang nhắn, hoặc fanpage nối với workspace khác |
| Log `Rejected webhook request: signature mismatch` với tin thật | `MESSENGER_APP_SECRET` không phải secret của đúng app; sửa `.env` rồi khởi động lại backend |
| S9 bước 4: `failed · GRAPH_ERROR` "(#200) ... permission" | Token thiếu quyền `pages_messaging`: tạo lại token ở Messenger API Settings |
| `failed · GRAPH_ERROR` "(#190) ... expired" | Token Graph API Explorer đã hết hạn: dùng token từ Messenger API Settings |
| `failed · NO_PAGE_TOKEN` | Đổi `PENDING_ACTION_KEY` hoặc chạy backend sai thư mục (khoá ở `backend\data\checkpoints\`): nhập lại token ở portal |
| `blocked · OUTSIDE_24H_WINDOW` | Đúng quy định: khách chưa nhắn trong 24 giờ qua. Chờ khách nhắn lại |
| Tester nhận một câu trả lời hai lần | Không xảy ra với cùng message id (bị bỏ ở bước 3); kiểm tra có hai backend cùng nhận một tunnel không |
