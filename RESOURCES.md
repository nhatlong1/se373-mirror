# Agent & Harness Resources

Tài nguyên được chọn lọc cho mission: hiểu harness của BizCare và so sánh với OpenCode. Ưu tiên nguồn sơ cấp (tài liệu trong repo, tài liệu chính thức của OpenCode/LangGraph/Anthropic).

## Knowledge

- [Đề bài: _Mô tả sản phẩm BizCare - Helpdesk Agent_](docs/Mô%20tả%20sản%20phẩm%20BizCare%20-%20Helpdesk%20Agent.md)
  Nguồn sự thật của đồ án. Dùng cho: §1.1 (agent = model + harness), §3.3–3.8 (use case), §4.1 (workflow 7 node), §4.2 (9 lớp harness), §4.3 (tool), §6 (an toàn).
- [Repo: `docs/PHASE2.md`](docs/PHASE2.md)
  Mô tả workflow LangGraph thực tế của nhóm: 7 node, hai lớp người duyệt, checkpoint, luật review. Dùng cho: sơ đồ và vai trò từng node.
- [Repo: `backend/GLOSSARY.md`](backend/GLOSSARY.md)
  Từ vựng chuẩn của Knowledge Service: Retrieved Chunk, Citation Verifier, Insufficient Knowledge, Relevance Threshold. Dùng cho: phần RAG.
- [Repo: `backend/docs/observability/tracer.md`](backend/docs/observability/tracer.md)
  Đặc tả lifecycle trace: callback handler, schema JSONL, token/cost, PII masking trước khi ghi. Dùng cho: đọc/giải thích một run.
- [Repo: `backend/src/services/trace_explorer.py`](backend/src/services/trace_explorer.py)
  Cách gom nhiều dòng trace cùng `run_id` (workflow, uc03, review_decision, channel_send) và dựng timeline. Dùng cho: bài đọc trace và dashboard.
- [Repo: `backend/src/agents/orchestrator/graph.py`](backend/src/agents/orchestrator/graph.py)
  `_uc08_review`, `_check_review`, `_open_review`, `_await_review`, `_deliver`: cổng review đa tác tử, cổng fail-closed và holding reply. Dùng cho: giải thích luồng kiểm duyệt và vì sao khách thấy câu chờ duyệt.
- [Repo: `docs/UC08.md`](docs/UC08.md) & [`docs/UC08_OVERHEAD.md`](docs/UC08_OVERHEAD.md)
  Đặc tả kiến trúc Generator–Critic UC-08, 48 ca eval (`evals/uc08/cases.jsonl`), Recall 100% / FPR 0% và đo đạc latency overhead. Dùng cho: thuyết trình UC-08 Reviewer Agent.
- [Repo: `backend/src/agents/uc08_reviewer/`](backend/src/agents/uc08_reviewer/agent.py) & [`schemas/reply_review.py`](backend/src/schemas/reply_review.py)
  `ReviewerPermissionManifest`, `ReplyReview` (evidence-first schema), 4 bộ kiểm tra tất định + LLM, `_snap_span_to_draft()`, và `run_review_loop(max_rounds=2)`. Dùng cho: ghép intent thiết kế với code thật.
- [Repo: `backend/docs/adr/0007-per-workspace-physical-storage-isolation.md`](backend/docs/adr/0007-per-workspace-physical-storage-isolation.md)
  Quyết định cách ly vật lý theo workspace. Dùng cho: multi-tenant isolation.
- [Anthropic — _Building effective agents_](https://www.anthropic.com/research/building-effective-agents)
  Phân biệt workflow vs agent, các pattern orchestration, và vai trò của tool/retrieval/memory. Dùng cho: khung lý thuyết để so sánh BizCare với OpenCode.
- [LangGraph — Overview](https://docs.langchain.com/oss/python/langgraph/overview)
  Runtime cho stateful agent: graph, persistence, human-in-the-loop, memory. Dùng cho: giải thích checkpoint/interrupt của BizCare.
- [OpenCode — Agents](https://opencode.ai/docs/agents)
  Primary agent, subagent, mode, model, permission, steps. Dùng cho: so sánh cấu trúc agent.
- [OpenCode — Tools](https://opencode.ai/docs/tools)
  Catalog tool (read/glob/grep/edit/write/patch/shell/webfetch/skill/subagent/execute...). Dùng cho: so sánh tool harness.
- [OpenCode — Permissions](https://opencode.ai/docs/permissions)
  Rule `action/resource/effect`, thứ tự match, shell scanner, default policy. Dùng cho: so sánh lớp an toàn.
- [OpenCode — Skills](https://opencode.ai/docs/skills)
  `SKILL.md`, progressive disclosure, permission theo skill ID. Dùng cho: so sánh skill harness.
- [OpenCode — MCP servers](https://opencode.ai/docs/mcp-servers)
  Tool/resource/prompt từ MCP, OAuth, Code Mode. Dùng cho: so sánh khả năng mở rộng.
- [OpenCode — Troubleshooting](https://opencode.ai/docs/troubleshooting)
  Client-server, background service, log, heap dump. Dùng cho: đo/giải thích bộ nhớ ứng dụng khi có nhiều session/subagent.
- [Hugging Face — KV cache](https://huggingface.co/docs/transformers/en/kv_cache)
  KV cache lưu key/value, tăng theo token, các chiến lược cache/offload. Dùng cho: ước lượng RAM/VRAM của subagent.
- [vLLM — PagedAttention](https://docs.vllm.ai/en/latest/design/paged_attention.html)
  Sequence, block, KV cache trong serving. Dùng cho: hiểu vì sao mỗi sequence đang chạy tốn thêm bộ nhớ.

## Wisdom (Communities)

- [OpenCode GitHub Discussions](https://github.com/anomalyco/opencode/discussions)
  Nơi thảo luận thiết kế harness, permission, agent workflow. Dùng cho: hỏi những câu "vì sao thiết kế như vậy".
- [LangChain Forum](https://forum.langchain.com/)
  Cộng đồng về LangGraph, checkpoint, human-in-the-loop. Dùng cho: các vấn đề state/interrupt khi mở rộng BizCare.

## Gaps

- Chưa có bài viết chính thức nào so sánh trực tiếp "vertical customer-support harness" với "coding-agent harness"; phần so sánh trong lesson là tổng hợp từ hai bộ tài liệu sơ cấp ở trên, không phải nguồn thứ ba.
- Chưa có tài liệu nội bộ nào mô tả chi phí/latency của từng lớp harness BizCare; nếu cần, phải đo từ trace thật.