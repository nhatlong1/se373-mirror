# Audit cấu hình: một nguồn sự thật cho giá trị hardcode

Chỗ kiểm tra: BizCare §3.5.a, §3.7.a, §2.2.b, §4.2, §4.3; de_tai_03 §1.5, §2.1, §4.2; rubric HR-07, mục 5.

## 1. Cấu hình nằm ở đâu

| Lớp | Chứa gì | File |
|---|---|---|
| Mặc định BizCare | 5s timeout, 2 retry, 6 tool call/lượt, 2 vòng tự sửa, 30 ngày lưu hồ sơ (tối đa 90), ngưỡng liên quan 0,65, compaction 30/40, model mặc định, địa chỉ dịch vụ phụ | `backend/src/core/config.py:37-60` (chỉ khai báo ở đây) |
| `.env` | Secret, model, giới hạn chung toàn nền tảng | `.env.example` (đủ biến, có chú thích) |
| Theo workspace | Ngưỡng liên quan, ngưỡng compaction, retention, giờ nhân viên trực, token API (đã niêm phong) | `<WORKSPACE_CONFIG_DIR>/<workspace_id>/agent.yaml` |
| Chính sách, giọng thương hiệu | `policy.yaml`, `brand_voice.md` của doanh nghiệp | cùng thư mục với `agent.yaml` |

`WORKSPACE_CONFIG_DIR` mặc định là `mock_apis/data` (cùng chỗ với `meta.json` của doanh nghiệp mẫu).
Thứ tự ưu tiên: `agent.yaml` > `.env` > mặc định BizCare. Code agent chỉ gọi `load_agent_config(workspace_id)`
(`core/config.py:638`), `load_policy()` (`:692`), `load_brand_voice()` (`:706`); không đọc `os.getenv` cho các giá trị này.

**Validation khi khởi động:** `main.py:37` gọi `validate_config_on_startup()` (`core/config.py:733`). Giá trị sai kiểu,
ngoài khoảng (timeout ≤ 0, `MAX_TOOL_CALLS=0`, ngưỡng > 1, retention > 90, giờ trực sai định dạng), khoá lạ trong
`agent.yaml` hoặc secret để chữ thường thì backend dừng ngay, không chạy nửa vời.

**Secret (de_tai_03 §1.5, BizCare §6):** secret chỉ ở `.env` (không commit, CI chạy detect-secrets). Secret của
doanh nghiệp trong `agent.yaml` phải ở dạng `sealed:...` (Fernet, `backend/scripts/seal_secret.py`, khoá
`PENDING_ACTION_KEY`); chữ thường bị từ chối lúc khởi động. Mọi trường secret có `repr=False` nên không lọt vào
log / trace khi in config (`core/config.py:163-178, 250-259, 544, 573, 586`).

## 2. Checklist audit (vị trí cũ trên `main` → chỗ đã dọn)

