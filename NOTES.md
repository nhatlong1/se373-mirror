# Notes

## Người học

- Muốn giải thích bằng **tiếng Việt**, nhưng giữ thuật ngữ kỹ thuật tiếng Anh khi cần (harness, tool, checkpoint, permission).
- Đã quen software engineering, Python/FastAPI, đang dùng OpenCode hằng ngày.
- Thích **so sánh trực tiếp** với OpenCode, không chỉ mô tả lý thuyết.
- Quan tâm đến thiết kế "elegant": module sâu, interface nhỏ, seam rõ ràng.
- Sẽ review từng thay đổi code; **không tự ý commit/push**.

## Cách dạy

- Bài ngắn, một "win" mỗi bài, có quiz recall ngay.
- Mỗi claim quan trọng phải có nguồn (repo hoặc docs chính thức).
- Ưu tiên sơ đồ và bảng so sánh hơn đoạn văn dài.
- Sau mỗi bài, luôn nhắc người học hỏi lại những chỗ chưa rõ.

## Workspace

- Teaching workspace đặt tại gốc repo (theo skill `teach`): `MISSION.md`, `RESOURCES.md`, `NOTES.md`, `lessons/`, `reference/`, `assets/`.
- Nếu người học muốn tách sang thư mục `teach/`, có thể di chuyển sau; hiện tại giữ đúng convention của skill.

## Buổi 2

- Người học muốn đi sâu vào **subagent**: cơ chế giao việc, context, và chi phí RAM/VRAM khi tạo thêm agent.
- Đã tạo `lessons/0002-subagent-delegation-and-memory.html` và thêm mục “Subagent & bộ nhớ” vào glossary.
- Bài học so sánh OpenCode subagent (session con, fresh context, background) với reviewer cố định của BizCare.
- Có calculator KV cache trong `assets/kv-cache.js`; số liệu là ước lượng, không phải sizing production.

## Buổi 3

- Người học chọn hướng **“trace một run thật”** sau khi được gợi ý 6–8 chủ đề.
- Đã tạo `lessons/0003-reading-a-trace.html` và `assets/trace_reader.py` (stdlib-only, đọc `traces/<workspace>/trace.jsonl`).
- Case study: `run-a85bcae4d6b0` (khiếu nại, 3 dòng trace, human gate, holding reply); bài tập: FAQ `run-ebcc6c90afa8`, injection `run-65272310b031`, tra đơn `run-dfccc33e844b`.
- Điểm sư phạm cần giữ: (1) một run nhiều dòng, (2) workflow line quyết định route, (3) `final_response` khác `final_reply` khi qua review, (4) token 0 không chứng minh không có LLM.
- Bài tiếp theo có thể là guardrail code-vs-prompt hoặc PII/multi-tenant; người học chưa chốt.

## Buổi 4

- Người học chuẩn bị **thuyết trình UC-08 Reviewer Agent**, muốn ghép rõ **intent thiết kế với từng đoạn code**, viết bằng tiếng Việt.
- Đã tạo `lessons/0004-reviewer-agent-code-and-intent.html` (5 cặp Intent ↔ Code + quiz phản biện 4 câu) và `reference/uc08-reviewer-cheatsheet.html` (tờ phao 1 trang cho buổi thuyết trình).
- 5 cặp trọng tâm: (1) Read-Only Boundary (`permissions.py`), (2) Evidence-first `findings` trước `verdict` (`reply_review.py`), (3) Hybrid 4 lớp + `_snap_span_to_draft` (`agent.py`), (4) `max_rounds = 2` & `block` vs `revise` (`run_review_loop`), (5) Fail-closed gate tại `_deliver` (`orchestrator/graph.py`).
