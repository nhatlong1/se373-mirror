# Portal — Khối Cấu hình & Kết nối (P3-T11): hướng dẫn chạy và kiểm thử thủ công

Issue #59. Màn hình S6–S11 nằm trong `/portal`, cạnh khối Tri thức (S1–S5, P3-T10). Chỉ tài khoản **chủ doanh nghiệp**
thuộc đúng workspace mới mở được; mọi API nằm dưới `/api/v1/portal/*` (`backend/src/api/v1/endpoints/portal.py`).

| Màn | Tab | Làm gì | Dữ liệu lưu ở đâu (agent đọc lại mỗi tin nhắn) |
|---|---|---|---|
| S6 | 🤖 Trợ lý | Tên trợ lý, lời chào (bắt buộc có thông báo AI), giọng thương hiệu, giờ nhân viên trực | `widget.json`, `brand_voice.md`, `agent.yaml` của workspace |
| S7 | 🏪 Doanh nghiệp | Tên hiển thị, hotline, Zalo, **ngưỡng điểm liên quan**, hạn lưu hồ sơ, các trường hợp cần nhân viên duyệt câu trả lời | `widget.json`, `agent.yaml` |
| S8 | 🧩 Mã nhúng | Đoạn `<script>` + public key, allowlist domain, đổi key, kiểm tra 1 domain | `widget.json` |
| S9 | 💬 Fanpage | Page ID + page token (mã hoá phía server), xác minh webhook, đăng ký nhận tin, kiểm tra kết nối | `data/channels.db` (không commit) |
| S10 | 📊 Thống kê | Số lượt, hội thoại, độ trễ TB/p95, token, chi phí, theo UC/ý định/reviewer/ticket | đọc `traces/<ws>/trace.jsonl`, ticket DB |
| S11 | 🔍 Trace | Danh sách run theo ngày → hội thoại; chi tiết: node, phân loại, đoạn truy xuất (doc_id + phiên bản), tool call, skill, review, token + chi phí | đọc `traces/<ws>/trace.jsonl` |

`WORKSPACE_CONFIG_DIR` mặc định là `mock_apis/data`, nên sửa ở portal sẽ làm đổi file mẫu trong repo. Test xong chạy
`git checkout mock_apis/data` để trả về bản gốc (hoặc đặt `WORKSPACE_CONFIG_DIR` sang một bản copy).

---

## 1. Chuẩn bị

1. `.env` ở gốc repo phải theo `.env.example` mới nhất: có nhóm `QDRANT_*`, `FS_S3_*`, `EMBEDDING_*`, `MODEL_ID`,
   `WORKSPACE_API_URLS` (thiếu là backend không khởi động) và **khoá LLM còn hạn** (khoá hết hạn → mọi câu trả lời là câu
   dự phòng, trace không có token).
2. Bật 5 terminal như README §6.1 (mock API 8010 + 8001, backend 8000, frontend 3000, web mẫu 5500). Frontend phải gọi
   backend thật (`frontend\.env.local` không được để `NEXT_PUBLIC_USE_MOCK=true`).
3. Mở http://localhost:3000/portal, đăng nhập `owner_mocmien` / `password123`.

---

## 2. Kịch bản kiểm thử theo DoD

### K1 — S6: đổi cấu hình trợ lý, tin trả lời kế tiếp đổi theo, không redeploy

1. Mở web mẫu http://localhost:5500/moc-mien/, hỏi: `Đơn MM10131 sđt 0393826437 tới đâu rồi?` Ghi lại cách trợ lý xưng hô.
2. Portal → tab **🤖 Trợ lý**. Thử xoá chữ "AI" khỏi lời chào → nút Lưu bị khoá, có lỗi đỏ. Thử gõ
   `Xin chào, ai cần gì cứ hỏi` → vẫn lỗi (chữ "ai" = "người nào", không phải thông báo AI).
3. Đặt tên trợ lý `Hoa Mai`, lời chào `Dạ, Mộc Miên xin chào quý khách! Em là Hoa Mai, trợ lý AI của tiệm.`,
   thêm vào cuối giọng thương hiệu:
   `- Luôn gọi khách là "quý khách" (không dùng "anh/chị") và kết thúc câu trả lời bằng "Mộc Miên luôn sẵn lòng ạ!"`
   → **Lưu**. **Không** tắt/bật lại backend.
