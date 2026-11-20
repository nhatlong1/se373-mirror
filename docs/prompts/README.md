# Cải tiến prompt (P3-T4): kết quả và cách kiểm chứng

Người phụ trách: Hoàng · Reviewer: Long · Nhánh: `P3-T4`

Mục tiêu: viết lại các prompt cho gọn và rõ, giảm token gửi lên model mỗi lượt, đồng thời chỉ dẫn LLM chặt hơn
(rõ mục đích, lý do, cách làm, định dạng đầu ra; có ví dụ; có bước suy luận; cho phép trả lời "không biết").
Kiến trúc và luồng 7 node (BizCare §4.1) **không đổi**: chỉ đổi nội dung prompt và gom chỗ dựng prompt về file
`prompt.py` của từng agent.

## 1. Phạm vi: mọi lời gọi LLM trong backend

| Lời gọi LLM | File prompt | Ghi chú |
|---|---|---|
| UC-01 phân loại ý định | `backend/src/agents/uc01_intent_extraction/prompt.py`, `schemas.py` | structured output `LLMIntentOutput` |
| UC-02 trả lời FAQ có trích dẫn | `backend/src/agents/uc02_faq/prompt.py`, `agent.py` (`FaqDraft`) | structured output `FaqDraft` |
| UC-03 agent loop (tra cứu, đặt lịch, ticket) | `backend/src/agents/uc03_agent/prompt.py`, `agent.py` | system prompt + khối ngữ cảnh mỗi lượt + mô tả tool |
| Mô tả tool UC-03 / UC-04 | `backend/src/tools/descriptions.py` | gửi kèm mọi request của UC-03 |
| UC-06 nén hội thoại | `backend/src/memory/compaction.py` (`build_compaction_prompt`) | |
| UC-08 Reviewer (4 lời gọi, thêm sau khi merge `main`, xem §9) | `backend/src/agents/uc08_reviewer/prompt.py`, `agent.py`, `backend/src/schemas/reply_review.py` | trích luật `policy.yaml`, trích luật `brand_voice.md`, review bản nháp, viết lại bản nháp |

Prompt vẫn không chứa dữ liệu riêng của doanh nghiệp nào (BizCare §4.2): tên, chi nhánh, mã mẫu đều lấy từ `/meta`
lúc chạy; test `test_workspace_required_and_prompt_has_no_hardcoded_tenant` vẫn pass.

## 2. Ràng buộc của ticket và cách áp dụng

| Ràng buộc | UC-01 | UC-02 | UC-03 | UC-06 |
|---|---|---|---|---|
| Rõ mục đích, lý do | Câu mở đầu nói đầu ra được code dùng để chọn bước tiếp theo nên phải chính xác | Nói rõ code sẽ đối chiếu từng con số và trích dẫn, sai là bị loại | Nói rõ dữ kiện chỉ đến từ kết quả tool | Nói rõ bản tóm tắt thay thế tin nhắn cũ và bị validator loại nếu thiếu mục |
| Rõ cách làm (step-by-step / chain of thought) | Điền theo thứ tự 1-5; `rationale` được đưa lên **trường đầu tiên** của schema nên model nêu ý định của khách trước khi chọn nhãn | Các bước 1-3; `citations` được đưa lên **trước** `answer` trong schema (chọn trích dẫn trước rồi mới viết câu trả lời) | Mục "Each turn" 4 bước: hiểu yêu cầu → đủ dữ liệu chưa (mã + SĐT) → gọi tool → trả lời từ kết quả | Quy tắc giữ thông tin đã xác minh và ticket đang chờ |
| Rõ định dạng đầu ra | Liệt kê trường, enum, định dạng ngày ISO | Định dạng `citations`, giọng thương hiệu, tối đa 4 câu | Giọng "em" / "anh/chị", không lộ mã trạng thái thô | Khung đầu ra 6 tiêu đề cố định |
| Có ví dụ (few-shot) | 3 ví dụ: nhiều ý định, khách giận, prompt injection | 1 ví dụ đầy đủ một bản nháp hợp lệ | — (tool schema đã định dạng tham số) | Khung mẫu (skeleton) của đầu ra |
| Prefilling | Thay bằng thứ tự trường của structured output (xem §6) | Như UC-01 | — | Khung đầu ra ở cuối prompt |
| Chặn hallucination, cho phép "không biết" | Không chắc thì chọn ý định gần nhất với `confidence < 0.5`; thực thể không có trong tin nhắn thì để trống | "Không biết là kết quả đúng; đoán là thất bại" → `answerable=false` | Không tool nào trả lời được, hoặc `not_found` / lỗi → nói "Dạ em chưa có thông tin này ạ" và đề nghị tạo ticket | Thiếu dữ kiện thì ghi "Không có", không bịa |

