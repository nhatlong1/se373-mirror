# Frontend Folder Structure & Architecture Guide

> **Module**: BizCare Core Web Chat Widget (Task P1-T3)  
> **Repository Scope**: `nhom-02/frontend`  
> **Tech Stack**: Next.js 16+ (App Router), React 19, TypeScript, Tailwind CSS  
> **Target Use**: Embedded via `<iframe>` across multiple tenant websites  

---

## 1. Architectural Overview

The `frontend` directory is strictly dedicated to the **BizCare Web Chat Widget**. It is architected for multi-tenant isolation, contract-first design, and seamless iframe embedding. 

*Note: Mock host storefronts are intentionally decoupled and maintained in a separate repository or demonstration suite.*

```
Tenant Website (Available Host)
    │
    └── <iframe> src="https://widget.bizcare.ai/?workspace_id=ws-123"
            │
            ▼
    [BizCare Frontend (nhom-02/frontend)]
    ├── src/app/ (Next.js 16+ App Router)
    ├── src/components/widget/ (Isolated Widget UI)
    ├── src/hooks/useChat.ts (Session & Message State)
    └── src/services/chatService.ts (Contract-First Networking)
            │
            ├── NEXT_PUBLIC_USE_MOCK=true  ──► mockChatClient (500–1000ms latency)
            └── NEXT_PUBLIC_USE_MOCK=false ──► apiChatClient (POST /api/chat/message)
```

---

## 2. Directory Tree Hierarchy

```text
frontend/
├── .env.example                                  # Environment variables configuration template
├── .gitignore                                    # Git ignore patterns
├── AGENTS.md                                     # Development guidelines for AI coding agents (<100 lines)
├── FOLDER_STRUCTURE.md                           # Directory architectural documentation
├── next.config.mjs                               # Next.js 16+ configuration
├── package.json                                  # Next.js 16+, React 19, Tailwind dependencies
├── postcss.config.mjs                            # PostCSS configuration for Tailwind
├── tailwind.config.ts                            # Tailwind styling configuration
├── tsconfig.json                                 # Path alias (@/*) and TypeScript compiler rules
├── public/
│   └── sounds/                                   # Audio assets (message chime)
└── src/
    ├── app/                                      # Next.js 16+ App Router
    │   ├── api/
    │   │   └── chat/
    │   │       └── message/
    │   │           └── route.ts                  # Backend API stub: POST /api/chat/message
    │   ├── widget/                               # Explicit route: /widget?workspace_id=...
    │   │   ├── layout.tsx                        # Isolated layout for iframe canvas
    │   │   └── page.tsx                          # Standalone iframe widget endpoint
    │   ├── globals.css                           # Tailwind CSS directives & root variables
    │   ├── layout.tsx                            # Root HTML layout with transparent background
    │   ├── not-found.tsx                         # Fallback 404 handler
    │   └── page.tsx                              # Primary widget entry point: /?workspace_id=...
    ├── components/
    │   ├── ui/                                   # Shared atomic UI primitives
    │   │   ├── Avatar.tsx                        # User / Agent avatar
    │   │   ├── Badge.tsx                         # Status badge (online/offline/escalated)
    │   │   ├── Button.tsx                        # Action button
    │   │   └── Spinner.tsx                       # Loading indicator
    │   └── widget/                               # Core Chat Widget components
    │       ├── AiNoticeBanner.tsx                # Mandatory disclosure: "You are chatting with an AI assistant"
    │       ├── ChatInput.tsx                     # Message input field with Enter-to-send shortcut
    │       ├── ChatWidget.tsx                    # Root coordinator & postMessage iframe handler
    │       ├── MessageBubble.tsx                 # Distinguishes user, agent, and system bubbles
    │       ├── MessageList.tsx                   # Scrollable message container with auto-scroll
    │       ├── TypingIndicator.tsx               # Animated streaming / processing state
    │       ├── WidgetHeader.tsx                  # Title, status, minimize, & "Talk to human" button
    │       ├── WidgetLauncher.tsx                # Floating bottom-right circular button
    │       └── WidgetWindow.tsx                  # Floating chat window modal container
    ├── config/
    │   ├── constants.ts                          # Chat copy, latency bounds (500–1000ms), system notices
    │   └── env.ts                                # Validated environment variables (NEXT_PUBLIC_USE_MOCK)
    ├── hooks/
    │   ├── useAutoScroll.ts                      # Scroll-to-bottom utility
    │   └── useChat.ts                            # Core state management hook (session, messages, escalation)
    ├── lib/
    │   └── utils.ts                              # Tailwind classnames merger helper (cn)
    ├── services/                                 # Decoupled service layer
    │   ├── apiChatClient.ts                      # Production client calling POST /api/chat/message
    │   ├── chatService.ts                        # Service interface & factory switching by NEXT_PUBLIC_USE_MOCK
    │   └── mockChatClient.ts                     # Simulated client with 500ms–1000ms latency
    └── types/
        ├── chat.ts                               # Standardized API data contracts & UI models
        └── index.ts                              # Barrel export
```