4. Quay lại widget, hỏi tiếp một câu (vd. `Còn đơn đó giao lúc mấy giờ?`).
   **Mong đợi:** câu trả lời gọi "quý khách", kết thúc bằng câu mới (UC-08 cũng đọc luật mới nên không sửa ngược lại).
5. Trong widget bấm "Cuộc trò chuyện mới" (hoặc mở tab ẩn danh) → tin nhắn đầu là lời chào mới + câu hướng dẫn nút "Gặp nhân viên".
6. Giờ trực: đặt `08:00 → 08:30` (ngoài giờ hiện tại), lưu, nhắn `Cho tôi gặp nhân viên`. **Mong đợi:** trợ lý nói nhân viên
   sẽ liên hệ khi vào ca, không hứa gọi ngay. Đặt lại `07:00 → 21:00`.

### K2 — S7: cấu hình doanh nghiệp + ngưỡng liên quan

1. Tab **🏪 Doanh nghiệp**: khung phải hiện thông tin từ API nghiệp vụ (tên, ngành, 2 chi nhánh).
2. Đổi hotline thành `0292 3 999 999` → Lưu → widget cuộc trò chuyện mới hiện hotline mới (lời chào ghi cả hotline và Zalo).
   Nhắn `Cho tôi gặp nhân viên` → câu trả lời có `hotline 0292 3 999 999 / Zalo 0939 868 186`. Xoá Zalo, lưu, hỏi lại → chỉ còn
   hotline. Gõ hotline `gọi em nha` → lỗi.
3. (Cần kho tri thức UC-02, xem README §5.3) Hỏi `Tiệm có mấy chi nhánh?` → có trả lời kèm nguồn. Kéo ngưỡng liên quan lên `0.95`,
   lưu, hỏi lại → **Mong đợi:** "chưa có thông tin" (đoạn dưới ngưỡng không được dùng). Trả về `0.65`.
4. Khung "Duyệt phản hồi trước khi gửi khách": 5 ô Khiếu nại, Hoàn tiền / đổi trả, Yêu cầu gặp nhân viên, Khách bức xúc,
   Dữ liệu chưa khớp hệ thống, mặc định bật hết. Nhắn `Hoa đơn MM10131 giao trễ, sđt 0393826437, tôi muốn khiếu nại` →
   **Mong đợi:** khách nhận câu báo cần nhân viên xem lại, bản nháp vào hàng chờ duyệt. Bỏ ô **Khiếu nại** → Lưu → mở
   `mock_apis/data/moc-mien-florist/agent.yaml` thấy `review_triggers: [refund_return, human_request, angry, ungrounded_facts]`
   → nhắn lại câu khiếu nại → trợ lý trả lời ngay, không chờ duyệt. Workspace khác (Iron Việt) không bị ảnh hưởng. Bật lại ô.

### K3 — S8: mã nhúng + allowlist có hiệu lực

1. Tab **🧩 Mã nhúng** → **Copy mã nhúng**. Dán vào trang mẫu P3-T13 (`demo/moc-mien/index.html`, thay thẻ `<script ... embed.js>`
   cũ) → mở http://localhost:5500/moc-mien/ → widget chạy.
2. Allowlist: bỏ `127.0.0.1` → **Lưu danh sách** → mở http://127.0.0.1:5500/moc-mien/ → **Mong đợi:** thẻ "Nhúng Widget bị Từ chối (403)".
   Thêm lại `127.0.0.1` → Lưu → tải lại trang → widget hiện.
3. Ô "Kiểm tra một tên miền": `shop-moi.vn` → bị từ chối; thêm `https://Shop-Moi.vn/trang-chu` vào danh sách (tự chuẩn hoá thành
   `shop-moi.vn`) → Lưu → kiểm tra lại `www.shop-moi.vn` → được phép (subdomain). Thử thêm `*.shop.vn` → báo lỗi.
4. **Đổi public key** → trang 5500 tải lại hiện "Public Key Không Hợp Lệ (401)" → dán mã nhúng mới → chạy lại.
   Xong thì `git checkout demo mock_apis/data` để trả file mẫu.

### K4 — S9: kết nối fanpage thử nghiệm, nút kiểm tra báo xanh, token không lộ

