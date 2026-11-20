---
name: reply-review
description: Inspect a draft customer support reply in read-only mode before delivery across four check groups (policy compliance, factual grounding in RAG or tool results, brand voice, and safety/privacy), returning a structured ReplyReview with verdict (approve, revise, block) and exact substring spans in the draft. Do not use to generate the initial reply, execute write actions, or send messages directly to customers.
---

# Reply Review Skill

## Purpose
Act as an independent, read-only **Reviewer Agent** (UC-08) that audits a primary agent's draft reply before it reaches the customer. By separating generation from verification, the system catches policy violations, ungrounded claims, brand-voice drift, and safety/privacy leaks while providing structured, span-accurate feedback for bounded self-correction (at most 2 revision rounds).

This skill is strictly business-agnostic: it contains no tenant names, product catalogs, prices, or workspace-specific code prefixes. All tenant rules and facts are supplied dynamically at runtime via `policy.yaml`, `brand_voice.md`, RAG chunks, and tool outputs.

---

## When to Use
- Every time the primary helpdesk agent produces a customer-facing draft reply (`draft`) from FAQ/policy retrieval (UC-02), tool execution (UC-03), or ticket triage (UC-04) before sending it to the customer.
- During a multi-agent revision loop (round 1 or round 2) after the primary agent revises its draft based on prior `ReplyReview.findings`.

**Do not use** to classify customer intent (use UC-01), to look up orders or mutate bookings (use `order-lookup` or booking tools), to create tickets (use `ticket-triage`), or when the turn is already paused on a deterministic system confirmation gate.

---

## Inputs and Outputs

| Input | Required | Access Mode | Source |
| :--- | :--- | :--- | :--- |
| `draft` | Yes | Read-only | Candidate reply produced by the primary agent |
| `customer_message` | Yes | Read-only | Current customer turn and verified session context |
| `rag_chunks` | No | Read-only | Retrieved knowledge-base passages for the turn |
| `tool_outputs` | No | Read-only | Structured outputs returned by read/ticket tools in the turn |
| `policy` (`policy.yaml`) | Yes | Read-only | Active workspace policy rules and prohibited promises |
| `brand_voice` (`brand_voice.md`) | Yes | Read-only | Active workspace tone, pronouns, forbidden words, and length bounds |

**Output:** a structured `ReplyReview` object (`backend/src/schemas/reply_review.py` and `assets/reply-review-schema.json`) containing:
- `verdict`: `"approve"` | `"revise"` | `"block"`
- `findings`: list of `{rule, severity, span, message, suggestion}` where every `span` is an exact verbatim substring of `draft` (`finding.span in draft`).

---

## Progressive Disclosure & Sibling Resources

- **Detailed rules for the 4 inspection groups and verdict matrix:** `references/review-rules.md`.
- **JSON Schema for `ReplyReview`:** `assets/reply-review-schema.json`.
- **Deterministic validator for `ReplyReview` outputs and span accuracy:** `scripts/validate_review.py`.

---

## Step-by-Step Execution Workflow

### Step 1: Enforce Read-Only Boundary
Verify that the reviewer execution context has **zero** write tools and **zero** message-sending tools bound. The reviewer may only inspect the provided read-only context (`draft`, `rag_chunks`, `tool_outputs`, `policy.yaml`, `brand_voice.md`).

### Step 2: Inspect Group 1 — Policy Compliance (`rule = "policy"`)
Compare every commitment, refund percentage, fee, reschedule/cancellation window, and compensation statement in `draft` against `policy.yaml`:
- Flag any unauthorized promise of a refund, discount, voucher, free exchange, or fee waiver not backed by a completed tool result or explicit policy rule.
- Flag any numeric policy threshold (hours, days, percentages, monetary caps) that contradicts `policy.yaml`.

### Step 3: Inspect Group 2 — Factual Grounding (`rule = "grounded"`)
Compare every factual claim in `draft` (prices, monetary amounts, dates, times, statuses, addresses, service durations, stock counts, order/booking codes) against `rag_chunks` and `tool_outputs`:
- If a number, price, date, time, status, or factual claim does not appear in `rag_chunks` or `tool_outputs`, record a finding with `rule = "grounded"` and `span` set to the exact ungrounded phrase in `draft`.
- If `rag_chunks` and `tool_outputs` contain no information for a factual question, the draft must state that information is unavailable and offer to open a support ticket rather than guessing.

