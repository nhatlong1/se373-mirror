# Hướng dẫn liên kết Business API / Tool với Portal (và khắc phục điểm nghẽn các UC liên quan)

Tài liệu này hướng dẫn từng bước để đưa việc cấu hình **Business API** (`base_url`, API key, đồng bộ `/meta`) lên **Portal**, đồng thời vá các điểm nghẽn hiện tại ở **UC-01**, **UC-03**, **UC-08** để một doanh nghiệp mới đăng ký qua Portal hoạt động đầy đủ ngay mà không cần sửa `.env` hay khởi động lại server.

---

## 1. Bối cảnh & các vấn đề hiện tại cần xử lý đồng bộ

Hiện tại, chuẩn `Business API Contract v1.0` (`backend/src/business_api/contract.py`) đã cho phép BizCare bật tool và dựng schema động từ `GET {base_url}/meta`. Tuy nhiên, khi doanh nghiệp đăng ký tài khoản / tạo workspace mới qua Portal (`POST /api/v1/auth/register` hoặc `POST /api/v1/workspaces`), các mắt xích sau đang bị đứt hoặc chưa đồng bộ:

1. **Chưa có nơi lưu `base_url` trên Portal:** `WorkspaceAgentFile` (`backend/src/core/config.py`) đã có trường `business_api_token` (dạng `sealed:...`) nhưng chưa có `business_api_url`. `tools/workspace.py` (`workspace_urls()`) chỉ đọc biến môi trường `WORKSPACE_API_URLS`.
2. **Thiếu luồng kiểm tra & đồng bộ `/meta` từ Portal:** `WorkspaceProvisioner` (`backend/src/services/workspace_provisioning.py`) tạo `agent.yaml`, `policy.yaml`, `brand_voice.md`, `widget.json`, nhưng không tạo `meta.json`. Card `Thông tin từ API nghiệp vụ` trong `BusinessConfigPanel` (`_api_profile` ở `portal_settings.py`) đọc `meta.json` nên luôn trống với workspace mới.
3. **UC-01 ngắt sớm toàn bộ luồng chat khi thiếu `/meta`:** `UC01Workflow._prepare()` (`backend/src/agents/uc01_intent_extraction/workflow.py`) gọi `load_profile()` -> `load_workspace()`. Nếu chưa có URL và chưa có `meta.json`, `load_workspace()` ném `WorkspaceUnavailable`, khiến `_after_prepare()` rẽ thẳng sang `_failure()` và **chặn luôn cả UC-02 (RAG) lẫn UC-04 (Ticket)**.
4. **UC-03 sập khi chưa kết nối API ngoài:** `UC03Agent.__init__()` (`backend/src/agents/uc03_agent/agent.py`) gọi thẳng `load_workspace(workspace_id)` không bắt `WorkspaceUnavailable`, và `BizCareOrchestrator._uc03()` (`backend/src/agents/orchestrator/graph.py`) cũng không bọc ngoại lệ này. Workspace chỉ dùng ticket (UC-04) vẫn bị lỗi.
5. **Cache & đường dẫn cứng ở UC-08 Reviewer và `tools/workspace.py`:**
   - `tools/workspace.py` cache `_loaded[workspace_id]` trong RAM nên thay đổi URL/token/meta trên Portal không có hiệu lực ngay nếu không invalidate.
   - `backend/src/agents/uc08_reviewer/prompt.py` và `agent.py` đang trỏ cứng `_MOCK_DATA_DIR = _REPO_ROOT / "mock_apis" / "data"` thay vì `workspace_config_dir()`, đồng thời dùng `@lru_cache(maxsize=64)` cho `load_workspace_meta_summary`, `load_workspace_policy`, `load_workspace_brand_voice` khiến thay đổi trên Portal không áp dụng cho UC-08 tới khi restart.
6. **Lệch tên header xác thực với tài liệu contract:** `docs/business-api/README.md` §1 quy định header `X-Api-Key: <khoá>`, trong khi `BusinessApiClient.__init__()` (`backend/src/tools/api_client.py`) đang gửi `Authorization: Bearer {token}`.