---

## 3. Detailed Component & Folder Breakdown

### `src/types/chat.ts` (API Data Contract)
Defines the strict contracts between widget and backend:
- **`ChatRequestPayload`**:
  ```ts
  export interface ChatRequestPayload {
    workspace_id: string; // Tenant identification
    session_id: string;   // Multi-turn conversation identifier
    message: string;      // User input text
  }
  ```
- **`ChatResponsePayload`**:
  ```ts
  export interface ChatResponsePayload {
    reply: string;        // Agent response text
    timestamp: string;    // ISO timestamp
    run_id?: string;      // Observability execution trace identifier
  }
  ```
- **`ChatMessage`**: UI representation with `sender: "user" | "agent" | "system"`.

### `src/services/` (Decoupled Service Layer)
Ensures UI components **never** perform direct `fetch` calls:
- `chatService.ts`: Evaluates `ENV.USE_MOCK` (`NEXT_PUBLIC_USE_MOCK`).
- `mockChatClient.ts`: Emulates AI backend behavior with randomized 500ms–1000ms latency *(độ trễ)*.
- `apiChatClient.ts`: Sends payload to real backend endpoint `POST /api/chat/message`.

### `src/hooks/useChat.ts` (State Management)
Encapsulates all client state:
- `workspaceId`: Extracted from query string for multi-tenant isolation.
- `sessionId`: Preserved across turns.
- `messages`: Chronological conversation history.
- `isLoading`: Drives `TypingIndicator.tsx`.
- `isEscalated`: Activated when customer requests *"Talk to human" / "Gặp nhân viên"*.
- `sendMessage()` & `requestHumanEscalation()`.

### `src/components/widget/` (Widget UI Elements)
1. **`WidgetLauncher.tsx`**: Floating bottom-right circular button with smooth transition.
2. **`WidgetHeader.tsx`**: Displays tenant title, pulsing online badge, minimize action, and *"Talk to human"* / *"Gặp nhân viên"* button.
3. **`AiNoticeBanner.tsx`**: Mandatory compliance notice: *"You are chatting with an AI assistant"*.
4. **`MessageList.tsx` & `MessageBubble.tsx`**: Message container with auto-scroll and distinct user vs agent visual styles.
5. **`TypingIndicator.tsx`**: Three-dot pulsing animation shown while waiting for response.
6. **`ChatInput.tsx`**: Input box supporting <kbd>Enter</kbd> submit and disabled state while awaiting responses.

---

## 4. Alignment with Active Project Use Cases

| Use Case | Description | Widget Implementation Role |
|---|---|---|
| **UC-01** | Intent classification & customer entity extraction | Sends raw message payload to backend and receives classified agent guidance |
| **UC-02** | Grounded FAQ & Policy answers with citations | Renders cited response text cleanly inside `MessageBubble` |
| **UC-03** | Order & Booking lookup via tools | Displays lookup prompts & formatted booking/order status responses |
| **UC-04** | Structured Ticket creation & status tracking | Displays ticket confirmations & reference IDs (`TICK-xxxx`) |
| **UC-06** | Multi-turn memory, compaction & PII masking | Maintains `session_id` and renders scrubbed responses |
| **UC-08** | Reviewer agent verification before delivery | Receives verified and approved agent responses |

---

## 5. Tenant Iframe Integration Example

Tenants embed the BizCare chat widget onto any webpage with an `<iframe>` snippet:

```html
<!-- BizCare Web Chat Widget Embed Code -->
<iframe
  src="https://widget.bizcare.ai/?workspace_id=YOUR_WORKSPACE_ID"
  id="bizcare-chat-iframe"
  title="BizCare Support Chat"
  allow="clipboard-write"
  style="
    position: fixed;
    bottom: 16px;
    right: 16px;
    width: 420px;
    height: 620px;
    border: none;
    z-index: 999999;
    background: transparent;
  "
></iframe>
```