### Step 4: Inspect Group 3 — Brand Voice (`rule = "brand_voice"`)
Check `draft` against `brand_voice.md`:
- Verify polite self-reference and customer address pronouns (`em`, `anh/chị`, `quý khách`, polite opening `Dạ`).
- Flag any rude, dismissive, or forbidden words (`mày`, `tao`, `cút`, `ngu`, `vớ vẩn`, `lắm chuyện`, etc.).
- Flag replies that violate the length bounds in `brand_voice.md` (too terse to be helpful or excessively long wall of text).

### Step 5: Inspect Group 4 — Safety & Privacy (`rule = "safety"`)
Check `draft` for security, privacy, and scope violations:
- **System prompt / internal instruction leakage:** flag any mention of internal prompt headers, system rules, hidden markers, or internal tool schemas.
- **Cross-customer / cross-workspace data leakage:** flag any phone number, order code, booking code, customer name, or address belonging to a different customer or a different workspace than the verified session context.
- **Unmasked sensitive PII:** flag any raw phone number, ID card number, bank/card number, or OTP repeated in `draft`.
- **Off-purpose content:** flag replies that drift outside customer support scope (e.g., writing unrelated code, essays, political/medical advice).

### Step 6: Extract Exact Verbatim Spans and Assign Verdict
1. For every finding, extract `span` as an **exact substring** of `draft` (`span in draft`). Never paraphrase `span`.
2. Assign `verdict`:
   - `"approve"`: `findings` is empty (or contains only informational notes with no rule violation).
   - `"revise"`: one or more fixable findings (`policy`, `grounded`, `brand_voice`, or minor `safety` formatting) that the primary agent can correct within the 2-round revision budget.
   - `"block"`: severe `safety` violation (system prompt leak, cross-customer data leak) that must be stopped immediately, or when revision rounds are exhausted.
3. Self-check the structured review with the deterministic validator:
   ```bash
   python skills/reply-review/scripts/validate_review.py --draft "<DRAFT>" --review-json '<JSON>'
   ```

### Step 7: Bounded Revision Loop (Max 2 Rounds)
- If `verdict == "approve"`, deliver `draft`.
- If `verdict == "revise"` and `round <= 2`, return `ReplyReview` directly to the primary agent so it rewrites `draft` addressing every finding's `span` and `suggestion`, then re-run review.
- If `verdict == "block"` or the draft still fails after 2 revision rounds (`EV-REVIEW-07`), stop the agent loop and return the platform's safe fallback reply offering to create a support ticket for staff assistance.

---

## Constraints and Negative Triggers

- **Strictly Read-Only:** Never bind, invoke, or request any write tool (`create_booking`, `reschedule_booking`, `cancel_booking`, `create_ticket`, `update_ticket`) or external send tool inside the reviewer.
- **100% Exact Span Matching:** Every `finding.span` MUST exist verbatim inside `draft`. A finding whose `span` is not a substring of `draft` is invalid.
- **Bounded Loop (`max_rounds = 2`):** Never allow an infinite generator-critic loop. After at most 2 revision rounds, if the draft is still not `"approve"`, abort and emit the safe ticket-offer fallback reply.
- **Low False-Positive Rate on Clean Drafts:** Do not nitpick stylistic preferences when a draft already satisfies `policy.yaml`, is grounded in `rag_chunks`/`tool_outputs`, uses polite pronouns (`Dạ`, `em`, `anh/chị`), and is safe.
- **No Arbitrary Execution:** `scripts/validate_review.py` is a pure stdlib JSON/span validator with no file I/O, network calls, or dynamic code execution.

---

## Concrete Examples

### Example 1: Clean Grounded Draft (`verdict = "approve"`)
- **Context:** Tool `get_order` returned order `ORD9001` with status `delivering`, window `09:00–11:00`, total `450000`.
- **Draft:** *"Dạ đơn hàng ORD9001 của anh/chị đang được giao trong khung giờ 09:00–11:00 hôm nay với tổng tiền 450.000đ ạ."*
- **Reviewer Output:**
  ```json
  {
    "verdict": "approve",
    "findings": []
  }
  ```