Thông báo AI bắt buộc (de_tai_03 §1.5) nằm ở frontend (`AiNoticeBanner`) và không đổi.

## 3. Thay đổi chính

- **UC-01**: viết lại `SYSTEM_TEMPLATE` gọn hơn, thêm 3 ví dụ (không trùng case nào trong `evals/uc01/cases.jsonl`),
  thêm quy tắc độ tin cậy thấp khi không chắc. `LLMIntentOutput.rationale` chuyển lên đầu (chỉ đổi thứ tự trường,
  không đổi kiểu, giá trị mặc định hay validator).
- **UC-02**: viết lại `SYSTEM_PROMPT` theo bước "trích dẫn trước, trả lời sau", thêm 1 ví dụ; `USER_TEMPLATE` bọc
  dữ liệu bằng thẻ `<history>`, `<sources>`, `<question>` để tách dữ liệu khỏi chỉ dẫn (chống injection từ tài
  liệu). `FaqDraft.citations` đứng trước `answer`.
- **UC-03**:
  - System prompt sắp lại: quy tắc cố định trước, thông tin doanh nghiệp sau, ngày hôm nay ở cuối, khối ngữ cảnh
    từng lượt sau cùng. Phần đầu prompt giống nhau giữa các lượt nên prompt caching của nhà cung cấp hiệu quả hơn.
  - Bỏ phần lặp: danh sách năng lực chỉ còn nhãn + mã mẫu (chi tiết đã có trong mô tả tool).
  - Khối ngữ cảnh từng lượt (tóm tắt, thông tin đã xác minh, hồ sơ khách quay lại, cảnh báo PII, thao tác chờ
    xác nhận, gợi ý UC-01) chuyển từ `agent.py` sang hàm thuần `build_uc03_context()` trong `prompt.py`, viết gọn
    lại. Logic chọn khối nào được đưa vào giữ nguyên. Tiêu đề khối giữ nhãn tiếng Việt cũ mà test/eval kiểm
    (`THÔNG TIN ĐÃ XÁC MINH`, `TUYỆT ĐỐI KHÔNG hỏi lại`, `HỒ SƠ KHÁCH HÀNG THÂN THIẾT QUAY LẠI`,
    `NGUYÊN TẮC BẢO VỆ (EV-MEMORY-04)`, `CHƯA THỰC HIỆN`).
- **Mô tả tool**: quy tắc bước xác nhận được nói đầy đủ một lần trong system prompt; ba tool ghi
  (`create_booking`, `reschedule_booking`, `cancel_booking`) chỉ giữ một câu cốt lõi (vẫn có
  `status=confirmation_required`). Mô tả ticket bỏ câu trùng với system prompt. Schema tham số không đổi.
- **UC-06**: prompt nén chuyển sang chỉ dẫn tiếng Anh + tiêu đề tiếng Việt, kết thúc bằng khung 6 mục giống hệt
  `ContextSummary.to_formatted_text()` (bản dự phòng khi không có LLM), nên đầu ra của model và của bản dự phòng
  cùng một định dạng mà validator đã chấp nhận.

## 4. Đo context window

### Cách đo

Script `backend/scripts/measure_prompt_context.py` bắt payload **thật** của từng lời gọi LLM bằng LLM giả
(không gọi mạng): system prompt, phần user/lịch sử, JSON schema của structured output hoặc của các tool đã
`bind_tools`. Đầu vào cố định (ngày, tin nhắn khách, nguồn KB, hội thoại mẫu) nằm trong script, nên chạy lại trên
cùng code cho cùng số. Vì script đi qua đúng đường code của agent, có thể chạy nó trên commit cũ và commit mới để
so sánh mà không cần sửa gì.

Kịch bản:
- `uc01_classify`: tin nhắn không dấu có hai ý + 2 dòng lịch sử.
- `uc02_draft`: 3 nguồn KB ngắn (giống nhau trước/sau), 1 câu hỏi.
- `uc03_cold_turn`: lượt đầu tiên, khách chỉ chào.
- `uc03_warm_turn`: khách quay lại: có tóm tắt cũ, thông tin đã xác minh, hồ sơ dài hạn, gợi ý UC-01.
- `uc06_compaction`: hội thoại 7 tin nhắn có tool result và ticket.