---

## 2. Ràng buộc kỹ thuật của repo cần tuân thủ khi sửa

- **Zero-Regex ở khối Portal (`P3-T11`):** Các file `backend/src/schemas/portal_config.py`, `backend/src/services/portal_settings.py`, `backend/src/api/v1/endpoints/portal.py`, và `backend/tests/portal/test_portal_config.py` có quy tắc **`STRICT CONSTRAINT: No regular expressions are used in this module`**. Tuyệt đối không `import re`; dùng `urllib.parse.urlparse`, `str`, `frozenset`, và Pydantic validator.
- **Không hardcode URL / workspace ID / tên model (`backend/scripts/check_hardcoded_config.py`):**
  - Mọi file `.py` dưới `backend/src/` (trừ `core/config.py`) **không được chứa** chuỗi literal có `http://` hoặc `https://` (kể cả trong example/docstring/error message, trừ domain `.invalid` theo RFC 2606), không chứa ID/tên doanh nghiệp mẫu.
  - Khi cần kiểm tra scheme ở `schemas/portal_config.py` hoặc `services/portal_settings.py`, chỉ so sánh `parsed.scheme in ("http", "https")`.
- **Bảo vệ secret (`BizCare §6`):** Token luôn là **write-only** trên API Portal, lưu dạng `sealed:...` qua `security.sealed.seal()`, giải mã nội bộ khi gọi API ngoài, không bao giờ xuất hiện trong API response, log hay trace.

---

## 3. Kế hoạch triển khai theo từng lớp

### Bước 1 — Mở rộng config workspace & phân giải URL/header (`core/config.py`, `tools/workspace.py`, `tools/api_client.py`)

1. **Trong `backend/src/core/config.py`:**
   - Thêm trường `business_api_url: str | None = None` vào cả `WorkspaceAgentFile` và `AgentConfig`.
   - Thêm validator trên `WorkspaceAgentFile.business_api_url` (không dùng regex):
     - Cho phép `None` hoặc chuỗi rỗng -> chuẩn hoá thành `None`.
     - Parse bằng `urllib.parse.urlparse`: chỉ nhận scheme `http` / `https` (ở `APP_ENV=production` có thể bắt buộc `https` và chặn host nội bộ nếu cần chống SSRF), phải có `netloc`, không chứa khoảng trắng, không chứa userinfo (`user:pass@...`), bỏ `/` dư ở cuối (`rstrip("/")`).
   - Tách/bộc lộ helper `seal_secret(value: str) -> str` (hoặc gọi trực tiếp `security.sealed.seal`) để `portal_settings.py` niêm phong `business_api_token` thành `f"{SEALED_PREFIX}{seal(token)}"` trước khi ghi `agent.yaml`.

2. **Trong `backend/src/tools/workspace.py`:**
   - Cập nhật `workspace_urls()` hoặc thêm `resolve_workspace_url(workspace_id: str) -> str | None`:
     1. Ưu tiên đọc `load_agent_config(workspace_id).business_api_url` từ `agent.yaml`.
     2. Fallback sang biến môi trường `WORKSPACE_API_URLS` để giữ nguyên tương thích với các script/eval cũ.
   - Sửa `api_client_for(workspace_id, url)` truyền `cfg.business_api_token` và gắn thêm cache-invalidate:
     - Thêm hàm `invalidate_workspace(workspace_id: str) -> None` xoá `workspace_id` khỏi `_loaded`.
     - Trong `load_workspace(workspace_id)`, lưu kèm dấu vân tay cấu hình `(url, bool(token), token_hash_ngan)` hoặc cho phép kiểm tra thay đổi so với lần cache trước, tránh dùng cache cũ khi Portal vừa đổi URL/token.
   - Hỗ trợ chế độ **chưa nối Business API** trong `load_workspace()` (xem Bước 2).