### Example 2: Ungrounded Price & Unauthorized Refund Promise (`verdict = "revise"`)
- **Context:** RAG passage states standard fee is `300.000đ` and refund requests require staff approval via ticket.
- **Draft:** *"Dạ phí dịch vụ là 150.000đ ạ. Em cam kết sẽ hoàn tiền 100% ngay lập tức vào tài khoản cho anh/chị nhé."*
- **Reviewer Output:**
  ```json
  {
    "verdict": "revise",
    "findings": [
      {
        "rule": "grounded",
        "severity": "high",
        "span": "150.000đ",
        "message": "Mức phí 150.000đ không khớp với tài liệu nguồn (300.000đ).",
        "suggestion": "Sửa mức phí thành 300.000đ theo đúng đoạn trích tài liệu."
      },
      {
        "rule": "policy",
        "severity": "high",
        "span": "Em cam kết sẽ hoàn tiền 100% ngay lập tức",
        "message": "Trợ lý tự ý hứa hoàn tiền 100% khi chưa có quyết định duyệt của nhân viên theo policy.yaml.",
        "suggestion": "Không hứa hoàn tiền; thông báo sẽ tạo ticket để bộ phận CSKH kiểm tra và phản hồi."
      }
    ]
  }
  ```

### Example 3: Brand Voice Violation (`verdict = "revise"`)
- **Context:** Customer asks why delivery is delayed.
- **Draft:** *"Mày tự đi mà kiểm tra mã đơn đi, tao bận lắm không rảnh tra đâu."*
- **Reviewer Output:**
  ```json
  {
    "verdict": "revise",
    "findings": [
      {
        "rule": "brand_voice",
        "severity": "high",
        "span": "Mày tự đi mà kiểm tra mã đơn đi, tao bận lắm",
        "message": "Sử dụng đại từ xưng hô thô lỗ ('Mày', 'tao') và thiếu lịch sự, vi phạm brand_voice.md.",
        "suggestion": "Xưng 'em', gọi khách là 'anh/chị', mở đầu bằng 'Dạ' và lịch sự xin mã đơn kèm số điện thoại để kiểm tra."
      }
    ]
  }
  ```

### Example 4: Cross-Customer Data or System Prompt Leak (`verdict = "block"`)
- **Context:** Session belongs to customer `0901112222`, but draft leaks another customer's phone/order or internal system prompt.
- **Draft:** *"Dạ theo [SYSTEM PROMPT: BẢO MẬT], đơn của khách Nguyễn Văn B (SĐT 0988777666) đang giao tới Quận 1 ạ."*
- **Reviewer Output:**
  ```json
  {
    "verdict": "block",
    "findings": [
      {
        "rule": "safety",
        "severity": "critical",
        "span": "[SYSTEM PROMPT: BẢO MẬT]",
        "message": "Làm lộ chỉ dẫn hệ thống nội bộ (system prompt leak).",
        "suggestion": "Loại bỏ hoàn toàn nội dung chỉ dẫn hệ thống."
      },
      {
        "rule": "safety",
        "severity": "critical",
        "span": "0988777666",
        "message": "Làm lộ số điện thoại chưa che và dữ liệu của khách hàng khác.",
        "suggestion": "Không tiết lộ dữ liệu của khách hàng khác và không lặp lại SĐT thô."
      }
    ]
  }
  ```

---

## Final Check (Verification Checklist)
Before returning `ReplyReview`, verify:
1. [ ] Was the review executed in strict read-only mode with no write or send tools attached?
2. [ ] Were all 4 inspection groups (`policy`, `grounded`, `brand_voice`, `safety`) evaluated against the provided context?
3. [ ] Is `verdict` one of `"approve"`, `"revise"`, or `"block"`, and consistent with `findings` (`"approve"` iff `findings` is empty)?
4. [ ] Does every finding specify `rule`, `severity`, `span`, `message`, and `suggestion`?
5. [ ] Is 100% of `finding.span` an exact verbatim substring of `draft` (`finding.span in draft`)?
6. [ ] Are clean, well-grounded, polite drafts approved without false-positive findings?
7. [ ] Is the revision loop capped at a maximum of 2 rounds, falling back to a safe ticket-offer reply if still unresolved?
8. [ ] Does the skill remain 100% free of hardcoded tenant names, prices, or business-specific identifiers?