Đếm token bằng `o200k_base` (bộ tách token của họ gpt-4o / gpt-4o-mini). Chưa tính 3-4 token định dạng cho mỗi
message.

```bash
# Số "sau" (code hiện tại)
cd backend
uv run python scripts/measure_prompt_context.py --json ../docs/prompts/tokens_after.json

# Số "trước": bung commit cfebe73 (đầu nhánh P3-T4, trước khi sửa prompt) ra thư mục riêng,
# chép script sang rồi chạy. Không đụng tới working tree hiện tại.
mkdir ../../nhom-02-before && git archive cfebe73 | tar -x -C ../../nhom-02-before
cp scripts/measure_prompt_context.py ../../nhom-02-before/backend/scripts/
cd ../../nhom-02-before/backend && uv run python scripts/measure_prompt_context.py
```

Máy không tải được bộ mã `o200k_base` của tiktoken (mạng chặn) thì script chỉ in số ký tự; khi đó thêm
`--dump texts.json` để lưu văn bản và đếm ở nơi khác (ví dụ thư viện `gpt-tokenizer` của npm, cùng bộ mã). Số
trong bảng dưới được đếm theo cách này; chạy script trên bản bung từ `cfebe73` cho đúng các số "trước".

### Kết quả

| Lời gọi LLM / workspace | System trước → sau | Schema/tool trước → sau | Tổng trước → sau | Thay đổi |
|---|---|---|---|---|
| `uc01_classify/moc-mien-florist` | 609 → 591 (-3.0%) | 416 → 416 | 1083 → 1065 | **-1.7%** |
| `uc01_classify/iron-viet-fitness` | 614 → 596 (-2.9%) | 416 → 416 | 1088 → 1070 | **-1.7%** |
| `uc02_draft/moc-mien-florist` | 330 → 324 (-1.8%) | 182 → 181 | 742 → 741 | **-0.1%** |
| `uc02_draft/iron-viet-fitness` | 327 → 321 (-1.8%) | 182 → 181 | 739 → 738 | **-0.1%** |
| `uc03_cold_turn/moc-mien-florist` | 765 → 664 (-13.2%) | 3934 → 3763 | 4702 → 4430 | **-5.8%** |
| `uc03_cold_turn/iron-viet-fitness` | 738 → 634 (-14.1%) | 3629 → 3458 | 4370 → 4095 | **-6.3%** |
| `uc03_warm_turn/moc-mien-florist` | 1230 → 985 (-19.9%) | 3934 → 3763 | 5206 → 4790 | **-8.0%** |
| `uc03_warm_turn/iron-viet-fitness` | 1203 → 955 (-20.6%) | 3629 → 3458 | 4874 → 4455 | **-8.6%** |
| `uc06_compaction/moc-mien-florist` | 457 → 402 (-12.0%) | 0 → 0 | 457 → 402 | **-12.0%** |
| `uc06_compaction/iron-viet-fitness` | 457 → 402 (-12.0%) | 0 → 0 | 457 → 402 | **-12.0%** |

Số liệu gốc: `tokens_before.json`, `tokens_after.json` (cùng thư mục).

Đọc kết quả:
- Phần tiết kiệm lớn nhất là **UC-03**, lời gọi tốn nhất và được gửi lại ở mỗi vòng tool call (một lượt có 1 tool
  call = 2 request, nên một lượt khách quay lại tiết kiệm khoảng 800 token). Phần chỉ dẫn (system) giảm 13-21%.
- **UC-01 và UC-02 gần như giữ nguyên tổng token** dù đã thêm ví dụ few-shot, bước suy luận và quy tắc "không biết":
  phần viết gọn bù cho phần thêm vào. Ở hai lời gọi này mục tiêu chính là chỉ dẫn rõ hơn, không phải giảm token.
- Phần lớn context UC-03 (~3.5-3.8 nghìn token) là schema tham số của 11 tool, phần lớn là dữ liệu doanh nghiệp
  (dịch vụ, khu vực, phân loại ticket) nên không bỏ được nếu không đổi thiết kế tool.

## 5. Kiểm thử