| # | Mục bắt buộc | Vị trí cũ (main) | Đã dọn |
|---|---|---|---|
| 1 | workspace_id / tên doanh nghiệp | `tools/workspace.py:34` (docstring có id + cổng), `memory/compaction.py:258` (ví dụ JSON), `tools/api_client.py:155` ("Mộc Miên API"), `business_api/contract.py:252-253` (ví dụ OpenAPI) | Viết lại trung lập; ví dụ OpenAPI = `demo-business` (đã sinh lại `docs/business-api/openapi.yaml`) |
| 2 | Ngưỡng điểm liên quan | `services/knowledge/retriever.py:22` (0,65 cứng); `.env.example` có `KB_MIN_DENSE_SCORE` / `KB_MIN_SPARSE_SCORE` nhưng code không đọc | `agent.yaml: kb_relevance_threshold` → `agents/uc02_faq/agent.py:103-117`; retriever chỉ lấy mặc định từ config (`retriever.py:24`); biến chết thay bằng `KB_RELEVANCE_THRESHOLD` |
| 3 | Timeout tool | `tools/api_client.py:21`, `tools/ticket_store.py:40`, `schemas/customer_profile.py:29`, `utils/pii_mask.py:83` (`"15.0"`), `services/knowledge/embedder.py:251` (30s) | `TOOL_TIMEOUT_SECONDS` → `api_client.py:57-59`, `ticket_store.py:74-77`, `memory/customer_profile.py:128-130`; `PII_TRACER_TIMEOUT` → `pii_mask.py:83-86`; `EMBEDDING_TIMEOUT_SECONDS` → `embedder.py:249-252` |
| 4 | Số retry | `tools/api_client.py:22`, `tools/ticket_store.py:41`, `schemas/customer_profile.py:30`, `services/knowledge/embedder.py:250,259` | `TOOL_MAX_RETRIES` (cùng chỗ mục 3); `EMBEDDING_MAX_RETRIES` → `embedder.py:252,262`; client theo workspace `tools/workspace.py:48-53` |
| 5 | Giới hạn tool call | `agents/uc03_agent/agent.py:76` (`max_tool_calls=6`) | `MAX_TOOL_CALLS` → `uc03_agent/agent.py:90` |
| 6 | Số vòng tự sửa | `agents/uc01_intent_extraction/workflow.py:113,317` (2), `agents/uc02_faq/agent.py:47` (`MAX_ATTEMPTS=2`) | `MAX_REPAIR_ROUNDS` → `workflow.py:122`, `uc02_faq/agent.py:122` (UC-02 nay theo cùng một nút: 1 lần viết + tối đa 2 lần sửa) |
| 7 | Base URL API giả lập | `tools/workspace.py:118` (`http://127.0.0.1:8001` cho MỌI workspace chưa cấu hình), `tools/workspace.py:80-85,105-110` (đường dẫn mock cứng) | Địa chỉ chỉ từ `WORKSPACE_API_URLS`; chưa cấu hình = client offline không gọi mạng (`workspace.py:57`); `meta.json` dự phòng đọc qua `workspace_file()` (`workspace.py:74`) |
| 8 | Tên model | `uc01/classifier.py:38`, `uc02_faq/agent.py:55`, `uc03_agent/agent.py:121`, `observability/tracer.py:55`, `observability/cost_calculator.py:32` (đều `gpt-4o-mini`) | `OPENAI_MODEL` / `MODEL_ID` / `UC02_MODEL` → một hàm dựng LLM `core/llm.py`; `classifier.py:40`, `uc02_faq/agent.py:49-50`, `uc03_agent/agent.py:127`, `tracer.py:57`, `cost_calculator.py:35` |
| 9 | Chuỗi thương hiệu | `uc02_faq/prompt.py:16`, `uc03_agent/prompt.py:90` (xưng hô cứng); "của tiệm" / "shop" trong lỗi tool (`tools/api_client.py`, `tools/service.py`), `uc02_faq/agent.py` (`NO_INFO_REPLY`), ví dụ "size giày/liệu trình" trong `uc03_agent/agent.py` | Prompt UC-02 / UC-03 nạp `brand_voice.md` của workspace (`uc02_faq/agent.py:136`, `uc03_agent/agent.py:372`); thiếu file thì dùng `DEFAULT_BRAND_VOICE` (`core/config.py:63`); câu cố định đổi sang "doanh nghiệp" / "nhân viên" trung lập |
| 10 | Retention, compaction theo workspace | `memory/customer_profile.py:106-127` + `memory/compaction.py:244-273` đọc JSON trong biến môi trường (`WORKSPACE_RETENTION_CONFIG`, `WORKSPACE_COMPACTION_CONFIG`), lỗi thì im lặng bỏ qua | `agent.yaml` (có validate) → `customer_profile.py:112`, `compaction.py:248` |
| 11 | Giờ làm việc | Chưa có | `agent.yaml: staff_hours` → prompt UC-03 (`uc03_agent/prompt.py:68-73`) |
| 12 | Địa chỉ dịch vụ phụ | `utils/pii_mask.py:30`, `observability/tracer.py:603,608` | `PII_TRACER_URL`, `LANGCHAIN_ENDPOINT`, `LANGCHAIN_PROJECT` → mặc định ở `core/config.py:54-57` |