**Một lần cho cả nhóm (tài khoản Facebook chung):**

1. Tạo fanpage thử nghiệm (tên hư cấu, không trùng doanh nghiệp thật — de_tai_03 §1.5.4).
2. https://developers.facebook.com → **My Apps → Create App** → loại *Business* (hoặc "Other") → thêm sản phẩm **Messenger**.
   App giữ ở **Development mode**, không gửi App Review (§1.5.2). Thêm tài khoản của các bạn test vào **App roles → Testers**
   (chế độ development chỉ nhận tin từ người có vai trò trong app).
3. **App settings → Basic → App secret** → điền `MESSENGER_APP_SECRET` trong `.env`. Tự đặt một chuỗi ngẫu nhiên cho
   `MESSENGER_VERIFY_TOKEN`.
4. Mở tunnel cho backend: `cloudflared tunnel --url http://localhost:8000` (hoặc `ngrok http 8000`) → điền địa chỉ https vào
   `PUBLIC_BASE_URL` → **khởi động lại backend** (biến .env chỉ đọc lúc khởi động).
5. **Messenger → API Setup → Generate access token** cho fanpage (Page access token, bắt đầu `EAA...`). Page ID ở cùng màn đó.

**Trên portal (tab 💬 Fanpage):**

1. Bước 1: nhập Page ID, tên, Page access token → **Lưu fanpage**. Ô token tự xoá; dòng gợi ý đổi thành "🔒 Đã lưu token (mã hoá)".
2. Bước 2: **Thử đường dẫn webhook** → xanh nếu tunnel tới được backend và verify token đúng (bước tự thử, chưa tính là Meta xác minh).
3. Meta App → **Messenger → Webhooks → Callback URL** = ô Callback URL trên portal, **Verify token** = `MESSENGER_VERIFY_TOKEN`
   → **Verify and save**. Tải lại tab Fanpage → dòng "Meta gọi xác minh webhook" thành **Đã xác minh**.
4. **Đăng ký nhận tin nhắn** (gọi `POST /{page-id}/subscribed_apps` với `messages, messaging_postbacks`).
5. Bước 3: **Kiểm tra kết nối** → **Mong đợi:** huy hiệu "Kết nối OK" và 5 mục đều Đạt (token đúng fanpage, đã đăng ký nhận tin,
   app secret, Meta đã xác minh webhook, token đã lưu).
6. Token không lộ: F12 → Network → xem phản hồi của `PUT/GET /api/v1/portal/fanpage` và `POST .../check`: không có chuỗi `EAA...`.
   Tìm chuỗi token trong cửa sổ backend và trong `data/channels.db` (mở bằng Notepad): không thấy. Backend gửi token cho Meta qua
   header `Authorization`, không đặt trong URL nên log `httpx` cũng không có.
7. Thử token sai (dán bừa) → Kiểm tra → mục "Token hợp lệ" Không đạt, thông báo lỗi của Meta có token bị che `***`.

> Nhận tin từ Messenger rồi trả lời qua Send API là phần P3-T12 (`services/messenger.py`): đọc token bằng
> `services.fanpage.page_token(workspace_id)`, tìm workspace theo page bằng `services.fanpage.workspace_for_page(page_id)`.
> Bước 4 "Tin nhắn thật trên fanpage" của tab này hiện các lần gửi đó. Round-trip và test cửa sổ 24 giờ:
> [`MESSENGER_SETUP.md`](MESSENGER_SETUP.md) §4.

### K5 — S10: dashboard thống kê

1. Tab **📊 Thống kê**, chọn 7/14/30/90 ngày: số lượt, hội thoại, độ trễ TB và p95, token, chi phí; biểu đồ theo ngày (rê chuột để
   xem số); các bảng theo UC, nhánh xử lý, ý định, reviewer, nhân viên duyệt, ticket.
