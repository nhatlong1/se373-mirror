#!/usr/bin/env python3
"""Live end-to-end smoke test for the running BizCare stack.

Unlike ``backend/scripts/e2e_real_llm.py`` (which boots its own app and mock API),
this script talks to the services that are already running:

    T1 mock florist :8010   T2 mock gym :8001   T3 backend :8000
    T4 frontend :3000       T5 demo site :5500

Usage (from the repo root):

    backend\\.venv\\Scripts\\python.exe tools\\e2e_live.py --quick
        Fast pre-demo gate: services, auth, mock data, knowledge-base deps. No LLM.

    backend\\.venv\\Scripts\\python.exe tools\\e2e_live.py
        Full E2E: quick checks + order lookup + FAQ + complaint/review approval.
        This calls the real LLM and can take several minutes per turn.

    backend\\.venv\\Scripts\\python.exe tools\\e2e_live.py --no-write
        Same as full, but skips the complaint/review scenario (no ticket is created).

    backend\\.venv\\Scripts\\python.exe tools\\e2e_live.py --full --timeout 600
        Raise the per-chat timeout when the LLM provider is slow.

Exit code 0 = no failures (skips are allowed), 1 = at least one failure.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]

PASSED: list[str] = []
FAILED: list[tuple[str, str]] = []
SKIPPED: list[tuple[str, str]] = []


@dataclass
class Result:
    status: int | None
    body: bytes
    elapsed: float
    error: str = ""

    @property
    def text(self) -> str:
        return self.body.decode("utf-8", errors="replace")

    def json(self) -> Any:
        try:
            return json.loads(self.body)
        except (json.JSONDecodeError, UnicodeDecodeError):
            return None


def request(
    method: str,
    url: str,
    *,
    body: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 30.0,
) -> Result:
    data = None
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Accept", "application/json")
    if data is not None:
        req.add_header("Content-Type", "application/json; charset=utf-8")
    for key, value in (headers or {}).items():
        req.add_header(key, value)

    started = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            return Result(response.status, response.read(), time.perf_counter() - started)
    except urllib.error.HTTPError as exc:
        return Result(exc.code, exc.read(), time.perf_counter() - started)
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        return Result(None, b"", time.perf_counter() - started, str(reason))


def check(name: str, ok: bool | None, detail: str = "") -> bool:
    if ok is None:
        SKIPPED.append((name, detail))
        print(f"SKIP  {name}" + (f"  [{detail}]" if detail else ""))
        return False
    if ok:
        PASSED.append(name)
        print(f"PASS  {name}" + (f"  ({detail})" if detail else ""))
        return True
    FAILED.append((name, detail))
    print(f"FAIL  {name}" + (f"  [{detail}]" if detail else ""))
    return False


def section(title: str) -> None:
    print()
    print("=" * 72)
    print(title)
    print("=" * 72)


def load_env() -> dict[str, str]:
    """Read the repo-root .env without printing secrets."""
    values: dict[str, str] = {}
    env_path = REPO / ".env"
    if env_path.exists():
        for raw in env_path.read_text(encoding="utf-8-sig").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip().strip('"').strip("'")
    # Real environment variables win over the file.
    values.update(os.environ)
    return values


def require(url: str, name: str, *, timeout: float = 15.0) -> Result:
    result = request("GET", url, timeout=timeout)
    ok = result.status is not None and 200 <= result.status < 400
    check(name, ok, f"{result.status}" if result.status else result.error)
    return result


def check_services(args: argparse.Namespace) -> None:
    section("1. Local services (T1-T5)")
    require(f"{args.backend}/health", "backend /health")
    require(f"{args.frontend}/", "frontend /")
    require(f"{args.frontend}/staff/reviews", "frontend /staff/reviews")
    require(f"{args.frontend}/staff/inbox", "frontend /staff/inbox")
    require(f"{args.frontend}/portal", "frontend /portal")
    require(f"{args.demo}/moc-mien/", "demo /moc-mien/")
    require(f"{args.demo}/iron-viet/", "demo /iron-viet/")
    require(f"{args.florist_api}/meta", "mock florist /meta")
    require(f"{args.gym_api}/meta", "mock gym /meta")
    require(f"{args.florist_api}/_admin/state", "mock florist admin state")
    require(f"{args.gym_api}/_admin/state", "mock gym admin state")

    health = request("GET", f"{args.backend}/health")
    payload = health.json() or {}
    check("backend health payload", payload.get("status") == "ok", health.text[:160])


def check_external_deps(env: dict[str, str]) -> None:
    section("2. Shared knowledge-base dependencies (UC-02)")

    qdrant_url = env.get("QDRANT_URL", "").rstrip("/")
    qdrant_key = env.get("QDRANT_API_KEY", "")
    if qdrant_url:
        headers = {"api-key": qdrant_key} if qdrant_key else None
        result = request("GET", f"{qdrant_url}/collections", headers=headers, timeout=15)
        check("Qdrant /collections", result.status == 200, f"{result.status or result.error}")
    else:
        check("Qdrant /collections", None, "QDRANT_URL not set")

    seaweed = env.get("FS_S3_ENDPOINT", "").rstrip("/")
    if seaweed:
        result = request("GET", seaweed, timeout=15)
        check(
            "SeaweedFS endpoint",
            result.status is not None and result.status < 500,
            f"{result.status or result.error}",
        )
    else:
        check("SeaweedFS endpoint", None, "FS_S3_ENDPOINT not set")

    embedding = env.get("EMBEDDING_ENDPOINT", "").rstrip("/")
    if embedding:
        result = request("GET", f"{embedding}/models", timeout=15)
        check("embedding /models", result.status == 200, f"{result.status or result.error}")
    else:
        check("embedding /models", None, "EMBEDDING_ENDPOINT not set")

    pii = env.get("PII_TRACER_URL", "").rstrip("/")
    if pii:
        result = request("GET", f"{pii}/health", timeout=15)
        check("PII-Tracer /health", result.status == 200, f"{result.status or result.error}")
    else:
        check("PII-Tracer /health", None, "PII_TRACER_URL not set")

    if env.get("PUBLIC_BASE_URL"):
        base = env["PUBLIC_BASE_URL"].rstrip("/")
        result = request("GET", f"{base}/health", timeout=20)
        check("public tunnel /health", result.status == 200, f"{result.status or result.error}")
    else:
        check("public tunnel /health", None, "PUBLIC_BASE_URL not set (Messenger only)")


def staff_headers(args: argparse.Namespace, token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}", "X-Workspace-ID": args.workspace}


def login_staff(args: argparse.Namespace) -> str | None:
    section("3. Staff authentication")
    result = request(
        "POST",
        f"{args.backend}/api/v1/auth/login",
        body={"username_or_email": args.staff_user, "password": args.staff_password},
        timeout=15,
    )
    payload = result.json() or {}
    ok = check(
        f"staff login ({args.staff_user})",
        result.status == 200 and bool(payload.get("token")),
        f"{result.status or result.error}",
    )
    if ok:
        user = payload.get("user") or {}
        check("staff role", user.get("role") == "staff", str(user.get("role")))
        workspaces = [w.get("workspace_id") for w in payload.get("workspaces") or []]
        check("staff workspace membership", args.workspace in workspaces, str(workspaces))
    return payload.get("token") if ok else None


def chat(
    args: argparse.Namespace,
    session_id: str,
    message: str,
    label: str,
) -> dict[str, Any] | None:
    print(f"\n[{label}] session={session_id}")
    print(f"  > {message}")
    result = request(
        "POST",
        f"{args.backend}/api/chat/message",
        body={"workspace_id": args.workspace, "session_id": session_id, "message": message},
        timeout=args.timeout,
    )
    if result.status != 200:
        check(f"{label} HTTP 200", False, f"{result.status or result.error}: {result.text[:300]}")
        return None
    payload = result.json() or {}
    print(
        f"  < {result.elapsed:5.1f}s handler={payload.get('handler')} "
        f"intent={(payload.get('intent') or {}).get('primary_intent')} "
        f"tools={payload.get('tool_calls_count')} review={payload.get('review_status')}"
    )
    print(f"    reply: {(payload.get('reply') or '')[:240]}")
    return payload


def check_order_lookup(args: argparse.Namespace, prefix: str) -> None:
    section("4. Chat: UC-01 -> UC-03 order lookup")
    payload = chat(
        args,
        f"{prefix}-order",
        "Đơn MM10131 sđt 0393826437 tới đâu rồi em?",
        "order lookup",
    )
    if payload is None:
        return
    check("order handler is uc03", payload.get("handler") == "uc03", str(payload.get("handler")))
    check("order called a tool", (payload.get("tool_calls_count") or 0) >= 1)
    check("order reply is not empty", bool((payload.get("reply") or "").strip()))
    reply = (payload.get("reply") or "").lower()
    check(
        "order reply uses fixture data",
        any(token in reply for token in ("đang giao", "dang giao", "08:00", "10:00")),
        (payload.get("reply") or "")[:160],
    )
    check("chat returned a run_id", bool(payload.get("run_id")), str(payload.get("run_id")))


def check_faq(args: argparse.Namespace, prefix: str) -> None:
    section("5. Chat: UC-02 FAQ with citation")
    payload = chat(
        args,
        f"{prefix}-faq",
        "Cửa hàng chính của Mộc Miên ở đâu vậy shop?",
        "FAQ",
    )
    if payload is None:
        return
    check("FAQ handler is uc02", payload.get("handler") == "uc02", str(payload.get("handler")))
    reply = payload.get("reply") or ""
    check("FAQ reply has a citation", "Nguồn:" in reply, reply[:160])
    check(
        "FAQ reply uses the fixture address",
        "Trần Văn Hoài" in reply or "86 Trần" in reply,
        reply[:160],
    )


def check_review_flow(args: argparse.Namespace, prefix: str, token: str) -> None:
    section("6. Chat: complaint -> staff review -> widget update")
    session_id = f"{prefix}-complaint"
    payload = chat(
        args,
        session_id,
        "Hoa đơn MM10131 giao tới bị dập hết, mình rất bực, sđt 0393826437",
        "complaint",
    )
    if payload is None:
        return

    review_id = payload.get("review_id")
    pending = payload.get("review_status") == "pending"
    if not pending:
        check(
            "complaint held for staff review",
            None,
            f"review_status={payload.get('review_status')} (check HUMAN_REVIEW_ENABLED)",
        )
    else:
        check("complaint held for staff review", True, str(review_id))

    headers = staff_headers(args, token)
    reviews = request(
        "GET",
        f"{args.backend}/api/v1/staff/reviews?status=pending",
        headers=headers,
        timeout=20,
    )
    review_items = (reviews.json() or {}).get("items", []) if reviews.status == 200 else []
    check("staff review queue HTTP 200", reviews.status == 200, f"{reviews.status or reviews.error}")

    if pending and review_id:
        check(
            "review is visible in the staff queue",
            any(item.get("review_id") == review_id for item in review_items),
            str([item.get("review_id") for item in review_items]),
        )
        decision = request(
            "POST",
            f"{args.backend}/api/v1/staff/reviews/{review_id}/decision",
            headers=headers,
            body={"decision": "approve", "note": "e2e_live.py smoke test"},
            timeout=30,
        )
        check("staff approve HTTP 200", decision.status == 200, f"{decision.status or decision.error}")
        if decision.status == 200:
            updates = request(
                "GET",
                f"{args.backend}/api/chat/updates?workspace_id={args.workspace}&session_id={session_id}",
                timeout=20,
            )
            update_items = (updates.json() or {}).get("updates", []) if updates.status == 200 else []
            check("widget updates HTTP 200", updates.status == 200, f"{updates.status or updates.error}")
            check("widget received the approved reply", bool(update_items), str(update_items)[:160])

    tickets = request(
        "GET",
        f"{args.backend}/api/v1/staff/tickets?limit=5",
        headers=headers,
        timeout=20,
    )
    ticket_payload = tickets.json() or {}
    check("staff ticket list HTTP 200", tickets.status == 200, f"{tickets.status or tickets.error}")
    check(
        "ticket list is readable",
        isinstance(ticket_payload.get("tickets"), list),
        str(ticket_payload.get("total")),
    )


def print_summary() -> int:
    section("RESULT")
    print(f"PASSED : {len(PASSED)}")
    print(f"FAILED : {len(FAILED)}")
    print(f"SKIPPED: {len(SKIPPED)}")
    if FAILED:
        print("\nFailures:")
        for name, detail in FAILED:
            print(f"  - {name}: {detail[:500]}")
    if SKIPPED:
        print("\nSkipped:")
        for name, detail in SKIPPED:
            print(f"  - {name}: {detail[:300]}")
    if not FAILED:
        print("\nNext manual check: http://localhost:5500/moc-mien/ and http://localhost:3000/staff/reviews")
    return 0 if not FAILED else 1


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Live E2E smoke test for BizCare")
    parser.add_argument("--backend", default="http://localhost:8000")
    parser.add_argument("--frontend", default="http://localhost:3000")
    parser.add_argument("--demo", default="http://localhost:5500")
    parser.add_argument("--florist-api", default="http://127.0.0.1:8010")
    parser.add_argument("--gym-api", default="http://127.0.0.1:8001")
    parser.add_argument("--workspace", default="moc-mien-florist")
    parser.add_argument("--staff-user", default="staff_mocmien")
    parser.add_argument("--staff-password", default="password123")
    parser.add_argument(
        "--timeout",
        type=float,
        default=420.0,
        help="Per-chat timeout in seconds (real LLM can be slow).",
    )
    parser.add_argument(
        "--quick",
        action="store_true",
        help="Only check services/auth/dependencies; never call the LLM.",
    )
    parser.add_argument(
        "--no-write",
        action="store_true",
        help="Skip the complaint/review scenario (no ticket is created).",
    )
    parser.add_argument(
        "--no-faq",
        action="store_true",
        help="Skip the FAQ scenario (still checks Qdrant/S3/embedding reachability).",
    )
    parser.add_argument(
        "--session-prefix",
        default=f"e2e-{int(time.time())}",
        help="Prefix for the fresh widget session ids.",
    )
    return parser.parse_args()


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    args = parse_args()
    env = load_env()

    print(f"BizCare live smoke test - {time.strftime('%Y-%m-%d %H:%M:%S')}")
    print(f"workspace={args.workspace}  session_prefix={args.session_prefix}")
    if not args.quick:
        print(f"chat timeout={args.timeout:.0f}s per message (real LLM)")

    check_services(args)
    check_external_deps(env)
    token = login_staff(args)

    if args.quick:
        print("\nQuick mode: skipping all LLM chat scenarios.")
        return print_summary()

    if token is None:
        check("chat scenarios", False, "cannot run without a staff token")
        return print_summary()

    check_order_lookup(args, args.session_prefix)
    if not args.no_faq:
        check_faq(args, args.session_prefix)
    if not args.no_write:
        check_review_flow(args, args.session_prefix, token)

    return print_summary()


if __name__ == "__main__":
    raise SystemExit(main())