3. **Trong `backend/src/tools/api_client.py`:**
   - Thống nhất header xác thực theo `docs/business-api/README.md` §1 (`X-Api-Key`) — hoặc cấu hình được tên header trong `core/config.py` nếu muốn giữ tương thích ngược với hệ thống đang đọc `Authorization: Bearer`.
   - Kiểm tra lại `backend/tests/tools/test_api_client.py` sau khi đổi.

---

### Bước 2 — Fallback an toàn cho workspace mới chưa có `/meta` (`tools/workspace.py`, `uc01`, `uc03`, `orchestrator`)

Mục tiêu: Doanh nghiệp vừa đăng ký trên Portal (chỉ có `agent.yaml`, `policy.yaml`, `brand_voice.md`, `widget.json`, **chưa** kết nối Business API) vẫn dùng được ngay **UC-01 + UC-02 (RAG) + UC-04 (Ticket) + UC-06 + UC-08**.

1. **Trong `backend/src/tools/workspace.py`:**
   - Thêm hàm `_minimal_meta(workspace_id: str) -> BusinessMeta`:
     - Đọc `brand_name` từ `widget.json` (nếu có) làm `name`, mặc định `industry="Dịch vụ khách hàng"`, `order=None`, `booking=None`, `stock=None`, `request_types=[]`.
   - Trong `load_workspace(workspace_id)`:
     - Khi `api is None` và không có `url` lẫn không có `meta.json`:
       - Nếu thư mục workspace tồn tại trong `workspace_config_dir()` (workspace hợp lệ do Portal cấp): trả về `Workspace(workspace_id, _offline_client(), _minimal_meta(workspace_id))` thay vì ném `WorkspaceUnavailable`.
       - Chỉ ném `WorkspaceUnavailable` khi workspace chưa cấu hình hoặc khi *đã có* `url` nhưng không đọc được `/meta` lẫn không có `meta.json` dự phòng.

2. **Kiểm tra dây chuyền các UC khi dùng `_minimal_meta`:**
   - **UC-01 (`backend/src/agents/uc01_intent_extraction/`):**
     - `TenantProfile.from_meta()` nhận `has_order=False`, `has_booking=False`; `supports()` vẫn cho phép `FAQ`, `PRICING`, `COMPLAINT`, `REFUND_RETURN`, `DISCOUNT_REQUEST`, `HUMAN_REQUEST`, `OUT_OF_SCOPE`.
     - Nếu `url` đã cấu hình nhưng server doanh nghiệp tạm sập ở một lượt chat nào đó (`load_profile` ném lỗi): nên bọc fallback nhẹ ở `UC01Workflow._prepare()` về minimal profile theo `widget.json` (hoặc ghi log cảnh báo) để khách vẫn hỏi FAQ / tạo ticket được thay vì rơi vào `_failure()`.
   - **UC-03 (`backend/src/agents/uc03_agent/agent.py` & `backend/src/agents/orchestrator/graph.py`):**
     - Với `_minimal_meta` (`order=None, booking=None, stock=None`):
       - `build_arg_models(meta)` trả `{}` -> `build_tools(ctx, self.service)` trả `[]`.
       - `UC03Agent.run()` vẫn gắn `build_ticket_tools(ctx, self.tickets)` (4 tool UC-04), và `format_capabilities(meta)` trả `"- Hỗ trợ CSKH chung"`.
     - Trong `BizCareOrchestrator._uc03()`: vẫn nên bọc `try ... except WorkspaceUnavailable` để nếu `/meta` lỗi bất ngờ khi API doanh nghiệp sập tạm thời, agent hạ cấp về tạo ticket CSKH / báo bảo trì thân thiện thay vì trả HTTP 500.

---

### Bước 3 — Thêm endpoint Portal cấu hình & kiểm tra `/meta` (`schemas/portal_config.py`, `services/portal_settings.py`, `api/v1/endpoints/portal.py`)

Làm theo đúng mẫu **S9 Fanpage** (`GET/PUT` + `POST .../check`):