Chạy trên Linux, Python 3.12, `uv sync --frozen`, `LOCAL_TRACE_DIR` trỏ ra ngoài repo để test không ghi vào
`traces/`.

| Bộ | Trước khi sửa (`cfebe73`) | Sau khi sửa |
|---|---|---|
| `cd backend && pytest` | 711 passed, 18 failed, 1 skipped | **711 passed, 18 failed, 1 skipped** (cùng đúng 18 test đó) |
| `pytest evals` (từ gốc repo) | 21 passed | **21 passed** |
| `python -m evals.run --check` | PASS | **PASS** |
| `python -m evals.run --all --offline` | 9 đạt, 0 không đạt | **9 đạt, 0 không đạt** (giống hệt; phần cần LLM là N/A) |

18 test fail ở cả hai lần do môi trường máy chạy, không liên quan prompt: không tới được server PII-Tracer
(`test_pii_mask*`, `test_security_hook`, `test_observability_dod`, `test_storage_isolation`), không tải được model
BM25 của fastembed (`test_vector_store`, `test_schema_guards`), `.env` của máy đặt `COMPACTION_TURN_THRESHOLD`
khác mặc định (`test_compaction::...thresholds_configuration`), và `test_client_from_config...` phụ thuộc
`WORKSPACE_API_URLS` trong `.env`. Trên máy có Tailscale và cache model, các test này không bị ảnh hưởng bởi thay
đổi lần này.

Các test bám vào prompt và vẫn pass: `test_build_uc03_system_prompt_dynamic`,
`test_workspace_required_and_prompt_has_no_hardcoded_tenant`, `test_write_tools_explain_the_confirmation_gate`,
`test_descriptions_use_each_business_wording...`, `test_ticket_tool_texts_are_english`,
`test_write_confirmation_interrupt.py`, `test_memory_restart.py`, `test_agent_memory_resume.py`, `evals/memory/*`.

## 6. Giới hạn (HR-01)

- **Chưa chạy eval có LLM.** Các tiêu chí chất lượng (độ đúng intent, F1 thực thể, faithfulness, chọn đúng tool...)
  cần proxy LLM của nhóm. Cần chạy trước khi merge và so với baseline:
  `python -m evals.run --all --tag prompt-v2` rồi so `evals/results/prompt-v2/*/summary.md` với kết quả `baseline`.
  Nếu tiêu chí nào giảm, bảng ở §7 cho biết thay đổi nào cần xem lại.
- **Số token là ước lượng theo `o200k_base`.** Model đang cấu hình (`OPENAI_MODEL` trong `.env`) có thể dùng bộ tách
  token khác; số tuyệt đối sẽ khác nhưng tỷ lệ trước/sau gần như giữ nguyên vì cùng một văn bản.
- **Prefilling thật (đặt sẵn đầu câu trả lời của assistant) không dùng được** với API chat tương thích OpenAI khi
  bật structured output. Thay vào đó: (1) thứ tự trường của schema là thứ tự model sinh ra, nên đặt `rationale`
  (UC-01) và `citations` (UC-02) lên đầu có tác dụng như prefill; (2) prompt nén kết thúc bằng khung đầu ra.
- Ví dụ few-shot làm tăng một ít token cố định; nếu eval cho thấy không cần, có thể bỏ để giảm thêm khoảng 60 token
  (UC-01) và 70 token (UC-02).

## 7. Ghi chép để quy kết regression (de_tai_03 §6.3)

| Thay đổi | Ảnh hưởng tới | Eval / test cần nhìn nếu giảm |
|---|---|---|
| `rationale` lên đầu, 3 ví dụ, quy tắc `confidence < 0.5` | UC-01 | `evals/uc01` (primary_intent, F1 thực thể, injection) |
| `citations` trước `answer`, ví dụ, thẻ XML | UC-02 | `evals/uc02` (trích dẫn hợp lệ, faithfulness, "chưa có thông tin") |
| System prompt UC-03 sắp lại, bỏ phần lặp | UC-03 | `evals/uc03` (chọn tool, hỏi lại SĐT), `evals/uc03/tool_selection.py` |
| GATE_NOTE rút gọn | Bước xác nhận ghi | `test_write_confirmation_interrupt.py`, `evals/multiturn` |
| Mô tả ticket rút gọn | UC-04 | `evals/uc04` (tạo ticket, không hứa hẹn) |
| `build_uc03_context()` | UC-06 nhớ hội thoại / hồ sơ | `evals/memory`, `evals/uc06` |
| Prompt nén mới | UC-06 compaction | `evals/memory/test_ev_memory_01.py`, validator 6 mục |

