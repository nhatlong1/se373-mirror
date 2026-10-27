# Kịch Bản Quay Video Demo Báo Cáo Phase 1: Trọng Tâm UC-03

- **Học phần:** Phát triển Ứng dụng AI / Hệ thống Multi-Agent (SE373)
- **Đề tài:** **BizCare** – Nền tảng Trợ lý Helpdesk AI Đa Doanh nghiệp (Multi-tenant AI Agent Platform)
- **Use Case Trọng Tâm Nghiệm Thu Phase 1:** **UC-03: Dynamic Business Agent Loop (Tra cứu nghiệp vụ động)**
- **Thời lượng video:** 3 phút – 3 phút 45 giây
- **Mục tiêu:** Chứng minh trọn vẹn 4 tiêu chuẩn nghiệm thu của Phase 1 với trọng tâm duy nhất là **UC-03**.

---

## 📋 Đối Chiếu 4 Tiêu Chí Phase 1 Tập Trung Vào UC-03

| # | Tiêu Chí Giảng Viên Yêu Cầu | Minh Chứng Trọng Tâm UC-03 Trong Video |
|---|-----------------------------|----------------------------------------|
| **1** | Đăng ký nhóm 5 SV, đề tài, use case & người sở hữu | Giới thiệu Nhóm 2, đề tài BizCare, công bố **UC-03** là use case nòng cốt bàn giao trong Phase 1. |
| **2** | Khởi tạo repo, CI, codebase ứng dụng & codebase agent | Monorepo hoàn chỉnh: `frontend/` (widget chat), `backend/` (FastAPI + `UC03Agent`), `mock_apis/`, CI GitHub Actions với kiểm tra linting & security. |
| **3** | Agent loop với $\ge$ 2 tool, 1 skill, có log từng bước | `UC03Agent` loop (ReAct max 6 turns), 2 tools (`get_order` & `check_stock`), 1 skill (`WorkspaceService` tải schema động không hardcode), log từng bước với PII masking. |
| **4** | 1 use case chạy được từ app tới agent, $\ge$ 10 eval cases | Demo E2E trực tiếp từ Web Widget &rarr; Backend &rarr; `UC03Agent` &rarr; Mock API Mộc Miên (Port 8010); chạy bộ eval UC-03 với 20 kịch bản chuẩn hoá. |

---

## 🛠 Chuẩn Bị Trước Khi Quay (Pre-recording Setup)

Khởi động sẵn 4 dịch vụ ở 4 cửa sổ terminal:
1. **Mock API Mộc Miên Florist (Cổng 8010):**
   ```powershell
   backend\.venv\Scripts\python -m mock_apis moc-mien-florist --port 8010
   ```
2. **FastAPI Backend (Cổng 8000):**
   ```powershell
   cd backend
   .venv\Scripts\python src/main.py
   ```
3. **Frontend Next.js Widget (Cổng 3000):**
   ```powershell
   cd frontend
   pnpm dev
   ```
4. **Website Demo Mộc Miên (Cổng 5500):**
   ```powershell
   node demo/serve.mjs
   ```

**Chuẩn bị sẵn trên màn hình:**
- Tab trình duyệt 1: `http://localhost:5500/moc-mien/` (Mộc Miên Florist)
- Cửa sổ VS Code / Terminal: Đang chạy sẵn `backend\.venv\Scripts\python tools/view_trace.py -f`

---

## 🎬 Kịch Bản Chi Tiết Từng Phân Cảnh (Scene-by-Scene Script)

---

### SCENE 1: Giới Thiệu Nhóm, Đề Tài 03 & Trọng Tâm Bàn Giao Phase 1 (UC-03)
- **Thời lượng:** `0:00 - 0:40` (40 giây)
- **Màn hình hiển thị:** Slide mở đầu hiển thị:
  - Tên đề tài: **Đề tài 03 — Helpdesk Agent (Tên sản phẩm: BizCare)**
  - Nhóm 2 (5 thành viên) kèm bảng phân công 5 use case phủ trọn vẹn 8 mảng kiến thức K1–K8 theo mục 3.1 đề cương:
    1. **SV 1:** UC-01 — Phân loại ý định & Định tuyến hội thoại (K1, K5)
    2. **SV 2:** UC-02 — RAG tri thức chính sách & FAQ (K3, K7)
    3. **SV 3:** **UC-03 — Tra cứu nghiệp vụ động qua Tool (K1, K2)** *(Use case trọng tâm bàn giao Phase 1)*
    4. **SV 4:** UC-06 — Bộ nhớ hội thoại & PII Masking / Observability (K4, K8)
    5. **SV 5:** UC-07 — Hoàn tiền, đổi trả có người duyệt (K5, K8)
  - Logo / mockup 2 doanh nghiệp mẫu độc lập: **Mộc Miên Florist** (bán lẻ hoa tươi) và **Iron Việt Fitness** (dịch vụ thể hình).
