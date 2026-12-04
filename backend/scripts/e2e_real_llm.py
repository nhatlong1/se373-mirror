"""Real-LLM end-to-end smoke for the documented Phase-2 flow.

Runs the real FastAPI app in-process, a real mock business API in a child process, and the
configured OpenAI-compatible model from `.env` (no fake LLM, no fake tools).

Covers:
    UC-01 classification -> UC-03 order lookup -> UC-04 complaint/ticket -> staff review -> widget update
    UC-04 staff inbox -> status transition -> widget notification

Usage (from the repo root):
    backend\\.venv\\Scripts\\python.exe backend\\scripts\\e2e_real_llm.py
"""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx

REPO = Path(__file__).resolve().parents[2]
BACKEND = REPO / "backend"
sys.path.insert(0, str(BACKEND / "src"))
sys.path.insert(0, str(REPO))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

WS = "moc-mien-florist"
PASSED: list[str] = []
FAILED: list[tuple[str, str]] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    if condition:
        PASSED.append(name)
        print(f"PASS  {name}")
    else:
        FAILED.append((name, detail))
        print(f"FAIL  {name}  {detail}")


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("", 0))
        return sock.getsockname()[1]


def start_mock(workspace: str, db: Path) -> tuple[subprocess.Popen, str]:
    port = free_port()
    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "mock_apis",
            workspace,
            "--port",
            str(port),
            "--db",
            str(db),
        ],
        cwd=REPO,
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
    )
    url = f"http://127.0.0.1:{port}"
    deadline = time.time() + 30
    while time.time() < deadline:
        try:
            if httpx.get(f"{url}/meta", timeout=1).status_code == 200:
                return proc, url
        except httpx.HTTPError:
            time.sleep(0.2)
    proc.terminate()
    raise RuntimeError(f"Mock API {workspace} did not start")


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="bizcare_e2e_"))
    proc, api_url = start_mock(WS, tmp / "state.db")
    try:
        os.environ["WORKSPACE_API_URLS"] = f"{WS}={api_url}"
        os.environ["TICKETS_DB_PATH"] = str(tmp / "tickets.db")
        os.environ["CHECKPOINT_DIR"] = str(tmp / "checkpoints")
        os.environ["HUMAN_REVIEW_ENABLED"] = "true"
        os.environ["ENABLE_DEV_AUTH_FIXTURES"] = "true"
        os.environ["UC02_AGENT"] = "agents.uc02_faq.agent:create"

        from fastapi.testclient import TestClient

        from api.v1.endpoints import chat
        from main import app
        from tools.ticket_service import default_ticket_service
        from tools.workspace import load_workspace
        from utils.pii_mask import mask_text

        default_ticket_service.cache_clear()
        chat._orchestrators.clear()
        load_workspace(WS, refresh=True)

        httpx.post(f"{api_url}/_admin/reset").raise_for_status()
        client = TestClient(app)

        # Real PII-Tracer model (not the regex fallback): the placeholder proves the model was called.
        pii_masked = mask_text(
            "Số điện thoại của tôi là 0912345678, email khach@example.com"
        )
        check("PII-Tracer masks phone with [SĐT]", "[SĐT]" in pii_masked, pii_masked)
        check("PII-Tracer masks email with [EMAIL]", "[EMAIL]" in pii_masked, pii_masked)

        login = client.post(
            "/api/v1/auth/login",
            json={"username_or_email": "staff_mocmien", "password": "password123"},
        )
        check("login staff fixture", login.status_code == 200, login.text[:300])
        headers = {
            "Authorization": f"Bearer {login.json()['token']}",
            "X-Workspace-ID": WS,
        }

        def say(session: str, message: str) -> dict:
            started = time.time()
            response = client.post(
                "/api/chat/message",
                json={"workspace_id": WS, "session_id": session, "message": message},
            )
            elapsed = time.time() - started
            check(
                f"chat HTTP {message[:40]!r}",
                response.status_code == 200,
                response.text[:300],
            )
            data = response.json()
            print(
                f"      {elapsed:5.1f}s handler={data.get('handler')} "
                f"intent={(data.get('intent') or {}).get('primary_intent')} "
                f"tools={data.get('tool_calls_count')} review={data.get('review_status')}"
            )
            print(f"      reply: {data.get('reply', '')[:240]}")
            return data

        # 0) UC-02: real RAG over the shared Qdrant/S3/embedding infrastructure.
        faq = say("e2e-faq", "Cửa hàng chính của Mộc Miên ở đâu vậy shop?")
        check("FAQ routed to UC-02", faq.get("handler") == "uc02", str(faq.get("handler")))
        faq_reply = faq.get("reply") or ""
        check("FAQ reply has a citation", "Nguồn:" in faq_reply, faq_reply[:300])
        check(
            "FAQ reply uses the store address from RAG",
            "Trần Văn Hoài" in faq_reply or "86 Trần" in faq_reply,
            faq_reply[:300],
        )

        no_info = say("e2e-noinfo", "Mộc Miên có chi nhánh ở Hà Nội không?")
        check("out-of-KB question routed to UC-02", no_info.get("handler") == "uc02")
        no_info_reply = (no_info.get("reply") or "").lower()
        check(
            "out-of-KB answer does not invent a Hà Nội branch",
            "chưa có" in no_info_reply and "địa chỉ" not in no_info_reply,
            (no_info.get("reply") or "")[:300],
        )

        gold = say("e2e-gold", "Hôm nay giá vàng SJC bao nhiêu vậy bạn?")
        check(
            "irrelevant question handled by a workflow branch",
            gold.get("handler") in ("uc01", "uc02", "uc03"),
            str(gold.get("handler")),
        )
        gold_reply = (gold.get("reply") or "").lower()
        check(
            "irrelevant question declines without inventing an answer",
            "chưa có thông tin" in gold_reply or "ngoài phạm vi" in gold_reply,
            (gold.get("reply") or "")[:300],
        )

        # 1) UC-01 -> UC-03: real order lookup through a real tool.
        order = say("e2e-order", "Đơn MM10131 sđt 0393826437 tới đâu rồi em?")
        check("order routed to UC-03", order.get("handler") == "uc03", str(order.get("handler")))
        check("order called at least one tool", (order.get("tool_calls_count") or 0) >= 1)
        check(
            "order classified as order_status",
            ((order.get("intent") or {}).get("primary_intent") == "order_status"),
            str(order.get("intent")),
        )
        check("order reply is not empty", bool((order.get("reply") or "").strip()))
        order_reply = (order.get("reply") or "").lower()
        check(
            "order reply uses the tool data (status/window)",
            "08:00" in order_reply or "10:00" in order_reply or "đang giao" in order_reply,
            order.get("reply", "")[:300],
        )

        # 2) UC-04: complaint creates a ticket and is held for staff review.
        complaint = say(
            "e2e-complaint",
            "Hoa đơn MM10131 giao tới bị dập hết, mình rất bực, sđt 0393826437",
        )
        check(
            "complaint held for staff review",
            complaint.get("review_status") == "pending",
            str(complaint.get("review_status")),
        )
        review_id = complaint.get("review_id")
        check("complaint has review id", bool(review_id), str(review_id))

        # 3) Staff sees and approves the review; widget receives the approved reply.
        reviews = client.get("/api/v1/staff/reviews", headers=headers)
        check("staff review list HTTP", reviews.status_code == 200, reviews.text[:300])
        ids = [item["review_id"] for item in reviews.json().get("items", [])] if reviews.status_code == 200 else []
        check("review queue contains the new review", review_id in ids, str(ids))

        if review_id:
            decision = client.post(
                f"/api/v1/staff/reviews/{review_id}/decision",
                headers=headers,
                json={"decision": "approve"},
            )
            check("staff approve HTTP", decision.status_code == 200, decision.text[:300])

        updates = client.get(
            "/api/chat/updates",
            params={"workspace_id": WS, "session_id": "e2e-complaint"},
        )
        check("widget update HTTP", updates.status_code == 200, updates.text[:300])
        check(
            "widget received the approved reply",
            bool(updates.json().get("updates")) if updates.status_code == 200 else False,
            updates.text[:300],
        )

        # 4) UC-04 ticket is visible in the staff inbox with a masked phone.
        tickets = client.get("/api/v1/staff/tickets", headers=headers)
        check("staff ticket list HTTP", tickets.status_code == 200, tickets.text[:300])
        ticket_items = tickets.json().get("tickets", []) if tickets.status_code == 200 else []
        ticket = next(
            (
                t
                for t in ticket_items
                if "MM10131" in (t.get("summary") or "")
                or "dập" in (t.get("summary") or "").lower()
            ),
            None,
        )
        if ticket is None:
            ticket = next((t for t in ticket_items if t.get("channel") == "widget"), None)
        check("complaint created a widget ticket", ticket is not None, str(ticket_items[:2]))
        if ticket:
            check("ticket phone is masked", "xxx" in (ticket.get("customer_phone") or ""), str(ticket))
            detail = client.get(f"/api/v1/staff/tickets/{ticket['ticket_id']}", headers=headers)
            check("staff ticket detail HTTP", detail.status_code == 200, detail.text[:300])
            check(
                "ticket detail does not leak the raw phone",
                "0393826437" not in detail.text,
                detail.text[:300],
            )

            # 5) Staff transition -> customer notification.
            transition = client.post(
                f"/api/v1/staff/tickets/{ticket['ticket_id']}/transition",
                headers=headers,
                json={"target_status": "in_progress", "note": "E2E: staff received it"},
            )
            check("ticket transition HTTP", transition.status_code == 200, transition.text[:300])
            notifications = client.get(
                "/api/chat/notifications",
                params={"workspace_id": WS, "session_id": "e2e-complaint"},
            )
            check(
                "widget notification HTTP",
                notifications.status_code == 200,
                notifications.text[:300],
            )
            check(
                "widget received a ticket notification",
                bool(notifications.json()) if notifications.status_code == 200 else False,
                notifications.text[:300],
            )

            # 6) Staff trace endpoint exposes the run for I5.
            traces = client.get("/api/v1/staff/traces", headers=headers)
            check("staff trace list HTTP", traces.status_code == 200, traces.text[:300])
            check(
                "staff trace list has runs",
                bool(traces.json().get("runs")) if traces.status_code == 200 else False,
                traces.text[:300],
            )
    finally:
        proc.terminate()
        proc.wait()

    print()
    print(f"RESULT: {len(PASSED)} passed, {len(FAILED)} failed")
    for name, detail in FAILED:
        print(f"  FAILED: {name} :: {detail[:500]}")
    return 0 if not FAILED else 1


if __name__ == "__main__":
    raise SystemExit(main())
