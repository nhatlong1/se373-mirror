# Mission: Hiểu kiến trúc agent + harness của BizCare và so sánh với OpenCode

## Why

Tôi đang làm đồ án SE373 "BizCare — Helpdesk Agent" và cần bảo vệ/giải thích được vì sao hệ thống được thiết kế như hiện tại. Đồng thời tôi muốn so sánh nó với một coding agent thật (OpenCode) để biết harness nào đang giải quyết bài toán gì, và học được những quyết định thiết kế nào có thể áp dụng ngược lại cho đồ án.

## Success looks like

- Vẽ lại và giải thích được workflow 7 node của BizCare, chỉ ra node nào là deterministic, node nào do LLM quyết định.
- Kể được 9 lớp harness của BizCare (workflow/checkpoint, tool, skill, RAG, memory, PII, reviewer, observability, test) và mỗi lớp bảo vệ điều gì.
- So sánh được BizCare với OpenCode trên 6 trục: mục tiêu, đơn vị công việc, vòng lặp điều khiển, tri thức, an toàn/phân quyền, mở rộng/observability.
- Trả lời được câu hỏi "vì sao BizCare dùng workflow cố định còn OpenCode dùng agent loop?" bằng ngôn ngữ thiết kế (workflow vs agent, vertical vs horizontal harness).
- Chỉ ra được 2–3 quyết định harness của BizCare đáng giữ khi mở rộng sản phẩm.

## Constraints

- Giải thích bằng tiếng Việt, ưu tiên ví dụ cụ thể trong repo.
- Bài học ngắn, có quiz phản hồi ngay, đọc lại nhanh.
- Không sửa code sản phẩm trong lúc học; mọi thay đổi mã nguồn sẽ được review riêng.
- Người học đã quen với software engineering, Python/FastAPI, và đang dùng OpenCode hằng ngày.

## Out of scope

- Fine-tune model, huấn luyện LLM, hoặc so sánh chất lượng model.
- Đọc toàn bộ source code OpenCode hoặc đóng góp vào OpenCode.
- Triển khai production, scaling hạ tầng, chi phí vận hành.
- Các use case ngoài phạm vi đồ án (UC-05 handoff, UC-07 approvals).