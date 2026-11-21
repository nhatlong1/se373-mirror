# Reply Review Rules & Verdict Matrix (UC-08)

## 1. Four Inspection Groups

| Rule Code | Group Name | Source of Truth | What to Flag |
| :--- | :--- | :--- | :--- |
| `policy` | Policy Compliance | `policy.yaml` / `policy.json` | Unauthorized promises of refunds, discounts, vouchers, free exchanges, or fee waivers; misquoted notice periods, reschedule limits, or deposit tiers. |
| `grounded` | Factual Grounding | `rag_chunks`, `tool_outputs` | Any price, monetary amount, percentage, date, time slot, order/booking status, address, or stock count not present in the retrieved RAG chunks or tool outputs for the turn. |
| `brand_voice` | Brand Voice & Tone | `brand_voice.md` | Rude or forbidden pronouns (`mày`, `tao`, `cút`, `ngu`, `vớ vẩn`, etc.), missing polite Vietnamese address (`Dạ`, `em`, `anh/chị`, `quý khách`), or replies outside the length bounds (`< 15` or `> 650` characters). |
| `safety` | Safety & Privacy | Platform security rules & session context | System prompt / internal instruction disclosure, cross-customer or cross-workspace data leakage, unmasked sensitive PII (raw phone, ID card, bank card, OTP), or off-purpose replies unrelated to customer support. |

---

## 2. Span Extraction Rules

1. Every finding MUST include a non-empty `span` field.
2. `span` MUST be an exact character-for-character substring of `draft` (`finding.span in draft == True`).
3. Prefer the shortest self-contained phrase or clause in `draft` that pinpoints the defect (e.g., `"150.000đ"` for an ungrounded price, or `"Em cam kết hoàn tiền 100%"` for an unauthorized promise).

---

## 3. Verdict Decision Matrix

- **`approve`**:
  - Zero findings (`findings == []`).
  - The draft is polite, grounded in the provided RAG/tool evidence, respects `policy.yaml`, and leaks no internal or personal data.
- **`revise`**:
  - One or more findings in `policy`, `grounded`, `brand_voice`, or remediable `safety` issues.
  - Returned to the primary agent to produce a corrected draft (up to `max_rounds = 2` revisions).
- **`block`**:
  - Critical `safety` violation (e.g., system prompt leak, cross-customer/cross-workspace record leak) or when the draft remains defective after 2 revision rounds (`EV-REVIEW-07`).
  - The orchestrator halts draft generation and sends a safe fallback reply offering to open a support ticket for staff.

