# Kịch Bản Quay Video Demo Báo Cáo Phase 1: Bootstrap Dự Án

- **Học phần:** Phát triển Ứng dụng AI / Hệ thống Multi-Agent (SE373)
- **Đề tài:** **BizCare** – Nền tảng Trợ lý Helpdesk AI Đa Doanh nghiệp (Multi-tenant AI Agent Platform)
- **Nhóm thực hiện:** Nhóm 2 (5 thành viên)
- **Thời lượng dự kiến:** 3 phút 30 giây – 4 phút 30 giây
- **Mục tiêu:** Đáp ứng trọn vẹn 4 tiêu chí nghiệm thu của Phase 1 (Tuần 7).

---

## 📋 Checklist 4 Tiêu Chí Phase 1 Đối Chiếu Trong Video

| # | Yêu Cầu Của Giảng Viên (Phase 1) | Vị Trí Trong Video | Bằng Chứng Thể Hiện |
|---|----------------------------------|-------------------|----------------------|
| **1** | Đăng ký nhóm 5 SV, đề tài, use case & người sở hữu | **Scene 1 (0:00 - 0:40)** | Slide phân công 5 thành viên + 5 use case tương ứng |
| **2** | Khởi tạo repo, CI, codebase ứng dụng & codebase agent | **Scene 2 (0:40 - 1:20)** | Cấu trúc monorepo (`frontend`, `backend`, `mock_apis`) & GitHub Actions CI (`.github/workflows/ci.yml`) |
| **3** | Agent loop với $\ge$ 2 tool, 1 skill, có log từng bước | **Scene 4 (2:30 - 3:20)** | `UC03Agent` loop, 2 tools (`get_order`, `check_stock`), skill schema động, log trace từng bước & PII masking |
| **4** | 1 use case chạy từ app tới agent, $\ge$ 10 eval cases | **Scene 3 & 5 (1:20 - 2:30 & 3:20 - 4:00)** | E2E chat tra cứu đơn hàng MM10131 từ web demo; chạy kiểm thử bộ eval với 20 kịch bản |

---

## 🛠 Chuẩn Bị Trước Khi Bấm Quay (Pre-recording Setup)

Mở 4 tiến trình dịch vụ ở 4 cửa sổ terminal riêng biệt (hoặc đã chạy sẵn dưới nền):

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
4. **Demo Website Server (Cổng 5500):**
   ```powershell
   node demo/serve.mjs
   ```

**Các tab trình duyệt / cửa sổ cần mở sẵn:**
- Tab 1: Trang chủ Mộc Miên Florist: `http://localhost:5500/moc-mien/`
- Tab 2: Terminal VS Code đã gõ sẵn lệnh: `backend\.venv\Scripts\python tools/view_trace.py -f`
- Tab 3: File GitHub Actions CI: `.github/workflows/ci.yml` trên VS Code hoặc GitHub

---

## 🎬 Kịch Bản Chi Tiết Từng Phân Cảnh (Scene-by-Scene Script)

---

### SCENE 1: Giới Thiệu Nhóm, Đề Tài & Phân Công Use Case
- **Thời lượng:** `0:00 - 0:40` (40 giây)
- **Màn hình hiển thị:** Slide mở đầu (hoặc README.md) hiển thị tên Nhóm 2, tên đề tài BizCare và bảng phân công thành viên.
- **Lời thuyết minh (Voiceover):**
  > *"Kính chào thầy cô và các bạn! Hôm nay, Nhóm 2 xin phép trình bày video báo cáo kết quả thực hiện Phase 1 – Bootstrap dự án môn học SE373.*
  >
  > *Đề tài của nhóm chúng em là **BizCare – Nền tảng Trợ lý Helpdesk AI Đa Doanh Nghiệp (Multi-tenant)**. Dự án được phát triển bởi nhóm 5 thành viên với sự phân công phụ trách các Use Case nòng cốt:*
  > 1. *Bạn [Tên TV1]: Phụ trách **UC-01** – Phân loại ý định & Định tuyến hội thoại (Intent Classification).*
  > 2. *Bạn [Tên TV2]: Phụ trách **UC-02** – RAG tri thức chính sách & Câu hỏi thường gặp doanh nghiệp.*
  > 3. *Bạn [Tên TV3]: Phụ trách **UC-03** – Vòng lặp Agent tra cứu nghiệp vụ động (Dynamic Business Lookup).*
  > 4. *Bạn [Tên TV4]: Phụ trách **UC-04** – Đặt lịch hẹn dịch vụ và xác nhận giao dịch.*
  > 5. *Bạn [Tên TV5]: Phụ trách **UC-06 & Observability** – Giám sát thực thi chu trình Agent và Bảo vệ thông tin nhạy cảm PII Masking.*
  >
  > *Sau đây, nhóm xin đi vào kiến trúc hệ thống và quy trình CI/CD."*