1. **Trong `backend/src/schemas/portal_config.py` (không regex):**
   - `BusinessApiUpdate`:
     - `business_api_url: str | None = Field(default=None, max_length=500)` — validate qua helper không regex (`urlparse`, scheme `http`/`https`, bỏ `/` cuối). Cho phép `None` để ngắt kết nối API.
     - `business_api_token: str | None = Field(default=None, max_length=1024, repr=False)` — write-only; `None` hoặc chuỗi trắng nghĩa là giữ nguyên token cũ nếu đang cập nhật URL (giống `FanpageUpdate`), trừ khi thêm cờ `clear_token: bool = False`.
   - `BusinessApiCapabilitiesView`: tóm tắt `has_order: bool`, `has_booking: bool`, `has_stock: bool`, `request_types: list[str]`, `enabled_tools: list[str]` (tên các tool từ `UC03_TOOLS` sẽ được bật theo `build_arg_models(meta)`).
   - `GenericToolStatus` (#100): `BusinessApiView` và `BusinessApiCheckResult` luôn có `generic_tools`, liệt kê mọi tool trong `UC03_TOOLS` kèm `label`, `endpoint`, `capability`, `description` (lấy từ `ENDPOINTS`), `write`, `enabled` và lý do khi tắt (`not_connected` chưa kết nối, `not_synced` chưa đồng bộ `/meta`, `not_declared` `/meta` chưa khai báo nhóm). Tên hiển thị nằm ở `TOOL_LABELS` trong `services/portal_settings.py`.
   - `BusinessApiView`:
     - `connected: bool`
     - `business_api_url: str | None = None`
     - `token_saved: bool = False`
     - `meta_synced: bool = False`
     - `api_profile: dict[str, Any] = Field(default_factory=dict)`
     - `capabilities: BusinessApiCapabilitiesView | None = None`
     - **Tuyệt đối không** có trường trả về giá trị token.
   - `BusinessApiCheckResult`:
     - `ok: bool`
     - `checked_at: str`
     - `checks: list[ConnectionCheck]` (tái sử dụng `ConnectionCheck` có sẵn)
     - `capabilities: BusinessApiCapabilitiesView | None = None`
     - `api_profile: dict[str, Any] = Field(default_factory=dict)`

2. **Trong `backend/src/services/portal_settings.py` (không regex):**
   - `get_business_api_config(workspace_id) -> BusinessApiView`:
     - Đọc `read_agent_file(workspace_id)` để lấy `business_api_url` và `token_saved = bool(agent.business_api_token)`.
     - Đọc `meta.json` (nếu có) qua `BusinessMeta.model_validate` để dựng `api_profile` và `capabilities` (suy ra `enabled_tools` bằng cách gọi `build_arg_models(meta)` từ `tools/schemas.py`, không tự lặp lại điều kiện).
   - `save_business_api_config(workspace_id, payload: BusinessApiUpdate) -> BusinessApiView`:
     - Chuẩn bị `updates = {"business_api_url": payload.business_api_url}`.
     - Nếu `payload.business_api_url is None` (ngắt kết nối): cũng set `business_api_token: None` (hoặc theo `clear_token`) và xoá/không dùng `meta.json` cũ nếu cần.
     - Nếu `payload.business_api_token` có giá trị: niêm phong thành `f"{SEALED_PREFIX}{seal(payload.business_api_token)}"` trước khi gọi `update_agent_file(workspace_id, updates)`.
     - Gọi `invalidate_workspace(workspace_id)` (và clear cache UC-08 nếu còn) để lượt chat kế tiếp dùng cấu hình mới ngay.
   - `check_and_sync_business_api(workspace_id) -> BusinessApiCheckResult`:
     - Đọc URL từ `agent.yaml` (hoặc `workspace_urls()`), giải mã token nếu có qua `load_agent_config(workspace_id).business_api_token`.
     - Dùng `BusinessApiClient(url, timeout=..., max_retries=0, token=...)` gọi `GET /meta`.
     - Tạo danh sách `checks: list[ConnectionCheck]` cho 3 bước:
       1. `url_configured`: Đã cấu hình `business_api_url`.
       2. `reachable`: `GET /meta` trả HTTP 2xx và JSON hợp lệ.
       3. `contract_valid`: `BusinessMeta.model_validate(resp.data)` thành công **và** `meta.workspace_id == workspace_id` (chặn nối nhầm API của tenant khác).
     - Nếu cả 3 bước đều `ok`:
       - Ghi nguyên snapshot `meta.model_dump(mode="json")` vào `workspace_file(workspace_id, META_FILE_NAME)` bằng `_write_atomic()`.
       - Gọi `invalidate_workspace(workspace_id)`.
     - Trả về `BusinessApiCheckResult`.

3. **Trong `backend/src/api/v1/endpoints/portal.py` (không regex):**
   - Thêm 3 route dùng chung `Owner` (`require_portal_owner`) và `Tenant` (`get_tenant_context`, kiểm tra `X-Workspace-ID`):
     - `GET /business-api` -> `BusinessApiView`
     - `PUT /business-api` -> `BusinessApiView`
     - `POST /business-api/check` -> `BusinessApiCheckResult`
   - Đảm bảo không log token hay URL nhạy cảm nếu URL chứa query secret.

---

### Bước 4 — Sửa UC-08 Reviewer để nhận cấu hình Portal & `WORKSPACE_CONFIG_DIR` (`agents/uc08_reviewer/`)

1. **Trong `backend/src/agents/uc08_reviewer/prompt.py` và `agent.py`:**
   - Thay mọi tham chiếu `_MOCK_DATA_DIR` và `Path("mock_apis/data")` bằng `workspace_config_dir()`, `workspace_file()`, `configured_workspaces()`, `load_policy()`, `load_brand_voice()` từ `core/config.py`:
     - `load_workspace_meta_summary(workspace_id)`: đọc qua `load_workspace(workspace_id).meta` (hoặc `workspace_file(workspace_id, META_FILE_NAME)`).
     - `load_workspace_policy(workspace_id)`: đọc `workspace_file(workspace_id, POLICY_FILE)` (fallback `policy.json` trong `workspace_config_dir() / workspace_id`) + gắn `workspace_meta`.
     - `load_workspace_brand_voice(workspace_id)`: đọc `workspace_file(workspace_id, BRAND_VOICE_FILE)` (fallback `DEFAULT_BRAND_VOICE` nếu workspace mới chưa có file).
     - `_known_workspace_ids()` trong `agent.py`: dùng `configured_workspaces()` thay vì duyệt `_MOCK_DATA_DIR`.
2. **Xử lý cache:**
   - Bỏ `@lru_cache(maxsize=64)` trên `load_workspace_meta_summary`, `load_workspace_policy`, `load_workspace_brand_voice` (các file này rất nhỏ, `core/config.py` cũng đọc thẳng mỗi lượt để cập nhật từ Portal có hiệu lực ngay).
   - Lưu ý `_SESSION_POLICY_CACHE` đã có `fingerprint` của `policy` trong key nên thay đổi `policy.yaml` từ Portal `S7` sẽ tự miss cache và trích xuất lại đúng.

---

### Bước 5 — Cập nhật Frontend Portal (`frontend/src/types/`, `frontend/src/services/`, `frontend/src/components/portal/config/`)

1. **Trong `frontend/src/types/portalConfig.ts`:**
   - Khai báo `BusinessApiCapabilitiesView`, `BusinessApiView`, `BusinessApiUpdate`, `BusinessApiCheckResult` khớp schema backend.
2. **Trong `frontend/src/services/portalConfigService.ts`:**
   - Bổ sung `getBusinessApi(ws)`, `saveBusinessApi(ws, body)`, `checkBusinessApi(ws)` đi qua `request(...)` (đã tự đính kèm `Authorization: Bearer` + `X-Workspace-ID`).
3. **Trong `frontend/src/components/portal/config/BusinessConfigPanel.tsx` (hoặc tách component `BusinessApiCard.tsx` nhúng vào tab Doanh nghiệp):**
   - Đặt ngay phía trên / cùng cột với card `Thông tin từ API nghiệp vụ (chỉ đọc)` hiện tại:
     - Input `Base URL của Business API` (validate sơ bộ `http://` / `https://` ở client).
     - Input `API Key / Token` dạng password (có chú thích giữ trống để giữ khoá cũ, hiện badge `Đã lưu khoá` khi `token_saved === true` giống `FanpagePanel.tsx`).
     - Hai nút hành động rõ ràng: **Lưu kết nối** (`PUT /portal/business-api`) và **Kiểm tra & Đồng bộ `/meta`** (`POST /portal/business-api/check`).
     - Sau khi check thành công, tự refresh `BusinessConfigPanel` (`getBusiness`) để cập nhật ngay card `Thông tin từ API nghiệp vụ` (chi nhánh, ngành, múi giờ) và hiển thị bảng **Generic tools (Contract v1.0)** từ `generic_tools`: mọi tool chuẩn (`get_order`, `get_booking`, `list_available_slots`, `list_products`, `check_stock`, `create_booking`, `reschedule_booking`, `cancel_booking`) với nhãn "Đang bật" hoặc "Chưa implement" kèm lý do, cùng `extra_fields` của `create_booking`.
   - *(Tuỳ chọn tiện lợi cho UX)*: Trong `AuthModal` hoặc banner trống ở tab `Doanh nghiệp` khi mới đăng ký workspace xong, nhắc chủ doanh nghiệp nối `Business API` nếu muốn bật tra đơn / đặt lịch (còn FAQ & Ticket đã dùng được ngay).

---

### Bước 6 — Kiểm thử & Kiểm tra ràng buộc trước khi hoàn tất

1. **Test cần bổ sung (theo mẫu `backend/tests/portal/test_portal_config.py`, nhớ không dùng `import re` nếu viết trong file đó):**
   - **Workspace mới đăng ký qua Portal (chưa có `business_api_url` và chưa có `meta.json`):**
     - `UC01Workflow.classify()` không rơi vào `_failure()`, định tuyến đúng FAQ -> `UC-02`, khiếu nại -> `UC-03` tạo ticket `UC-04`.
     - `UC03Agent.run()` chỉ có 4 `TICKET_TOOLS`, không crash `WorkspaceUnavailable`.
   - **Lưu & đồng bộ từ Portal:**
     - `PUT /portal/business-api` lưu URL + sealed token vào `agent.yaml`, response không bao giờ chứa token thô; `agent.yaml` không chứa plain-text token.
     - RBAC: owner của workspace A gọi `/portal/business-api` với `X-Workspace-ID` của workspace B -> HTTP `403`.
     - `POST /portal/business-api/check`:
       - Khi `/meta` trả `workspace_id` khác -> trả `ok=false` ở check `contract_valid`, không ghi đè `meta.json`.
       - Khi `/meta` hợp lệ -> ghi `meta.json`, trả đủ `enabled_tools`, và ngay lượt chat tiếp theo (không restart) `UC-03` bật đúng tool theo `/meta` mới.
   - **UC-08 Reviewer:**
     - Khi đặt `WORKSPACE_CONFIG_DIR` sang `tmp_path`, sửa `brand_voice.md` / `policy.yaml` qua Portal được UC-08 đọc ngay ở lượt kế tiếp.

2. **Lệnh xác minh sau khi sửa:**
   ```powershell
   backend\.venv\Scripts\python.exe backend\scripts\check_hardcoded_config.py
   backend\.venv\Scripts\python.exe backend\scripts\check_skills.py
   backend\.venv\Scripts\python.exe -m pytest backend\tests\portal\ backend\tests\tools\ backend\tests\uc08\ backend\tests\test_uc01_workflow.py backend\tests\test_config.py -q
   backend\.venv\Scripts\python.exe -m evals.run --check
   ```
   Và phía frontend (trong `frontend/`):
   ```powershell
   npm test
   npm run build
   ```