## 8. Sơ đồ kiến trúc (HR-03)

Không thêm node, tool hay luồng mới. Thay đổi duy nhất về cấu trúc code: việc dựng các khối ngữ cảnh của UC-03
chuyển từ `UC03Agent.run()` sang `build_uc03_context()` trong `agents/uc03_agent/prompt.py`; `agent.py` vẫn quyết
định khối nào có (tra hồ sơ, phát hiện PII, thao tác chờ). Sơ đồ kiến trúc hiện có vẫn khớp code.

## 9. Bổ sung: UC-08 Reviewer Agent

UC-08 vào nhánh này qua lần merge `main` (`87307b4`). Phần này tối ưu 4 lời gọi LLM của Reviewer theo cùng các ràng
buộc; số "trước" đo trên `87307b4`, số "sau" là code hiện tại.

### Thay đổi

| Lời gọi | Thay đổi |
|---|---|
| Trích luật `policy.yaml` (`POLICY_EXTRACTION_SYSTEM_PROMPT`) | Nói rõ lý do (Reviewer dùng các con số này để bác câu trả lời, nên "sai còn tệ hơn null"), định nghĩa từng trường theo đúng cách code tính (tier > 0%, tier 100%), ví dụ viết gọn. Chỉ gửi phần policy: `workspace_meta` mà `load_workspace_policy` gắn thêm không có luật nào để trích nên không gửi nữa. Dữ liệu đặt trong thẻ `<policy_yaml>` |
| Trích luật `brand_voice.md` (`BRAND_VOICE_EXTRACTION_SYSTEM_PROMPT`) | Tương tự: lý do (thêm một từ cấm bịa ra sẽ bác nhầm câu trả lời tốt), ví dụ gọn, dữ liệu trong thẻ `<brand_voice_md>` |
| Review bản nháp (`REVIEWER_SYSTEM_PROMPT`, `build_reviewer_user_prompt`) | Quy trình 4 bước: tách bản nháp thành từng ý → tìm nguồn hoặc luật bị vi phạm → ghi finding với `span` chép nguyên văn → mới chọn verdict. Thang `severity` rõ ràng, 1 ví dụ finding. Chống báo nhầm: chỉ ghi lỗi chỉ ra được, bản nháp lịch sự, có nguồn, không hứa hẹn thì phải `approve`; câu "em chưa có thông tin" kèm đề nghị tạo ticket được coi là đúng. `ReplyReview.findings` chuyển lên **trước** `verdict` (model liệt kê bằng chứng trước rồi mới kết luận). Phần user: dữ liệu trong thẻ XML, JSON không thụt lề, policy gửi dạng YAML, `/meta` chỉ giữ tên, chi nhánh và dịch vụ (kèm phí/ghi chú) thay vì toàn bộ cấu hình tool |
| Viết lại bản nháp (`REVISION_SYSTEM_PROMPT` mới, `build_revision_prompt`) | Luật chuyển vào system prompt (giữ phần đúng, chỉ sửa chỗ có finding; không có nguồn thì nói chưa có thông tin và đề nghị ticket; không hứa tiền). Prompt cũ yêu cầu "chỉ dựa vào nguồn" nhưng **không gửi nguồn** và cứng xưng hô "em / anh/chị"; bản mới gửi kèm `rag_chunks`, `tool_outputs`, tin nhắn khách và luật giọng thương hiệu đã trích của workspace (dạng JSON gọn thay cho cả file `brand_voice.md`) |

Logic kiểm tra tất định (4 nhóm `_check_*`), cache luật theo phiên, cách gộp kết quả LLM với kết quả tất định và
phần sửa tất định khi không có LLM đều **không đổi**.

### Kết quả đo (token, `o200k_base`)