2. Tab "Đánh giá" (dashboard eval) đã gỡ khỏi giao diện portal (#94). Kết quả eval vẫn chạy bằng
   `backend\.venv\Scripts\python -m evals.run --all --offline --tag baseline` và nằm ở `evals/results/`; API `/portal/evals`
   vẫn giữ.

### K6 — S11: trace explorer hiển thị trace 6 UC, từ chối workspace khác

1. Trên widget Mộc Miên, cùng một cuộc trò chuyện, gửi lần lượt:
   - `Đơn MM10131 sđt 0393826437 tới đâu rồi?` → UC-01, UC-03, UC-08
   - `Tiệm có mấy chi nhánh?` → UC-02 (đoạn truy xuất có doc_id + phiên bản nếu bật kho tri thức)
   - `Hoa giao bị dập hết, tôi muốn khiếu nại đơn MM10131, sđt 0393826437` → UC-04 (ticket)
   - tin thứ 2 trở đi có UC-06 (nạp N tin trước của hội thoại; nén context nếu đặt `COMPACTION_TURN_THRESHOLD=4`).
2. Tab **🔍 Trace** → chọn ngày / hội thoại / run. **Mong đợi:** huy hiệu UC trên từng run; trang chi tiết có đủ: các node (tên,
   thời gian), phân loại UC-01, đoạn truy xuất, tool call (tham số, kết quả, thời gian), skill đã gọi, review của reviewer (từng vòng,
   findings) và của nhân viên, token + chi phí theo nguồn, tin nhắn đã che PII, JSON gốc.
3. Cô lập workspace:
   - Đăng xuất, đăng nhập `owner_ironviet` → tab Trace chỉ có run của Iron Việt.
   - Dùng token của chủ Mộc Miên gọi trace của Iron Việt → **403**:
     ```powershell
     $login = Invoke-RestMethod -Method Post -Uri http://localhost:8000/api/v1/auth/login -ContentType "application/json" -Body '{"username_or_email":"owner_mocmien","password":"password123"}' # pragma: allowlist secret
     Invoke-WebRequest -Uri http://localhost:8000/api/v1/portal/traces -Headers @{ Authorization = "Bearer $($login.token)"; "X-Workspace-ID" = "iron-viet-fitness" }
     # -> lỗi 403 "Truy cập chéo workspace bị từ chối"
     ```
   - Run ID của Iron Việt gọi với `X-Workspace-ID: moc-mien-florist` → 404 (chỉ tìm trong file trace của workspace mình).

---

## 3. Test tự động

```powershell
cd backend
.venv\Scripts\python -m pytest -q tests\portal\test_portal_config.py tests\orchestrator\test_workflow_trace.py
cd ..
backend\.venv\Scripts\python backend\scripts\check_hardcoded_config.py
```

`test_portal_config.py` kiểm: RBAC 401/403, lời chào thiếu thông báo AI bị từ chối, đổi giọng/ngưỡng tới được prompt UC-02/UC-03
và config agent ngay (một instance FaqAgent giữ nguyên), allowlist thêm/bớt có hiệu lực tức thì, đổi key vô hiệu mã cũ, token
không có trong phản hồi API / file DB / URL gọi Meta (Graph API giả), kiểm tra kết nối xanh sau khi webhook được xác minh và
đăng ký nhận tin, trace explorer gộp các dòng của một run và không trả run của workspace khác, dashboard và đọc kết quả eval.

## 4. Thay đổi ngoài màn hình portal

- Trace workflow (`agents/orchestrator/graph.py`) ghi thêm: danh sách node + thời gian, skill đã gọi theo node, token + chi phí
  của các lần gọi LLM trong workflow (UC-01/UC-02/UC-08; UC-03 vẫn ghi token trong dòng trace riêng), số tin nhắn trước đã nạp
  (UC-06), `version` của đoạn truy xuất UC-02.
- UC-02 đọc `brand_voice.md` và ngưỡng liên quan ở mỗi câu hỏi (trước đây giữ bản đọc lần đầu tới khi khởi động lại backend).
- `load_brand_voice` thêm dòng tên trợ lý (từ `widget.json`) để agent tự giới thiệu đúng tên.
- Widget lấy tên hiển thị, lời chào, hotline, Zalo từ `/api/chat/widget-config` (`profile`) nên đổi ở portal là widget đổi theo.
- Workspace tạo mới được cấp public key ngay (trước đây `widget.json` không có `public_key` làm widget-config lỗi 500) và lời chào
  mặc định có thông báo AI.
- Webhook GET (`hub.challenge`) ghi lại thời điểm Meta xác minh để S9 hiển thị.
