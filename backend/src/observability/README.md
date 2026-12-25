# Observability & Tracing Harness (Module Quan sát K8)

Module hạ tầng quan sát chuẩn hóa cho toàn dự án **Helpdesk Agent Multi-tenant (SE373)**. Được thiết kế theo mô hình **Plug-and-Play**, giúp các thành viên tích hợp theo dõi chu trình LangGraph, gọi 7 tools, RAG citations, và phối hợp Multi-Agent mà không cần can thiệp logic lõi của các node.

---

## 1. Tính năng cốt lõi (Core Features)

1. **Dual-Tracing (Ghi kép):**
   - **Offline JSONL Tracing:** Tự động ghi nhận chi tiết chu trình vào `traces/{workspace_id}/trace.jsonl`.
   - **Langfuse SDK v3 Tracing:** Tự động kết nối và xuất trace với `mask=make_external_trace_masker()` (đi qua `security.hook.mask_for_trace`) khi cấu hình các biến môi trường `LANGFUSE_ENABLED=true`, `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, và `LANGFUSE_HOST` (mặc định `https://cloud.langfuse.com`).
2. **An toàn thông tin (100% PII & Secret Masking):**
   - Tự động nhận diện và che giấu thông tin nhạy cảm ở cả local và trước khi đẩy lên cloud: CCCD (`[REDACTED_CCCD]`), thẻ ngân hàng (`[REDACTED_CARD]`), OTP (`[REDACTED_OTP]`), Mật khẩu (`[REDACTED_PASSWORD]`), API key / Tokens (`[REDACTED_SECRET]`).
3. **Cô lập dữ liệu đa doanh nghiệp (Tenant Isolation):**
   - Phân vùng độc lập giữa các workspace (ví dụ: `moc-mien-florist` và `iron-viet-fitness`).
   - Chặn đứng hành vi truy cập chéo giữa các workspace (`PermissionError`).
4. **Bao phủ 7 Tools & Đo lường tài nguyên:**
   - Đo độ trễ từng bước (`latency_ms`), thống kê số lượng token tiêu thụ và ước tính chi phí thực tế (USD).
5. **Hỗ trợ RAG (UC-02) & Multi-Agent Coordination (UC-08):**
   - Bắt metadata tài liệu trích dẫn (`doc_id`, `source_url`, `chunk_text`, `score`).
   - Ghi nhận đầy đủ các vòng trao đổi giữa Primary Agent và Reviewer Agent (`draft`, `findings`, `verdict`, `reviewer_overhead_ms`).

---

## 2. Hướng dẫn tích hợp cho đồng đội (Quickstart)

### A. Gắn vào LangGraph Workflow chung (Dành cho Dev 1 - UC-01)
Chỉ cần truyền `RunnableConfig` được sinh từ `create_traced_config`:

```python
from src.observability import create_traced_config

# Khởi tạo config chứa callback tự động cho cuộc hội thoại
config = create_traced_config(workspace_id="moc-mien-florist", conversation_id="conv-khach-hang-001")

# Chạy đồ thị LangGraph
response = app.invoke({"message": "Kiểm tra đơn hoa MM-8921"}, config=config)
```

---

### B. Ghi nhận tài liệu trích dẫn RAG (Dành cho Dev 2 - UC-02)
Khi thực hiện truy xuất tài liệu từ Vector DB:

```python
from langchain_core.documents import Document

tracer = config["callbacks"][0]

# Ghi nhận kết quả truy xuất (hỗ trợ cả List[Document] hoặc List[dict])
tracer.record_retrieval(
    query="Chính sách đổi trả hoa tươi trong bao lâu?",
    documents=[
        Document(
            page_content="Mộc Miên Florist hỗ trợ đổi mới 1-1 trong vòng 24 giờ...",
            metadata={
                "doc_id": "DOC-MM-POLICY-01",
                "title": "Chính sách đổi trả",
                "source_url": "https://mocmienflorist.vn/chinh-sach-doi-tra",
                "score": 0.94,
            },
        )
    ],
    latency_ms=120.5,
)
```

---

### C. Ghi nhận phối hợp 2 Agent (Dành cho Dev 5 - UC-08 Reviewer Loop)
Trong vòng lặp giữa Primary Agent và Reviewer Agent:

```python
tracer = config["callbacks"][0]

# 1. Primary Agent gửi bản nháp
tracer.record_agent_coordination(
    round_num=1,
    sender="PrimaryAgent",
    receiver="ReviewerAgent",
    action="submit_draft",
    draft_message="Gói tập gym PT bên mình là 4.500.000đ/tháng.",
)

# 2. Reviewer Agent phản hồi kết quả duyệt
tracer.record_agent_coordination(
    round_num=1,
    sender="ReviewerAgent",
    receiver="PrimaryAgent",
    action="review_result",
    verdict="revise",
    findings=[
        {
            "rule": "brand_voice",
            "severity": "medium",
            "message": "Cần thêm lời chào dạ/thưa",
        }
    ],
    latency_ms=130.5,
)
```

---

## 3. Cấu trúc bản ghi Trace JSONL chuẩn

Mỗi bản ghi trong `traces/{workspace_id}/trace.jsonl` có cấu trúc chuẩn như sau:

```json
{
  "run_id": "d1e2f3a4-b5c6-7890-1234-567890abcdef",
  "workspace_id": "moc-mien-florist",
  "conversation_id": "conv-florist-003",
  "timestamp": "2026-10-24T14:40:00.000000+00:00",
  "status": "success",
  "total_latency_ms": 540.5,
  "input_message": "Chính sách đổi trả hoa tươi của tiệm quy định trong bao lâu?",
  "intent_classification": {
    "primary_intent": "policy_inquiry",
    "confidence": 0.97,
    "route": "answer"
  },
  "nodes_executed": [
    {"node": "classify_node", "latency_ms": 185.3, "status": "success"},
    {"node": "retrieve_knowledge", "latency_ms": 130.2, "status": "success"}
  ],
  "tool_calls": [],
  "retrieval": {
    "query": "Chính sách đổi trả hoa tươi trong bao lâu?",
    "documents_count": 1,
    "latency_ms": 130.2,
    "documents": [
      {
        "doc_id": "DOC-MM-POLICY-01",
        "title": "Chính sách đổi trả hoa tươi Mộc Miên",
        "source_url": "https://mocmienflorist.vn/chinh-sach-doi-tra",
        "chunk_text": "Mộc Miên Florist hỗ trợ đổi mới 1-1 trong 24 giờ...",
        "score": 0.93
      }
    ]
  },
  "multi_agent_coordination": {
    "rounds_count": 2,
    "reviewer_overhead_ms": 225.5,
    "events": [...]
  },
  "token_usage": {
    "prompt_tokens": 360,
    "completion_tokens": 95,
    "total_tokens": 455,
    "estimated_cost_usd": 0.000111
  }
}
```

---

## 4. Chạy kiểm thử tự động (Testing)

```bash
# Chạy toàn bộ 20 tests nghiệm thu DoD của module Observability
pytest tests/ -v
```