- **Lời thoại (Voiceover):**
  > *"Kính chào quý thầy cô và các bạn! Hôm nay, Nhóm 2 xin trình bày video báo cáo nghiệm thu Phase 1 – Bootstrap dự án môn học SE373.*
  >
  > *Đề tài của nhóm chúng em là **Đề tài 03: Helpdesk Agent – Xây dựng nền tảng trợ lý CSKH AI đa doanh nghiệp (BizCare)**.*
  >
  > *Nhóm gồm 5 thành viên với sự phân công 5 use case nòng cốt phủ đủ 8 mảng kiến thức từ K1 đến K8 theo đúng đề cương môn học.*
  >
  > *Theo yêu cầu của Phase 1: cần chọn ra 1 use case hoàn chỉnh chạy từ ứng dụng tới agent kèm tối thiểu 10 eval cases, nhóm chúng em tập trung bàn giao trọn vẹn **UC-03: Vòng lặp Agent tra cứu nghiệp vụ động (Dynamic Business Lookup)**.*
  >
  > *Sau đây, nhóm xin bắt đầu với kiến trúc codebase và quy trình tích hợp liên tục CI/CD."*

---

### SCENE 2: Kiến Trúc Codebase & Pipeline CI/CD Của UC-03
- **Thời lượng:** `0:35 - 1:10` (35 giây)
- **Màn hình hiển thị:** VS Code cấu trúc monorepo và file `.github/workflows/ci.yml`.
- **Lời thoại (Voiceover):**
  > *"Để phục vụ cho UC-03, nhóm đã thiết lập cấu trúc monorepo phân tách rõ ràng:*
  > - *Tại `frontend/`: Ứng dụng chat widget xây dựng bằng Next.js 16, có thể nhúng vào bất kỳ website doanh nghiệp nào qua thẻ `embed.js`.*
  > - *Tại `backend/`: Xây dựng bằng FastAPI, chứa tầng điều phối `UC03Agent` kết nối trực tiếp với LLM và hệ thống công cụ nghiệp vụ.*
  > - *Tại `mock_apis/`: Hệ thống giả lập API nghiệp vụ độc lập của từng doanh nghiệp như tiệm hoa Mộc Miên Florist tại cổng 8010.*
  > - *Mọi thay đổi đều được kiểm soát chất lượng tự động qua GitHub Actions CI với Ruff linter, quét rò rỉ mã bí mật detect-secrets và bộ test tự động."*
- **Thao tác terminal:**
  ```powershell
  backend\.venv\Scripts\python -m pytest backend/tests/test_uc03_agent.py backend/tests/test_chat_endpoint.py -q
  ```
  *(Hiển thị kết quả test đơn vị của agent và endpoint chat pass 100%).*

---

### SCENE 3: Live Demo E2E – Use Case UC-03 Chạy Từ Ứng Dụng Tới Agent
- **Thời lượng:** `1:10 - 2:20` (70 giây)
- **Màn hình hiển thị:** Mở trình duyệt tại trang `http://localhost:5500/moc-mien/`.
- **Thao tác & Lời thoại (Voiceover):**
  > *"Bây giờ, nhóm xin minh họa luồng thực tế của UC-03 chạy từ giao diện web tới agent.*
  >
  > *Đây là website tiệm hoa Mộc Miên Florist được nhúng widget chat BizCare ở góc phải.*
  >
  > *Tình huống 1: Khách hàng hỏi đơn nhưng chưa xác thực số điện thoại:*
  > *(Gõ vào chat):* **'Dạ cho em kiểm tra đơn hoa MM10131'**
  >
  > *Thầy cô có thể thấy: Agent loop tuân thủ nghiêm ngặt chính sách bảo vệ dữ liệu khách hàng. Agent không tự ý gọi API tra cứu đơn khi chưa có số điện thoại chính chủ, mà lịch sự yêu cầu khách hàng cung cấp số điện thoại đã đặt hàng để xác minh.*
  >
  > *Tình huống 2: Khách hàng cung cấp đầy đủ thông tin để kích hoạt Tool 1 (`get_order`):*
  > *(Gõ vào chat):* **'Số điện thoại người đặt là 0393826437 nha shop'**
  >
  > *Ngay lập tức, `UC03Agent` phân tích cú pháp, gọi tool `get_order`, kết nối API cổng 8010 của Mộc Miên Florist. Agent xác minh đúng chị Quách Yến Thảo, kiểm tra trạng thái đơn hàng và phản hồi rõ ràng: Đơn đang trong trạng thái 'Đang giao' trong khung giờ 08:00 đến 10:00!*
  >
  > *Tình huống 3: Kích hoạt Tool 2 (`check_stock`) tra cứu tồn kho:*
  > *(Gõ vào chat):* **'Tiệm mình còn hoa lan hồ điệp trắng không shop?'**
  >
  > *Agent tự động nhận diện ý định tra cứu sản phẩm, gọi tool `check_stock` và trả về ngay số lượng tồn kho còn sẵn tại tiệm!"*