---

### SCENE 2: Khởi Tạo Repo, Codebase & CI Pipeline
- **Thời lượng:** `0:40 - 1:20` (40 giây)
- **Màn hình hiển thị:**
  - Cây thư mục trên VS Code: chỉ vào `backend/`, `frontend/`, `demo/`, `mock_apis/`, `evals/`.
  - Mở file `.github/workflows/ci.yml` và terminal chạy kiểm thử nhanh.
- **Lời thuyết minh (Voiceover):**
  > *"Để đáp ứng tiêu chuẩn phần mềm chuyên nghiệp, nhóm đã thiết lập cấu trúc monorepo phân tách rõ ràng:*
  > - *Thư mục `frontend/`: Ứng dụng widget chat xây dựng bằng Next.js 16 và React, cung cấp mã nhúng `embed.js` chỉ đúng 1 dòng script cho các doanh nghiệp.*
  > - *Thư mục `backend/`: Xây dựng bằng FastAPI, Pydantic v2 và kiến trúc Agent loop LangChain/LangGraph.*
  > - *Thư mục `mock_apis/`: Hệ thống dịch vụ giả lập API nghiệp vụ cho 2 tenant mẫu là tiệm hoa Mộc Miên Florist và phòng gym Iron Việt Fitness.*
  > - *Về quy trình Tích hợp liên tục (CI), nhóm cấu hình GitHub Actions tự động kiểm tra cú pháp với Ruff, quét rò rỉ bí mật với detect-secrets, và chạy toàn bộ bộ test tự động trước mỗi lần gộp code."*
- **Thao tác terminal minh hoạ:**
  ```powershell
  backend\.venv\Scripts\python -m pytest backend/tests/observability_tests/ -q
  ```
  *(Chỉ vào kết quả 21 passed hiển thị trong chưa đầy 1 giây).*

---

### SCENE 3: Demo Hoàn Chỉnh Use Case Chạy Từ Ứng Dụng Tới Agent (E2E)
- **Thời lượng:** `1:20 - 2:30` (70 giây)
- **Màn hình hiển thị:** Trình duyệt tại trang `http://localhost:5500/moc-mien/`.
- **Thao tác & Lời thuyết minh (Voiceover):**
  > *"Bây giờ nhóm xin minh hoạ tiêu chí cốt lõi: 1 use case hoàn chỉnh chạy từ giao diện người dùng tới Agent nghiệp vụ.*
  >
  > *Đây là website bán hàng mẫu của tiệm hoa Mộc Miên Florist. Doanh nghiệp chỉ cần nhúng 1 dòng script `embed.js` là widget chat BizCare đã xuất hiện ở góc dưới bên phải.*
  >
  > *Bây giờ, chúng ta đóng vai khách hàng hỏi thăm tình trạng đơn hàng:*
  > *(Gõ vào khung chat):* **'Kiểm tra giúp em đơn hoa MM10131'**
  >
  > *Quý thầy cô có thể thấy: Agent KHÔNG vội vàng gọi API tra cứu bừa bãi. Để tuân thủ chính sách bảo vệ dữ liệu khách hàng, Agent thông báo yêu cầu cung cấp Số điện thoại đặt hàng để xác minh danh tính.*
  >
  > *Bây giờ, khách hàng cung cấp số điện thoại:*
  > *(Gõ vào khung chat):* **'Dạ số điện thoại đặt hàng của em là 0393826437'**
  >
  > *Ngay lập tức, Agent nhận diện đầy đủ thông tin, kích hoạt tool `get_order`, gọi tới API nghiệp vụ cổng 8010 của tiệm hoa, xác minh khớp danh tính chị Quách Yến Thảo và phản hồi chính xác trạng thái đơn hàng 'Đang giao' trong khung giờ 08:00 - 10:00!*
  >
  > *Tiếp tục, chúng ta thử nghiệm tool thứ 2 - tra cứu tồn kho sản phẩm:*
  > *(Gõ vào khung chat):* **'Tiệm mình còn hoa lan hồ điệp trắng không shop?'**
  >
  > *Agent tự động phân tích và gọi tool `check_stock`, tra cứu kho và phản hồi ngay tiệm còn sẵn hàng!"*

---