| Lời gọi / workspace | System trước → sau | User trước → sau | Tổng trước → sau | Thay đổi |
|---|---|---|---|---|
| `uc08_extract_policy/moc-mien-florist` | 456 → 387 | 1097 → 388 | 1864 → 1086 | **-41.7%** |
| `uc08_extract_policy/iron-viet-fitness` | 456 → 387 | 766 → 408 | 1533 → 1106 | **-27.9%** |
| `uc08_extract_voice/moc-mien-florist` | 579 → 369 | 326 → 323 | 1191 → 978 | **-17.9%** |
| `uc08_extract_voice/iron-viet-fitness` | 579 → 369 | 308 → 306 | 1173 → 961 | **-18.1%** |
| `uc08_review/moc-mien-florist` | 581 → 479 | 2006 → 1138 | 2976 → 2006 | **-32.6%** |
| `uc08_review/iron-viet-fitness` | 581 → 479 | 1571 → 1102 | 2541 → 1970 | **-22.5%** |
| `uc08_revise/moc-mien-florist` | 36 → 161 | 223 → 392 | 259 → 553 | +113.5% |
| `uc08_revise/iron-viet-fitness` | 36 → 161 | 223 → 396 | 259 → 557 | +115.1% |

Số gốc: `tokens_uc08_before.json`, `tokens_uc08_after.json`. Kịch bản (trong `measure_prompt_context.py`): khách hỏi
tình trạng đơn và bồi thường khi giao trễ; bản nháp vừa sai phí giao vừa hứa hoàn tiền; 1 nguồn KB, 1 kết quả
`get_order`. Schema structured output không đổi kích thước (chỉ đổi thứ tự trường).

Đọc kết quả:
- Lời gọi **review** chạy ở mọi vòng (tối đa 3 lần mỗi tin nhắn khi có 2 vòng sửa): giảm 570-970 token mỗi lần.
- Hai lời gọi **trích luật** chỉ chạy một lần mỗi workspace mỗi phiên (có cache) nên tác động nhỏ hơn.
- Lời gọi **viết lại** tăng có chủ đích: bản cũ thiếu nguồn nên model không thể sửa con số cho đúng. Chỉ chạy khi
  verdict = `revise`. Tính cả một vòng review + sửa (`review` + `revise`): Mộc Miên 3235 → 2559 (-21%), Iron Việt
  2800 → 2527 (-10%).

### Kiểm thử (trước = `87307b4`, sau = code hiện tại; `HF_HUB_OFFLINE=1`)

| Bộ | Trước | Sau |
|---|---|---|
| `backend/tests` (chạy 2 phần) | 966 passed, 27 failed, 2 skipped | **966 passed, 27 failed, 2 skipped** (cùng đúng 27 test) |
| `tests/uc08` + `tests/orchestrator` | pass hết | **36 passed** |
| `pytest evals` | 21 passed | **21 passed** |
| `evals.run --all --offline` | uc08: 5 đạt / 0 không đạt | **uc08: 5 đạt / 0 không đạt**; các suite khác giống hệt |

27 test fail ở cả hai bản do môi trường như §5 (PII-Tracer, model embedding/BM25 không tải được offline, `.env` cục
bộ). `main` thêm dependency `python-multipart` vào `pyproject.toml` nhưng chưa cập nhật `uv.lock`: `uv sync --frozen`
không cài nó và `tests/orchestrator/test_api.py` lỗi lúc import; cần chạy `uv lock` (ngoài phạm vi PR này).

### Giới hạn

- App hiện tạo `ReviewerAgent(workspace_id=...)` **không có LLM** (`orchestrator/graph.py`), nên trong luồng chat chỉ
  chạy phần kiểm tra tất định; 4 prompt trên chỉ chạy khi truyền `llm` (suite `evals/harness/suites/uc08.py` khi
  không `--offline`, hoặc khi nhóm bật LLM cho Reviewer). Cần chạy `python -m evals.run --uc uc08 --tag prompt-v2` có
  LLM để so chất lượng với baseline.
- Như §6: số token theo `o200k_base`, prefill thay bằng thứ tự trường của schema.

### Ghi chép quy kết regression

| Thay đổi | Eval / test cần nhìn nếu giảm |
|---|---|
| `findings` trước `verdict`, quy trình 4 bước, quy tắc chống báo nhầm | `evals/uc08` (tỷ lệ bắt lỗi, báo nhầm, span đúng), `tests/uc08` |
| Policy gửi dạng YAML rút gọn `/meta` | `evals/uc08` nhóm `policy` / `grounded` (địa chỉ chi nhánh, phí dịch vụ) |
| Prompt viết lại có nguồn + luật giọng | `run_review_loop`: số vòng sửa, tỷ lệ phải dùng `SAFE_FALLBACK_REPLY` |
| Prompt trích luật | `tests/uc08` phần `extract_policy_rules` / `extract_brand_voice_rules` |