---

### SCENE 4: Cận Cảnh Agent Loop, Kỹ Năng Động (Skill) & Ghi Log Từng Bước
- **Thời lượng:** `2:20 - 3:05` (45 giây)
- **Màn hình hiển thị:** Chuyển sang terminal đang chạy `backend\.venv\Scripts\python tools/view_trace.py`.
- **Lời thoại (Voiceover):**
  > *"Để kiểm chứng cơ chế bên dưới của UC-03, chúng em mở công cụ giám sát trace log:*
  >
  > 1. *Về **Agent Loop**: `UC03Agent` chạy trên chu trình ReAct, giới hạn an toàn tối đa 6 bước gọi tool, có cơ chế Grounding Check đối chiếu dữ kiện thực tế để chống ảo giác (hallucination).*
  > 2. *Về **Kỹ năng động (Skill)**: Agent sở hữu skill tải động schema qua `WorkspaceService`. Agent không bị hardcode cấu trúc của tiệm hoa, mà đọc siêu dữ liệu và hợp đồng API trực tiếp từ hệ thống của doanh nghiệp.*
  > 3. *Về **Log từng bước (Step Logging)**: Mỗi lượt trao đổi đều được ghi lại đầy đủ: độ trễ từng bước (latency), số lượng token tiêu thụ, chi phí USD ước tính, tham số tool và kết quả API.*
  > 4. *Đặc biệt, module PII Masker tự động che giấu số điện thoại khách hàng thành `[REDACTED_PHONE]` trước khi lưu vết, bảo đảm tuyệt đối quyền riêng tư."*

---

### SCENE 5: Bộ Đánh Giá Chất Lượng Cho UC-03 ($\ge$ 10 Eval Cases)
- **Thời lượng:** `3:05 - 3:35` (30 giây)
- **Màn hình hiển thị:** Terminal VS Code chạy kiểm thử bộ kịch bản đánh giá `evals/uc03/`.
- **Thao tác terminal:**
  ```powershell
  backend\.venv\Scripts\python -m evals.uc03.tool_selection --cases evals/uc03/cases.jsonl --check
  ```
- **Lời thoại (Voiceover):**
  > *"Để bảo đảm chất lượng theo tiêu chí của Phase 1, nhóm đã xây dựng bộ đánh giá tự động cho UC-03 tại `evals/uc03/`.*
  >
  > *Bộ dữ liệu bao gồm **20 kịch bản kiểm thử chuẩn hóa** (gấp đôi yêu cầu tối thiểu 10 cases). Bộ eval đo lường chính xác khả năng tự chọn tool của LLM, xử lý trường hợp thiếu tham số, trường hợp từ chối tra cứu khi chưa đủ thông tin, và kiểm tra tính hợp lệ của tham số trước khi gọi API."*

---

### SCENE 6: Tổng Kết
- **Thời lượng:** `3:35 - 3:45` (10 giây)
- **Màn hình hiển thị:** Slide kết thúc hiển thị: *UC-03 Phase 1 Delivery Complete*.
- **Lời thoại (Voiceover):**
  > *"Như vậy, use case trọng tâm UC-03 đã được nhóm hoàn thiện trọn vẹn từ giao diện web, agent loop 2 tools, skill tải động, ghi vết chi tiết đến bộ đánh giá 20 cases.*
  >
  > *Xin chân thành cảm ơn quý thầy cô và các bạn đã theo dõi!"*