**Kiểm tra tự động:** `python backend/scripts/check_hardcoded_config.py` quét mọi file `.py` trong `backend/src`
(trừ `core/config.py`): workspace id / tên doanh nghiệp (đọc từ `meta.json` của doanh nghiệp, nên doanh nghiệp mới
cũng được kiểm), số cho timeout / retry / tool call / vòng sửa / ngưỡng / retention (gán, giá trị mặc định của tham số,
keyword argument, `.get(..., số)`), URL / localhost, tên model. Chạy trong CI (job lint) và trong pytest
(`tests/test_config_driven.py`). Kết quả hiện tại: 0 vi phạm.

**Test hành vi theo config** (`backend/tests/test_config_driven.py`, 36 test): đổi `TOOL_MAX_RETRIES` → số lần gọi
API đổi (0 → 1 lần, 4 → 5 lần); đổi `TOOL_TIMEOUT_SECONDS` → timeout client đổi; `kb_relevance_threshold` trong
`agent.yaml` → retriever nhận đúng ngưỡng và câu dưới ngưỡng trả "chưa có thông tin"; `MAX_TOOL_CALLS`,
`MAX_REPAIR_ROUNDS`, compaction, retention theo workspace; config sai / secret chữ thường làm khởi động lỗi.

## 3. Năm skill (BizCare §4.2, de_tai_03 §4.2)

| Skill | Trước | Sau |
|---|---|---|
| `intent-extraction` | Không có (đã bị xoá ở commit b677ff8) | Viết mới theo đúng schema UC-01: contract, bảng ý định, validator thuần |
| `policy-answer` | Ví dụ dùng sản phẩm thật của doanh nghiệp mẫu; xưng hô cứng | Ví dụ hư cấu; giọng theo `brand_voice.md`; ngưỡng do chủ doanh nghiệp đặt |
| `order-lookup` | Bảng tiền tố mã + regex theo từng doanh nghiệp, cổng 8001/8010, mã đơn / chi nhánh thật, script có bảng `TENANT_PATTERNS` | Định dạng mã suy ra từ `code_example` trong `/meta` (giống `TenantProfile.code_pattern`); không địa chỉ, không cổng; thêm mục When to Use, Inputs and Outputs |
| `ticket-triage` | Số điện thoại trùng một khách thật trong dữ liệu mẫu | Số hư cấu |
| `reply-review` | Chỉ có trên nhánh P3-T2 | Lấy nguyên văn từ P3-T2 (để merge không xung đột); đã qua kiểm tra |

**Kiểm tra tự động:** `python backend/scripts/check_skills.py`: đủ 5 skill; front matter `name` / `description`;
đủ mục When to Use, Inputs and Outputs, Steps, Constraints, Examples, Final Check; không chứa workspace id, tên
doanh nghiệp, chi nhánh, dịch vụ, sản phẩm, mã đơn / lịch, SĐT khách của bất kỳ doanh nghiệp nào trong
`mock_apis/data`; không URL / cổng; thư mục `scripts/` chỉ có Python thuần (cấm `os`, `subprocess`, mạng, đọc file,
`eval` / `exec`...). Chạy trong CI và pytest. Kết quả hiện tại: đạt.

## 4. Thấy nhưng chưa đổi (ngoài danh sách bắt buộc)

- `utils/pii_mask.py:94` `_BUSINESS_CODE_RE` liệt kê tiền tố mã (MM, MS, TV, BKS...) để không che nhầm mã nghiệp vụ.
  Nên lấy từ `/meta` của các workspace; chưa đổi vì là luồng che PII, cần người phụ trách bảo mật kiểm lại.
- `schemas/customer_profile.py:44-47` danh sách trường hồ sơ có `shoe_size`, `treatment_plan`, `preferred_florist`
  (theo ngành). Nên gom về trường chung hoặc cấu hình theo workspace.
- Các câu trả lời cố định của nền tảng (money guard, thông báo ticket, đồng ý dữ liệu sức khoẻ, duyệt) vẫn xưng
  "em / anh/chị" theo giọng mặc định; `brand_voice.md` hiện chỉ điều khiển câu do LLM viết.
- `evals/` có model mặc định riêng (`evals/harness/llm.py:36,46`, `evals/uc03/tool_selection.py:171,180`), nằm ngoài
  code agent.
