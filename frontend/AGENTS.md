# AGENTS.md — BizCare Web Chat Widget Frontend

## 1. Project Context & Scope
- **Project**: BizCare — Multi-Tenant AI Helpdesk Platform (SE373 Course - Team 2).
- **Role of `frontend/`**: Dedicated **EXCLUSIVELY** to the Core Web Chat Widget for tenant websites to integrate via `<iframe>`.
- **Note**: Do NOT mock the host website in this repository (mock host is handled in a separate demo).
- **Active System Use Cases**:
  - `UC-01`: Intent classification & customer entity extraction
  - `UC-02`: Grounded FAQ & Policy answers with citations
  - `UC-03`: Order & Booking lookup via tools with identity verification (phone + code)
  - `UC-04`: Structured Ticket creation & lifecycle tracking
  - `UC-06`: Multi-turn memory, compaction & PII masking
  - `UC-08`: Reviewer agent checking replies before sending

## 2. Technical Stack
- **Framework**: Next.js 16+ (App Router), React 19, TypeScript (strict mode).
- **Styling**: Tailwind CSS, responsive, transparent canvas for iframe embedding.
- **Package Manager**: pnpm.

## 3. Core Architectural Rules
1. **Decoupled Service Layer**: UI components must **NEVER** call `fetch` or `axios` directly.
   - All network calls must pass through `src/services/chatService.ts`.
   - `NEXT_PUBLIC_USE_MOCK=true` triggers `mockChatClient.ts` with 500ms–1000ms simulated latency *(độ trễ)*.
   - `NEXT_PUBLIC_USE_MOCK=false` calls real backend API `POST /api/chat/message`.
2. **Standardized API Contracts** (`src/types/chat.ts`):
   - Request: `{ workspace_id: string; session_id: string; message: string }`
   - Response: `{ reply: string; timestamp: string; run_id?: string }`
3. **Iframe-First Isolation**:
   - Routes `/` and `/widget` render the standalone widget inside an isolated container (`bg-transparent`, `overflow-hidden`).
   - Query params: `workspace_id` (mandatory for tenant isolation) and `session_id`.
4. **Mandatory UI Requirements**:
   - AI Notice Banner: *"You are chatting with an AI assistant"*.
   - Widget Header: Title, online status, minimize button, and *"Talk to human"* / *"Gặp nhân viên"* action.
   - Typing indicator reflecting streaming/latency state.
5. **State Management**:
   - Encapsulated inside `src/hooks/useChat.ts` (session, messages, loading, human escalation).

## 4. Coding Conventions
- Use `@/*` import alias mapped to `./src/*`.
- Component naming: PascalCase (`WidgetHeader.tsx`).
- Service / Hook naming: camelCase (`useChat.ts`, `chatService.ts`).
- Clean separation: keep business logic in services and hooks, UI purely in components.