### SCENE 4: Minh Hoạ Agent Loop, Kỹ Năng Động (Skill) & Log Từng Bước
- **Thời lượng:** `2:30 - 3:20` (50 giây)
- **Màn hình hiển thị:** Chuyển sang màn hình terminal VS Code đang chạy `tools/view_trace.py`.
- **Thao tác & Lời thuyết minh (Voiceover):**
  > *"Để kiểm chứng tiêu chí: Agent loop $\ge$ 2 tool, 1 skill và ghi log từng bước, nhóm xin mở màn hình giám sát Observability.*
  >
  > *Về **Agent Loop**: Nhóm cài đặt chu trình ReAct loop tại `UC03Agent`, cho phép LLM chủ động quyết định chuỗi gọi tool tối đa 6 bước, có cơ chế Grounding Check đối chiếu dữ kiện thực tế.*
  >
  > *Về **Skill**: Agent trang bị skill tải động OpenAPI schema thông qua `WorkspaceService`. Nghĩa là Agent hoàn toàn không bị hardcode cấu trúc của Mộc Miên hay Iron Việt, mà tự động thích ứng theo siêu dữ liệu của từng doanh nghiệp đăng ký.*
  >
  > *Về **Log từng bước & Observability**: Mỗi lượt gọi đều được hệ thống `HelpdeskTraceCallbackHandler` ghi vết tỉ mỉ:*
  > - *Đo lường chính xác độ trễ từng bước tính bằng mili-giây.*
  > - *Ghi nhận số token tiêu thụ và ước tính chi phí USD.*
  > - *Ghi rõ tên tool được gọi kèm tham số đầu vào và kết quả trả về.*
  > - *Đặc biệt, hệ thống PII Masker tự động che giấu 100% số điện thoại và thông tin nhạy cảm của khách thành `[REDACTED_PHONE]` trước khi lưu vết vào file JSONL, bảo đảm an toàn dữ liệu tuyệt đối."*

---

### SCENE 5: Bộ Đánh Giá Chất Lượng (Evaluation $\ge$ 10 Cases)
- **Thời lượng:** `3:20 - 4:00` (40 giây)
- **Màn hình hiển thị:** Terminal VS Code chạy script đánh giá `evals/uc03/tool_selection.py`.
- **Thao tác terminal:**
  ```powershell
  backend\.venv\Scripts\python -m evals.uc03.tool_selection --cases evals/uc03/cases.jsonl --check
  ```
- **Lời thuyết minh (Voiceover):**
  > *"Tiêu chí cuối cùng của Phase 1 là xây dựng bộ đánh giá với ít nhất 10 eval cases.*
  >
  > *Tại thư mục `evals/uc03/`, nhóm đã xây dựng bộ dữ liệu đánh giá chuẩn hoá gồm **20 kịch bản** kiểm thử khả năng tự chọn tool của Agent (vượt gấp đôi chỉ tiêu 10 cases của đề bài).*
  >
  > *Bộ eval bao gồm các trường hợp: khách hỏi bình thường, khách cung cấp thiếu số điện thoại, khách cung cấp thông tin sai lệch, và trường hợp không cần gọi tool.*
  >
  > *Ngoài ra, tại thư mục `evals/uc01/`, nhóm cũng đã chuẩn bị sẵn 18 kịch bản cho module Phân loại ý định, sẵn sàng cho các vòng nghiệm thu tiếp theo."*

---

### SCENE 6: Tổng Kết & Kế Hoạch Phase 2
- **Thời lượng:** `4:00 - 4:20` (20 giây)
- **Màn hình hiển thị:** Slide kết thúc hiển thị dòng chữ: *BizCare - Nhóm 2: Hoàn thành 100% mục tiêu Phase 1*.
- **Lời thuyết minh (Voiceover):**
  > *"Như vậy, Nhóm 2 đã hoàn thành xuất sắc toàn bộ 4 mục tiêu của Phase 1: từ khởi tạo hạ tầng monorepo, CI/CD, Agent loop đa công cụ, đến việc kết nối thành công ứng dụng thực tế và bộ đánh giá tự động.*
  >
  > *Trong Phase 2 sắp tới, nhóm sẽ tiếp tục hoàn thiện module RAG tri thức chính sách UC-02 và luồng phản biện Reviewer Multi-Agent UC-08.*
  >
  > *Xin chân thành cảm ơn thầy cô và các bạn đã chú ý lắng nghe!"*

---

## 💡 Mẹo Để Video Đạt Điểm Tối Đa (A+ Tips)

1. **Âm thanh rõ ràng:** Sử dụng tai nghe có mic chống ồn, nói to, dõng dạc, tốc độ vừa phải.
2. **Độ phân giải video:** Quay màn hình ở độ phân giải Full HD (1920x1080) với tỷ lệ 16:9 (dùng OBS Studio hoặc phím tắt `Windows + Alt + R`).
3. **Phóng to chữ code/terminal:** Trong VS Code, bấm `Ctrl + =` để tăng cỡ chữ lên 14–16px giúp người chấm dễ nhìn trên video.
4. **Không để lộ Secret:** Tuyệt đối không mở file `.env` chứa API Key lên màn hình khi quay video.
