"""P3-T11 portal block: S6 assistant, S7 business, S8 widget allowlist, S9 fanpage, S10 dashboard/evals, S11 traces.

DoD checked here (the manual demo test is in docs/PORTAL_CONFIG_DEMO_SCRIPT.md):
- a config change reaches what the agent reads on the next message, no restart;
- allowlist add/remove takes effect on /chat/widget-config immediately;
- the page token never appears in an API response, in the DB file or in a request URL to Meta;
- the trace explorer of one owner refuses another workspace (403) and never serves its runs;
- Business API (issue #83): the address + a sealed key are saved, /meta is checked and synced (never overwritten
  with another workspace's), a fresh workspace keeps answering FAQ / tickets, and UC-08 reads WORKSPACE_CONFIG_DIR
  files immediately (see the "Business API (issue #83)" section at the end).

STRICT CONSTRAINT: No regular expressions are used in this test file.
"""

from __future__ import annotations

import asyncio
import json
import shutil
from pathlib import Path

import httpx
import pytest
import yaml
from fastapi.testclient import TestClient

import core.config as core_config
import services.portal_settings as portal_settings
from main import app
from services import fanpage
from services.auth import AuthService

REPO_ROOT = Path(__file__).resolve().parents[3]
SAMPLE_DATA = REPO_ROOT / "mock_apis" / "data"
MM = "moc-mien-florist"
IV = "iron-viet-fitness"
PAGE_ID = "112233445566778"
PAGE_TOKEN = "EAAtestPAGEtoken1234567890abcdef"  # pragma: allowlist secret


@pytest.fixture
def env(tmp_path, monkeypatch):
    cfg_dir = tmp_path / "ws"
    for ws in (MM, IV):
        shutil.copytree(SAMPLE_DATA / ws, cfg_dir / ws)
    monkeypatch.setenv("WORKSPACE_CONFIG_DIR", str(cfg_dir))
    monkeypatch.setenv("LOCAL_TRACE_DIR", str(tmp_path / "traces"))
    monkeypatch.setenv("EVAL_RESULTS_DIR", str(tmp_path / "evals"))
    monkeypatch.delenv("PLATFORM_ADMIN_USERNAMES", raising=False)
    monkeypatch.setenv("WORKSPACE_API_URLS", "")
    monkeypatch.setenv("MESSENGER_APP_SECRET", "test-app-secret")  # pragma: allowlist secret
    monkeypatch.setenv("MESSENGER_VERIFY_TOKEN", "test-verify-token")  # pragma: allowlist secret
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://bizcare-test.example")
    core_config.get_settings.cache_clear()  # rebuild Settings with the env above
    yield tmp_path
    core_config.get_settings.cache_clear()  # later tests must not keep this env's Settings


@pytest.fixture
def client(env):
    from api.deps import get_auth_service_dep

    auth = AuthService(db_path=env / "auth.db")
    app.dependency_overrides[get_auth_service_dep] = lambda: auth
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


def _login(client: TestClient, username: str) -> str:
    res = client.post(
        "/api/v1/auth/login",
        json={
            "username_or_email": username,
            "password": "password123",  # pragma: allowlist secret
        },
    )
    assert res.status_code == 200, res.text
    return res.json()["token"]


@pytest.fixture
def mm(client):
    token = _login(client, "owner_mocmien")
    return {"Authorization": f"Bearer {token}", "X-Workspace-ID": MM}


@pytest.fixture
def iv(client):
    token = _login(client, "owner_ironviet")
    return {"Authorization": f"Bearer {token}", "X-Workspace-ID": IV}


def _ws_file(env: Path, ws: str, name: str) -> Path:
    return env / "ws" / ws / name


# ---------------------------------------------------------------------------------------------- RBAC
def test_portal_requires_owner_of_the_workspace(client, mm):
    assert client.get("/api/v1/portal/assistant", headers={"X-Workspace-ID": MM}).status_code == 401
    staff = {
        "Authorization": f"Bearer {_login(client, 'staff_mocmien')}",
        "X-Workspace-ID": MM,
    }
    assert client.get("/api/v1/portal/assistant", headers=staff).status_code == 403
    cross = {**mm, "X-Workspace-ID": IV}
    for path in (
        "assistant",
        "business",
        "business-api",
        "widget",
        "fanpage",
        "dashboard",
        "traces",
        "evals",
    ):
        assert client.get(f"/api/v1/portal/{path}", headers=cross).status_code == 403, path


# ---------------------------------------------------------------------------------------------- S6
def test_greeting_without_ai_notice_is_rejected(client, mm):
    body = {
        "assistant_name": "Hoa Mai",
        "greeting": "Dạ, Mộc Miên xin chào anh chị, ai cần gì cứ hỏi ạ!",  # "ai" = who, not an AI notice
        "brand_voice": "- Xưng em, gọi anh/chị, mở đầu bằng Dạ.",
        "staff_hours": "08:00-20:00",
    }
    res = client.put("/api/v1/portal/assistant", headers=mm, json=body)
    assert res.status_code == 422
    assert "AI" in json.dumps(res.json(), ensure_ascii=False)


def test_legacy_greeting_without_ai_notice_is_shown_not_failed(client, mm, env):
    """Workspaces provisioned before P3-T11 stored a greeting with no AI notice: GET must still work."""
    path = _ws_file(env, MM, "widget.json")
    data = json.loads(path.read_text(encoding="utf-8"))
    data["greeting"] = "Dạ, Mộc Miên xin chào anh/chị ạ! Em có thể hỗ trợ gì cho mình ạ?"
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    res = client.get("/api/v1/portal/assistant", headers=mm)
    assert res.status_code == 200 and res.json()["greeting_has_ai_notice"] is False


def test_assistant_change_reaches_the_agent_without_restart(client, mm, env):
    from agents.uc02_faq.agent import FaqAgent
    from core.config import load_agent_config, load_brand_voice

    faq = FaqAgent(MM, retriever=object(), business_name="Mộc Miên")  # one instance, as the app keeps
    before = faq.brand_voice
    voice = "- Luôn xưng 'Mộc Miên', gọi khách là 'quý khách', kết thúc bằng 'trân trọng'."
    res = client.put(
        "/api/v1/portal/assistant",
        headers=mm,
        json={
            "assistant_name": "Hoa Mai",
            "greeting": "Dạ, Mộc Miên xin chào quý khách! Em là Hoa Mai, trợ lý AI của tiệm.",
            "brand_voice": voice,
            "staff_hours": "08:00-20:00",
            "widget_theme": "dark",
        },
    )
    assert res.status_code == 200, res.text
    assert res.json()["assistant_name"] == "Hoa Mai"
    assert res.json()["widget_theme"] == "dark"

    # What UC-02 / UC-03 put in the <brand_voice> block of the next prompt
    assert voice in load_brand_voice(MM) and "Hoa Mai" in load_brand_voice(MM)
    assert faq.brand_voice != before and voice in faq.brand_voice
    assert str(load_agent_config(MM).staff_hours) == "08:00-20:00"
    # Comments of agent.yaml are kept
    assert "# Điểm cosine tối thiểu" in _ws_file(env, MM, "agent.yaml").read_text(encoding="utf-8")
    # The widget shows the new greeting & theme (public profile on widget-config)
    key = json.loads(_ws_file(env, MM, "widget.json").read_text(encoding="utf-8"))["public_key"]
    cfg = client.get(
        "/api/v1/chat/widget-config",
        params={"workspace_id": MM, "public_key": key, "domain": "localhost"},
    )
    assert cfg.status_code == 200
    assert cfg.json()["profile"]["greeting"].endswith("trợ lý AI của tiệm.")
    assert cfg.json()["profile"]["widget_theme"] == "dark"


def test_uc03_prompt_uses_the_new_voice(client, mm):
    from agents.uc03_agent.prompt import build_uc03_system_prompt
    from business_api.contract import BusinessMeta
    from core.config import load_brand_voice

    client.put(
        "/api/v1/portal/assistant",
        headers=mm,
        json={
            "assistant_name": "Hoa Mai",
            "greeting": "Dạ, Mộc Miên xin chào! Em là trợ lý AI của tiệm.",
            "brand_voice": "- Giọng vui tươi, mỗi câu trả lời kết thúc bằng một biểu tượng 🌸.",
        },
    )
    meta = BusinessMeta.model_validate_json(_ws_file_meta(MM))
    prompt = build_uc03_system_prompt(meta, today="2026-11-28", brand_voice=load_brand_voice(MM))
    assert "biểu tượng 🌸" in prompt and "Hoa Mai" in prompt


def _ws_file_meta(ws: str) -> str:
    return (SAMPLE_DATA / ws / "meta.json").read_text(encoding="utf-8")


# ---------------------------------------------------------------------------------------------- S7
def test_business_thresholds_apply_to_agent_config(client, mm, env):
    from core.config import load_agent_config

    cur = client.get("/api/v1/portal/business", headers=mm).json()
    assert cur["api_profile"]["name"] == "Mộc Miên Florist"
    assert "approval_thresholds" not in cur  # #94: no money threshold on the portal any more
    policy_before = _ws_file(env, MM, "policy.yaml").read_text(encoding="utf-8")
    body = {
        "brand_name": "Mộc Miên Florist",
        "hotline": "0292 3 868 186",
        "zalo": "0939 868 186",
        "kb_relevance_threshold": 0.72,
        "profile_retention_days": 45,
    }
    res = client.put("/api/v1/portal/business", headers=mm, json=body)
    assert res.status_code == 200, res.text
    cfg = load_agent_config(MM)
    assert cfg.kb_relevance_threshold == 0.72 and cfg.profile_retention_days == 45
    assert _ws_file(env, MM, "policy.yaml").read_text(encoding="utf-8") == policy_before  # never written
    old_client = {**body, "approval_thresholds": [{"request_type": "refund", "auto_approve_max_vnd": 1}]}
    assert client.put("/api/v1/portal/business", headers=mm, json=old_client).status_code == 422

    bad = client.put("/api/v1/portal/business", headers=mm, json={**body, "hotline": "gọi em nha"})
    assert bad.status_code == 422
    bad = client.put(
        "/api/v1/portal/business",
        headers=mm,
        json={**body, "profile_retention_days": 365},
    )
    assert bad.status_code == 422


def test_uc02_relevance_threshold_is_read_per_question(client, mm):
    from agents.uc02_faq.agent import FaqAgent

    faq = FaqAgent(MM, retriever=object(), business_name="Mộc Miên")
    body = client.get("/api/v1/portal/business", headers=mm).json()
    body.pop("api_profile")
    client.put(
        "/api/v1/portal/business",
        headers=mm,
        json={**body, "kb_relevance_threshold": 0.81},
    )
    assert faq.relevance_threshold == 0.81
    assert FaqAgent(MM, retriever=object(), relevance_threshold=0.3).relevance_threshold == 0.3


# ---------------------------------------------------------------------------------------------- S8
def _widget_ok(client: TestClient, key: str, domain: str) -> int:
    return client.get(
        "/api/v1/chat/widget-config",
        params={"workspace_id": MM, "public_key": key, "domain": domain},
    ).status_code


def test_allowlist_add_remove_takes_effect_immediately(client, mm):
    w = client.get("/api/v1/portal/widget", headers=mm).json()
    key = w["public_key"]
    assert _widget_ok(client, key, "shop-moi.vn") == 403

    res = client.put(
        "/api/v1/portal/widget",
        headers=mm,
        json={
            "allowed_domains": [
                "localhost",
                "https://Shop-Moi.vn/trang-chu",
                "shop-moi.vn",
            ]
        },
    )
    assert res.status_code == 200, res.text
    assert res.json()["allowed_domains"] == [
        "localhost",
        "shop-moi.vn",
    ]  # normalised, deduplicated
    assert _widget_ok(client, key, "shop-moi.vn") == 200
    assert _widget_ok(client, key, "www.shop-moi.vn") == 200  # subdomain

    client.put("/api/v1/portal/widget", headers=mm, json={"allowed_domains": ["localhost"]})
    assert _widget_ok(client, key, "shop-moi.vn") == 403

    for bad in ("*.shop.vn", "shop vn", "-shop.vn"):
        assert client.put("/api/v1/portal/widget", headers=mm, json={"allowed_domains": [bad]}).status_code == 422


def test_rotating_public_key_disables_old_embed(client, mm):
    old = client.get("/api/v1/portal/widget", headers=mm).json()["public_key"]
    new = client.post("/api/v1/portal/widget/rotate-key", headers=mm).json()["public_key"]
    assert new != old and new.startswith("pk_live_")
    assert _widget_ok(client, old, "localhost") == 401
    assert _widget_ok(client, new, "localhost") == 200


def test_new_workspace_gets_a_public_key_and_ai_greeting(client, mm, env):
    res = client.post(
        "/api/v1/workspaces",
        headers={"Authorization": mm["Authorization"]},
        json={
            "workspace_id": "tiem-hoa-lan",
            "name": "Tiệm Hoa Lan",
            "greeting": "Chào bạn!",
        },
    )
    assert res.status_code == 201, res.text
    widget = json.loads(_ws_file(env, "tiem-hoa-lan", "widget.json").read_text(encoding="utf-8"))
    assert widget["public_key"].startswith("pk_live_tiem_hoa_lan_")
    assert "trợ lý AI" in widget["greeting"]  # "Chào bạn!" has no AI notice, so the default is used
    # A new workspace allows only the default dev host (DEFAULT_WIDGET_HOST_DOMAIN) until the owner adds domains
    allowed = widget["allowed_domains"]
    for domain, expected in ((allowed[0], 200), ("tiemhoalan.vn", 403)):
        assert (
            client.get(
                "/api/v1/chat/widget-config",
                params={
                    "workspace_id": "tiem-hoa-lan",
                    "public_key": widget["public_key"],
                    "domain": domain,
                },
            ).status_code
            == expected
        ), domain


# ---------------------------------------------------------------------------------------------- S9
class FakeGraph:
    """Meta Graph API stand-in that also asserts the token never travels in the URL."""

    def __init__(self, page_id: str = PAGE_ID, subscribed: bool = True) -> None:
        self.page_id = page_id
        self.subscribed = subscribed
        self.urls: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.urls.append(str(request.url))
        assert PAGE_TOKEN not in str(request.url)
        if request.headers.get("Authorization") != f"Bearer {PAGE_TOKEN}":
            return httpx.Response(400, json={"error": {"message": "Invalid OAuth access token"}})
        path = request.url.path
        if path.endswith("/me"):
            return httpx.Response(200, json={"id": self.page_id, "name": "Mộc Miên Test Page"})
        if path.endswith("/subscribed_apps") and request.method == "POST":
            self.subscribed = True
            return httpx.Response(200, json={"success": True})
        if path.endswith("/subscribed_apps"):
            data = [{"id": "1", "name": "BizCare Dev", "subscribed_fields": ["messages"]}] if self.subscribed else []
            return httpx.Response(200, json={"data": data})
        return httpx.Response(404, json={"error": {"message": "unknown"}})


def _use_graph(monkeypatch, graph: FakeGraph) -> None:
    monkeypatch.setattr(
        fanpage,
        "graph_client",
        lambda: httpx.Client(base_url="https://graph.test/v24.0", transport=httpx.MockTransport(graph)),
    )


def test_page_token_is_write_only_and_sealed(client, mm, env):
    res = client.put(
        "/api/v1/portal/fanpage",
        headers=mm,
        json={
            "page_id": PAGE_ID,
            "page_name": "Mộc Miên Test",
            "page_access_token": PAGE_TOKEN,
        },
    )
    assert res.status_code == 200, res.text
    assert PAGE_TOKEN not in res.text and res.json()["token_saved"] is True
    assert PAGE_TOKEN not in client.get("/api/v1/portal/fanpage", headers=mm).text
    assert PAGE_TOKEN.encode() not in (env / "channels.db").read_bytes()
    assert fanpage.page_token(MM) == PAGE_TOKEN  # only backend code can open it
    assert fanpage.workspace_for_page(PAGE_ID) == MM

    # Updating the name keeps the sealed token; changing the page requires a new token
    assert (
        client.put(
            "/api/v1/portal/fanpage",
            headers=mm,
            json={"page_id": PAGE_ID, "page_name": "Mới"},
        ).status_code
        == 200
    )
    assert fanpage.page_token(MM) == PAGE_TOKEN
    assert client.put("/api/v1/portal/fanpage", headers=mm, json={"page_id": "999888777666"}).status_code == 400


def test_same_page_cannot_be_connected_to_two_workspaces(client, mm, iv):
    body = {"page_id": PAGE_ID, "page_access_token": PAGE_TOKEN}
    assert client.put("/api/v1/portal/fanpage", headers=mm, json=body).status_code == 200
    assert client.put("/api/v1/portal/fanpage", headers=iv, json=body).status_code == 400


def test_connection_check_turns_green_after_webhook_and_subscription(client, mm, monkeypatch):
    graph = FakeGraph(subscribed=False)
    _use_graph(monkeypatch, graph)
    client.put(
        "/api/v1/portal/fanpage",
        headers=mm,
        json={"page_id": PAGE_ID, "page_access_token": PAGE_TOKEN},
    )

    first = client.post("/api/v1/portal/fanpage/check", headers=mm).json()
    failing = {c["key"] for c in first["checks"] if not c["ok"]}
    assert first["ok"] is False and failing == {"webhook_verified", "page_subscribed"}

    # Meta's handshake on the real endpoint marks the webhook as verified
    hs = client.get(
        "/api/webhook/messenger",
        params={
            "hub.mode": "subscribe",
            "hub.verify_token": "test-verify-token",
            "hub.challenge": "8899",
        },
    )
    assert hs.status_code == 200 and hs.text == "8899"
    second = client.post("/api/v1/portal/fanpage/subscribe", headers=mm).json()
    assert second["ok"] is True, second
    assert all(PAGE_TOKEN not in u for u in graph.urls)
    view = client.get("/api/v1/portal/fanpage", headers=mm).json()
    assert view["last_check_ok"] is True and view["page_subscribed"] is True
    assert view["callback_url"] == "https://bizcare-test.example/api/webhook/messenger"
    assert PAGE_TOKEN not in json.dumps(view)


def test_token_of_another_page_is_reported(client, mm, monkeypatch):
    _use_graph(monkeypatch, FakeGraph(page_id="555"))
    client.put(
        "/api/v1/portal/fanpage",
        headers=mm,
        json={"page_id": PAGE_ID, "page_access_token": PAGE_TOKEN},
    )
    res = client.post("/api/v1/portal/fanpage/check", headers=mm).json()
    page_check = next(c for c in res["checks"] if c["key"] == "page_token")
    assert res["ok"] is False and page_check["ok"] is False and "555" in page_check["detail"]


def test_self_test_handshake_is_not_counted_as_meta_verification(client):
    res = client.get(
        "/api/webhook/messenger",
        params={
            "hub.mode": "subscribe",
            "hub.verify_token": "test-verify-token",
            "hub.challenge": fanpage.SELF_TEST_CHALLENGE_PREFIX + "abc",
        },
    )
    assert res.status_code == 200
    assert fanpage.get_store().event(fanpage.WEBHOOK_VERIFIED_KEY) is None


# ---------------------------------------------------------------------------------------------- S10 / S11
def _write_traces(env: Path) -> None:
    lines = {
        MM: [
            {
                "run_id": "run-mm-1",
                "workspace_id": MM,
                "conversation_id": "s-a",
                "timestamp": "2099-01-01T01:00:00+00:00",
                "status": "success",
                "tool_calls": [
                    {
                        "tool_name": "get_order",
                        "arguments": {"order_id": "MM10001", "phone": "[SĐT]"},
                        "output": {"status": "ok"},
                        "latency_ms": 12.0,
                        "status_": "success",
                    },
                    {
                        "tool_name": "create_ticket",
                        "arguments": {},
                        "output": {"status": "done"},
                        "latency_ms": 3.0,
                    },
                ],
                "token_usage": {
                    "prompt_tokens": 100,
                    "completion_tokens": 20,
                    "total_tokens": 120,
                    "estimated_cost_usd": 0.00003,
                },
                "ticket_branch": [{"event": "created", "ticket_id": "TK1"}],
            },
            {
                "run_id": "run-mm-1",
                "node": "workflow",
                "workspace_id": MM,
                "conversation_id": "s-a",
                "timestamp": "2099-01-01T01:00:01+00:00",
                "total_latency_ms": 2100,
                "input_message": "Đơn MM10001 sđt [SĐT]",
                "handler": "uc03",
                "intent": {"primary_intent": "order_status"},
                "tool_calls": [],
                "nodes": [
                    {"node": "load_context", "latency_ms": 1, "status": "success"},
                    {"node": "classify", "latency_ms": 800, "status": "success"},
                    {"node": "uc03", "latency_ms": 900, "status": "success"},
                    {"node": "uc08_review", "latency_ms": 300, "status": "success"},
                ],
                "skills": [{"skill": "intent-extraction", "node": "classify"}],
                "uc08_review": {"final_verdict": "approve", "rounds": []},
                "memory": {"history_turns": 2},
                "token_usage": {
                    "prompt_tokens": 300,
                    "completion_tokens": 50,
                    "total_tokens": 350,
                    "estimated_cost_usd": 0.00008,
                    "llm_calls": 2,
                },
                "final_response": "Dạ đơn đang giao ạ.",
            },
            {
                "run_id": "run-mm-2",
                "node": "workflow",
                "workspace_id": MM,
                "conversation_id": "s-b",
                "timestamp": "2099-01-01T02:00:00+00:00",
                "total_latency_ms": 1500,
                "handler": "uc02",
                "intent": {"primary_intent": "faq"},
                "tool_calls": [],
                "retrieval": {"documents": [{"doc_id": "faq.md", "version": 3, "title": "FAQ", "score": 0.8}]},
                "review": {"status": "pending", "review_id": "rv-1"},
            },
        ],
        IV: [
            {
                "run_id": "run-iv-secret",
                "node": "workflow",
                "workspace_id": IV,
                "conversation_id": "s-x",
                "timestamp": "2099-01-01T03:00:00+00:00",
                "handler": "uc02",
                "tool_calls": [],
            },
        ],
    }
    for ws, recs in lines.items():
        d = env / "traces" / ws
        d.mkdir(parents=True, exist_ok=True)
        (d / "trace.jsonl").write_text(
            "\n".join(json.dumps(r, ensure_ascii=False) for r in recs) + "\n",
            encoding="utf-8",
        )


def test_trace_explorer_lists_and_merges_only_own_workspace(client, mm, env):
    _write_traces(env)
    res = client.get("/api/v1/portal/traces", headers=mm).json()
    ids = [r["run_id"] for r in res["runs"]]
    assert ids == ["run-mm-2", "run-mm-1"] and "run-iv-secret" not in json.dumps(res)
    run1 = next(r for r in res["runs"] if r["run_id"] == "run-mm-1")
    assert run1["use_cases"] == ["UC-01", "UC-03", "UC-04", "UC-06", "UC-08"]
    assert run1["total_tokens"] == 470 and run1["tool_calls_count"] == 2
    assert next(r for r in res["runs"] if r["run_id"] == "run-mm-2")["status"] == "pending_review"

    detail = client.get("/api/v1/portal/traces/run-mm-1", headers=mm).json()
    assert [n["node"] for n in detail["nodes"]][:2] == ["load_context", "classify"]
    assert detail["classification"]["primary_intent"] == "order_status"
    assert {t["tool_name"] for t in detail["tool_calls"]} == {
        "get_order",
        "create_ticket",
    }
    assert detail["reviewer"]["final_verdict"] == "approve"
    assert detail["skills"][0]["skill"] == "intent-extraction"
    assert len(detail["tokens"]["sources"]) == 2
    rag = client.get("/api/v1/portal/traces/run-mm-2", headers=mm).json()["retrieval"]["documents"][0]
    assert rag["doc_id"] == "faq.md" and rag["version"] == 3

    filtered = client.get("/api/v1/portal/traces", headers=mm, params={"use_case": "UC-02"}).json()
    assert [r["run_id"] for r in filtered["runs"]] == ["run-mm-2"]


def test_trace_of_another_workspace_is_refused(client, mm, iv, env):
    _write_traces(env)
    # Other workspace in the header: 403 (owner of moc-mien is not a member of iron-viet)
    assert client.get("/api/v1/portal/traces", headers={**mm, "X-Workspace-ID": IV}).status_code == 403
    assert client.get("/api/v1/portal/traces/run-iv-secret", headers={**mm, "X-Workspace-ID": IV}).status_code == 403
    # Own workspace in the header but another workspace's run id: not found, nothing leaked
    res = client.get("/api/v1/portal/traces/run-iv-secret", headers=mm)
    assert res.status_code == 404 and "s-x" not in res.text
    # The right owner sees it
    assert client.get("/api/v1/portal/traces/run-iv-secret", headers=iv).status_code == 200


def test_dashboard_counts_runs_tickets_and_costs(client, mm, env):
    _write_traces(env)
    res = client.get("/api/v1/portal/dashboard", headers=mm, params={"days": 90}).json()
    # Fixture timestamps are in 2099 (always "recent"), so they are counted in the window
    assert res["totals"]["runs"] == 2 and res["totals"]["conversations"] == 2
    assert res["by_use_case"]["UC-04"] == 1 and res["uc08_verdicts"] == {"approve": 1}
    assert res["totals"]["pending_reviews"] == 1
    assert len(res["series"]) == 90


def _write_sample_eval_run(env: Path, tag: str = "baseline", stamp: str = "20261128_100000") -> None:
    out = env / "evals" / tag / stamp
    out.mkdir(parents=True, exist_ok=True)
    (out / "results.json").write_text(
        json.dumps(
            {
                "meta": {
                    "tag": tag,
                    "mode": "offline",
                    "started_at": "2026-11-28T10:00:00+07:00",
                    "finished_at": "2026-11-28T10:01:00+07:00",
                    "duration_s": 60.0,
                    "session_id": "internal-session-xyz",
                    "model": None,
                    "suites": ["uc03"],
                    "python": "3.12.16",
                    "platform": "Linux-6.8.0-internal-host-x86_64",
                    "dataset_combined_sha256": "abcdef0123456789fedcba9876543210",  # pragma: allowlist secret
                    "dataset_frozen_at": "2026-11-01T00:00:00+07:00",
                    "dataset_drift": ["/srv/internal/evals/datasets/uc03.json changed"],
                    "extra_internal_field": "should-not-leak",
                },
                "suites": [
                    {
                        "uc": "uc03",
                        "title": "Tra cứu",
                        "status": "ok",
                        "metrics": {},
                        "usage": {"turns": 3},
                        "notes": [],
                        "blocked_reason": "",
                        "cases": [{"secret": "case data"}],  # pragma: allowlist secret
                        "checks": [
                            {
                                "name": "Tool đúng",
                                "target": ">= 90%",
                                "value": 0.95,
                                "passed": True,
                                "result": "PASS",
                                "detail": "",
                                "source": "§3.5",
                            },
                            {
                                "name": "Faithfulness",
                                "target": ">= 0.9",
                                "value": None,
                                "passed": None,
                                "result": "N/A",
                                "detail": "",
                                "source": "§3.4",
                            },
                        ],
                    }
                ],
                "dataset_checks": [],
            }
        ),
        encoding="utf-8",
    )


def test_eval_dashboard_reads_runner_output(client, mm, env, monkeypatch):
    _write_sample_eval_run(env)
    monkeypatch.setenv("PLATFORM_ADMIN_USERNAMES", "owner_mocmien")

    runs = client.get("/api/v1/portal/evals", headers=mm).json()["runs"]
    assert runs[0]["tag"] == "baseline" and runs[0]["passed"] == 1 and runs[0]["not_measured"] == 1
    detail = client.get("/api/v1/portal/evals/baseline/20261128_100000", headers=mm).json()
    assert detail["suites"][0]["checks"][0]["value"] == 0.95
    assert "case data" not in json.dumps(detail)  # aggregates only
    # Safe display metadata is kept; host/internal metadata is stripped.
    assert detail["meta"]["tag"] == "baseline"
    assert detail["meta"]["mode"] == "offline"
    assert detail["meta"]["model"] is None
    assert detail["meta"]["dataset_sha256"] == "abcdef0123456789"
    assert detail["meta"]["dataset_drift"] is True
    for forbidden_key in ("python", "platform", "session_id", "dataset_combined_sha256", "extra_internal_field"):
        assert forbidden_key not in detail["meta"]
    assert "internal-host" not in json.dumps(detail)
    assert "/srv/internal/" not in json.dumps(detail)
    assert client.get("/api/v1/portal/evals/..%2F..%2Fetc/x", headers=mm).status_code == 404


def test_eval_endpoints_reject_non_admin_and_self_registered_owner(client, mm, iv, env, monkeypatch):
    _write_sample_eval_run(env, tag="platform-baseline", stamp="20261128_100000")

    # 1. Fail-closed when PLATFORM_ADMIN_USERNAMES is unset: regular owners get 403 on both v1 and alias routes.
    for path in (
        "/api/v1/portal/evals",
        "/api/v1/portal/evals/platform-baseline/20261128_100000",
        "/api/portal/evals",
        "/api/portal/evals/platform-baseline/20261128_100000",
    ):
        assert client.get(path, headers=mm).status_code == 403, path

    # 2. Unauthenticated caller gets 401; staff gets 403.
    assert client.get("/api/v1/portal/evals", headers={"X-Workspace-ID": MM}).status_code == 401
    staff = {"Authorization": f"Bearer {_login(client, 'staff_mocmien')}", "X-Workspace-ID": MM}
    assert client.get("/api/v1/portal/evals", headers=staff).status_code == 403

    # 3. Even when an explicit platform admin is configured, a newly self-registered workspace owner gets 403.
    monkeypatch.setenv("PLATFORM_ADMIN_USERNAMES", "owner_mocmien")
    reg = client.post(
        "/api/v1/auth/register",
        json={
            "username": "fresh_owner_01",
            "email": "fresh_owner_01@example.com",
            "password": "password123",  # pragma: allowlist secret
            "role": "owner",
            "initial_workspace_id": "ws-fresh-tenant",
            "initial_workspace_name": "Fresh Tenant",
        },
    )
    assert reg.status_code == 201, reg.text
    fresh_headers = {
        "Authorization": f"Bearer {reg.json()['token']}",
        "X-Workspace-ID": "ws-fresh-tenant",
    }
    assert client.get("/api/v1/portal/evals", headers=fresh_headers).status_code == 403
    detail_res = client.get("/api/v1/portal/evals/platform-baseline/20261128_100000", headers=fresh_headers)
    assert detail_res.status_code == 403

    # Another existing non-admin owner is also rejected.
    assert client.get("/api/v1/portal/evals", headers=iv).status_code == 403
    assert client.get("/api/v1/portal/evals/platform-baseline/20261128_100000", headers=iv).status_code == 403

    # Configured platform admin still cannot bypass workspace ownership header check.
    assert client.get("/api/v1/portal/evals", headers={**mm, "X-Workspace-ID": IV}).status_code == 403
    # Configured platform admin with own workspace header succeeds.
    assert client.get("/api/v1/portal/evals", headers=mm).status_code == 200


def test_review_triggers_default_to_all_and_save_per_workspace(client, mm, iv, env):
    from core.config import ReviewTrigger, load_agent_config

    all_five = ["complaint", "refund_return", "human_request", "angry", "ungrounded_facts"]
    cur = client.get("/api/v1/portal/business", headers=mm).json()
    assert cur["review_triggers"] == all_five  # nothing in agent.yaml: all on

    body = {k: v for k, v in cur.items() if k != "api_profile"}
    res = client.put(
        "/api/v1/portal/business", headers=mm, json={**body, "review_triggers": ["angry", "complaint", "angry"]}
    )
    assert res.status_code == 200, res.text
    assert res.json()["review_triggers"] == ["complaint", "angry"]  # deduplicated, fixed order
    assert "review_triggers: [complaint, angry]" in _ws_file(env, MM, "agent.yaml").read_text(encoding="utf-8")
    assert load_agent_config(MM).review_triggers == {ReviewTrigger.COMPLAINT, ReviewTrigger.ANGRY}
    assert client.get("/api/v1/portal/business", headers=iv).json()["review_triggers"] == all_five  # other ws

    assert client.put("/api/v1/portal/business", headers=mm, json={**body, "review_triggers": []}).status_code == 200
    assert load_agent_config(MM).review_triggers == frozenset()
    # Left out (older client): the stored choice is kept.
    assert client.put("/api/v1/portal/business", headers=mm, json=body | {"review_triggers": None}).status_code == 200
    assert load_agent_config(MM).review_triggers == frozenset()
    bad = client.put("/api/v1/portal/business", headers=mm, json={**body, "review_triggers": ["vip"]})
    assert bad.status_code == 422


def test_line_editor_replaces_a_block_list_and_writes_lists_on_one_line():
    from services.portal_settings import set_yaml_keys

    text = "# owner note\nreview_triggers:\n  - complaint\n  - angry\nstaff_hours: 08:00-21:00\n"
    out = set_yaml_keys(text, {"review_triggers": ["human_request"]})
    assert out == "# owner note\nreview_triggers: [human_request]\nstaff_hours: 08:00-21:00\n"
    off = set_yaml_keys(text, {"review_triggers": None})
    assert yaml.safe_load(off) == {"staff_hours": "08:00-21:00"}


def test_sample_agent_yaml_round_trips_through_line_editor():
    from core.config import WorkspaceAgentFile
    from services.portal_settings import set_yaml_keys

    text = (SAMPLE_DATA / MM / "agent.yaml").read_text(encoding="utf-8")
    out = set_yaml_keys(
        text,
        {
            "profile_retention_days": 40,
            "staff_hours": None,
            "kb_relevance_threshold": 0.7,
        },
    )
    data = yaml.safe_load(out)
    assert data["profile_retention_days"] == 40 and "staff_hours" not in data
    assert data["kb_relevance_threshold"] == 0.7
    # reused the commented "# profile_retention_days: 30" line instead of appending a duplicate
    assert out.count("profile_retention_days") == 1 and "# profile_retention_days" not in out
    assert "# staff_hours" in out and "# Giờ nhân viên CSKH" in out  # turned off, comments kept
    WorkspaceAgentFile.model_validate(data)


# ============================================================================================ Business API (issue #83)
# Save the address/key, check & sync /meta, and the safe fallbacks that let a freshly provisioned workspace keep
# working before it connects its own system (docs/PORTAL_BUSINESS_API_INTEGRATION.md). Everything imported for
# this section comes from the module header above; only asyncio is added there.

API_KEY = "biz-api-key-0123456789abcdef"  # pragma: allowlist secret
NEW_WS = "tiem-nong-tra"


# ---------------------------------------------------------------------------------------------- PUT: save
def test_save_business_api_seals_key_and_never_returns_it(client, mm, env):
    from core.config import load_agent_config
    from security.sealed import unseal

    url = "https://api.mocmien.invalid/v1/"
    res = client.put(
        "/api/v1/portal/business-api",
        headers=mm,
        json={"business_api_url": url, "business_api_token": API_KEY},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert API_KEY not in res.text
    assert body["business_api_url"] == "https://api.mocmien.invalid/v1"  # trailing "/" dropped
    assert body["connected"] is True and body["token_saved"] is True
    assert body["meta_synced"] is True  # the sample workspace already ships a meta.json

    text = _ws_file(env, MM, "agent.yaml").read_text(encoding="utf-8")
    assert "business_api_url: https://api.mocmien.invalid/v1" in text
    assert API_KEY not in text
    assert "sealed:" in text
    cfg = load_agent_config(MM)
    assert cfg.business_api_url == "https://api.mocmien.invalid/v1"
    assert cfg.business_api_token == API_KEY  # only backend code can open it
    sealed = yaml.safe_load(text)["business_api_token"]
    assert unseal(sealed.removeprefix("sealed:")) == API_KEY

    got = client.get("/api/v1/portal/business-api", headers=mm)
    assert got.status_code == 200 and API_KEY not in got.text
    assert got.json()["token_saved"] is True


def test_blank_key_keeps_existing_one_then_clear_token_removes_it(client, mm, env):
    from core.config import load_agent_config

    client.put(
        "/api/v1/portal/business-api",
        headers=mm,
        json={"business_api_url": "https://api.mocmien.invalid", "business_api_token": API_KEY},
    )
    # Changing the address with an empty key keeps the saved (sealed) key
    res = client.put(
        "/api/v1/portal/business-api",
        headers=mm,
        json={"business_api_url": "https://api-2.mocmien.invalid", "business_api_token": "   "},
    )
    assert res.status_code == 200, res.text
    assert res.json()["token_saved"] is True
    cfg = load_agent_config(MM)
    assert cfg.business_api_url == "https://api-2.mocmien.invalid"
    assert cfg.business_api_token == API_KEY

    cleared = client.put(
        "/api/v1/portal/business-api",
        headers=mm,
        json={"business_api_url": "https://api-2.mocmien.invalid", "clear_token": True},
    )
    assert cleared.status_code == 200 and cleared.json()["token_saved"] is False
    cfg = load_agent_config(MM)
    assert cfg.business_api_url == "https://api-2.mocmien.invalid" and cfg.business_api_token is None
    # The key is gone as an active value (commented out like every cleared setting, so agent.yaml still parses)
    data = yaml.safe_load(_ws_file(env, MM, "agent.yaml").read_text(encoding="utf-8"))
    assert "business_api_token" not in data


def test_disconnect_clears_url_key_and_saved_meta(client, mm, env):
    from core.config import load_agent_config

    client.put(
        "/api/v1/portal/business-api",
        headers=mm,
        json={"business_api_url": "https://api.mocmien.invalid", "business_api_token": API_KEY},
    )
    assert _ws_file(env, MM, "meta.json").is_file()
    res = client.put("/api/v1/portal/business-api", headers=mm, json={"business_api_url": None})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["connected"] is False and body["token_saved"] is False and body["meta_synced"] is False
    assert {t["reason"] for t in body["generic_tools"]} == {"not_connected"}  # mọi generic tool tắt, có lý do
    cfg = load_agent_config(MM)
    assert cfg.business_api_url is None and cfg.business_api_token is None
    assert not _ws_file(env, MM, "meta.json").exists()


@pytest.mark.parametrize(
    "bad_url",
    [
        "ftp://api.example.invalid",
        "api.example.invalid",  # no scheme
        "https://",
        "https://user:pass@api.example.invalid",  # pragma: allowlist secret
        "https://api.example .invalid",
    ],
)
def test_invalid_business_api_url_is_rejected(client, mm, bad_url):
    res = client.put("/api/v1/portal/business-api", headers=mm, json={"business_api_url": bad_url})
    assert res.status_code == 422, res.text


@pytest.mark.parametrize(
    "internal_url",
    [
        "http://127.0.0.1:8010",
        "https://127.0.0.1",
        "http://[::1]:8010",
        "http://localhost:8010",
        "https://sub.localhost/v1",
        "http://10.0.0.1:8000",
        "http://172.16.0.1:8000",
        "http://192.168.1.1:8000",
        "http://169.254.169.254/latest/meta-data",
        "http://[fe80::1]:8000",
        "http://100.64.0.1:8000",
        "http://0.0.0.0:8000",
        "http://224.0.0.1:8000",
        "http://240.0.0.1:8000",
        "http://[::ffff:127.0.0.1]:8000",
        "http://[::ffff:169.254.169.254]",
        "http://[fc00::1]:8000",
    ],
)
def test_private_and_internal_business_api_urls_are_rejected(client, mm, monkeypatch, internal_url):
    monkeypatch.delenv("ALLOW_PRIVATE_BUSINESS_API_URLS", raising=False)
    res = client.put("/api/v1/portal/business-api", headers=mm, json={"business_api_url": internal_url})
    assert res.status_code == 422, res.text


def test_dns_resolved_private_business_api_url_is_rejected(client, mm, monkeypatch):
    import socket

    monkeypatch.delenv("ALLOW_PRIVATE_BUSINESS_API_URLS", raising=False)
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, port, *args, **kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("127.0.0.1", port))
        ],
    )
    res = client.put(
        "/api/v1/portal/business-api",
        headers=mm,
        json={"business_api_url": "https://rebind.example.com"},
    )
    assert res.status_code == 422, res.text


def test_ssrf_loopback_listener_receives_zero_requests_and_opt_in_works(client, mm, env, monkeypatch):
    import http.server
    import threading

    marker = "INTERNAL-SECRET-MARKER-918"
    hits: list[str] = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            hits.append(self.path)
            payload = json.dumps({"detail": marker}).encode("utf-8")
            self.send_response(500)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, format, *args):  # noqa: A002
            return

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        monkeypatch.delenv("ALLOW_PRIVATE_BUSINESS_API_URLS", raising=False)
        monkeypatch.setenv("APP_ENV", "development")

        # 1. Default: PUT rejects loopback with 422 and opens no socket.
        put_res = client.put(
            "/api/v1/portal/business-api",
            headers=mm,
            json={"business_api_url": f"http://127.0.0.1:{port}"},
        )
        assert put_res.status_code == 422, put_res.text
        assert hits == []

        # 2. Even if configured via WORKSPACE_API_URLS, POST /check blocks before connecting.
        monkeypatch.setenv("WORKSPACE_API_URLS", f"{MM}=http://127.0.0.1:{port}")
        check_res = client.post("/api/v1/portal/business-api/check", headers=mm)
        assert check_res.status_code == 200, check_res.text
        body = check_res.json()
        assert body["ok"] is False
        assert hits == []
        assert marker not in check_res.text

        # 3. Opt-in flag allows local dev mocks, and failed check still does not reflect raw error bodies.
        monkeypatch.setenv("ALLOW_PRIVATE_BUSINESS_API_URLS", "true")
        allowed_put = client.put(
            "/api/v1/portal/business-api",
            headers=mm,
            json={"business_api_url": f"http://127.0.0.1:{port}"},
        )
        assert allowed_put.status_code == 200, allowed_put.text
        allowed_check = client.post("/api/v1/portal/business-api/check", headers=mm)
        assert allowed_check.status_code == 200, allowed_check.text
        assert len(hits) == 1
        assert marker not in allowed_check.text
        checks = {c["key"]: c for c in allowed_check.json()["checks"]}
        assert checks["reachable"]["ok"] is False
        assert "500" in checks["reachable"]["detail"]

        # 4. In production, ALLOW_PRIVATE_BUSINESS_API_URLS=true is ignored.
        monkeypatch.setenv("APP_ENV", "production")
        prod_put = client.put(
            "/api/v1/portal/business-api",
            headers=mm,
            json={"business_api_url": f"http://127.0.0.1:{port}"},
        )
        assert prod_put.status_code == 422, prod_put.text
    finally:
        server.shutdown()
        server.server_close()


def test_business_api_is_owner_only_and_workspace_scoped(client, mm, env):
    cross = {**mm, "X-Workspace-ID": IV}  # owner of moc-mien claiming iron-viet's workspace
    assert client.get("/api/v1/portal/business-api", headers=cross).status_code == 403
    assert (
        client.put(
            "/api/v1/portal/business-api",
            headers=cross,
            json={"business_api_url": "https://evil.invalid", "business_api_token": API_KEY},
        ).status_code
        == 403
    )
    assert client.post("/api/v1/portal/business-api/check", headers=cross).status_code == 403
    assert "evil.invalid" not in _ws_file(env, IV, "agent.yaml").read_text(encoding="utf-8")
    staff = {
        "Authorization": f"Bearer {_login(client, 'staff_mocmien')}",
        "X-Workspace-ID": MM,
    }
    assert client.get("/api/v1/portal/business-api", headers=staff).status_code == 403


# ---------------------------------------------------------------------------------------------- check & sync
def _meta_payload(workspace_id: str) -> dict:
    meta = json.loads((SAMPLE_DATA / MM / "meta.json").read_text(encoding="utf-8"))
    meta["workspace_id"] = workspace_id
    return meta


def _use_business_api(monkeypatch, handler) -> list[httpx.Request]:
    """Replace the one-shot client the check route uses with a MockTransport; record every request."""
    sent: list[httpx.Request] = []

    def recording(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return handler(request)

    def factory(url: str, *, timeout: float, token: str | None):
        client = portal_settings.BusinessApiClient(url, timeout=timeout, max_retries=0, token=token)
        # Keep the client's own httpx.Client (so X-Api-Key is set) and only swap its transport.
        client._http._transport = httpx.MockTransport(recording)
        # With HTTP(S)_PROXY set, httpx routes requests through a proxy transport in `_mounts`
        # instead of `_transport`, bypassing the mock: drop those so the mock always answers.
        client._http._mounts = {}
        return client

    monkeypatch.setattr(portal_settings, "_business_api_client", factory)
    return sent


def test_check_blocks_meta_of_another_workspace_and_keeps_saved_meta(client, mm, env, monkeypatch):
    meta_path = _ws_file(env, MM, "meta.json")
    before = meta_path.read_text(encoding="utf-8")
    client.put(
        "/api/v1/portal/business-api",
        headers=mm,
        json={"business_api_url": "https://api.mocmien.invalid", "business_api_token": API_KEY},
    )
    sent = _use_business_api(monkeypatch, lambda request: httpx.Response(200, json=_meta_payload(IV)))

    res = client.post("/api/v1/portal/business-api/check", headers=mm)
    assert res.status_code == 200, res.text
    body = res.json()
    checks = {c["key"]: c for c in body["checks"]}
    assert body["ok"] is False
    assert checks["url_configured"]["ok"] is True
    assert checks["reachable"]["ok"] is True
    assert checks["contract_valid"]["ok"] is False and IV in checks["contract_valid"]["detail"]
    assert body["checked_at"]
    # meta.json was NOT overwritten with the other tenant's description
    assert meta_path.read_text(encoding="utf-8") == before
    # the key travels in X-Api-Key, never in the URL or the response
    assert len(sent) == 1 and sent[0].url.path.endswith("/meta")
    assert sent[0].headers["X-Api-Key"] == API_KEY
    assert API_KEY not in str(sent[0].url) and API_KEY not in res.text


def test_check_reports_unreachable_api(client, mm, env, monkeypatch):
    client.put(
        "/api/v1/portal/business-api",
        headers=mm,
        json={"business_api_url": "https://api.mocmien.invalid"},
    )

    def refused(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    _use_business_api(monkeypatch, refused)
    body = client.post("/api/v1/portal/business-api/check", headers=mm).json()
    checks = {c["key"]: c for c in body["checks"]}
    assert body["ok"] is False
    assert checks["url_configured"]["ok"] is True
    assert checks["reachable"]["ok"] is False and checks["contract_valid"]["ok"] is False


def test_check_without_address_reports_not_configured(client, mm):
    body = client.post("/api/v1/portal/business-api/check", headers=mm).json()
    assert body["ok"] is False
    assert [c["key"] for c in body["checks"]] == ["url_configured", "reachable", "contract_valid"]
    assert all(c["ok"] is False for c in body["checks"])


def _serve_agent_meta(monkeypatch, meta: dict, *, meta_status: int = 200) -> None:
    """Agent-side client: /meta answers (or fails with meta_status); every other endpoint is 503 (not called here)."""

    import tools.workspace as ws_module

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/meta"):
            if meta_status != 200:
                return httpx.Response(meta_status)
            return httpx.Response(200, json=meta)
        return httpx.Response(503, json={"error": {"code": "DOWN", "message": "offline in test"}})

    monkeypatch.setattr(
        ws_module,
        "api_client_for",
        lambda workspace_id, url: portal_settings.BusinessApiClient(
            url,
            timeout=1.0,
            max_retries=0,
            token=None,
            http_client=httpx.Client(base_url=url, transport=httpx.MockTransport(handler)),
        ),
    )


def _reset_workspace_cache(monkeypatch) -> None:
    """A fresh process-like state: the agent caches /meta per workspace in tools.workspace."""
    import tools.workspace as ws_module

    monkeypatch.setattr(ws_module, "_loaded", {})
    monkeypatch.setattr(ws_module, "_fingerprints", {})


def test_check_syncs_meta_and_enables_tools_without_restart(client, mm, env, monkeypatch):
    from agents.uc03_agent.agent import UC03Agent
    from tools import workspace as ws_module
    from tools.confirmation import TurnContext
    from tools.langchain_tools import TICKET_TOOLS, build_ticket_tools, build_tools

    # Nothing synced yet: remove the sample meta.json and, for this test only, point the address at a validator
    # that does not answer yet (agent-side /meta -> 503). No business tools, only the 4 UC-04 ones: exactly what
    # load_workspace() + the UC-03 fallback produce for a workspace that is still connecting.
    meta_path = _ws_file(env, MM, "meta.json")
    assert meta_path.is_file()
    meta_path.unlink()
    monkeypatch.setenv("WORKSPACE_API_URLS", f"{MM}=https://api-mocmien.invalid")
    assert (
        client.put(
            "/api/v1/portal/business-api",
            headers=mm,
            json={"business_api_url": "https://api-mocmien.invalid", "business_api_token": API_KEY},
        ).json()["connected"]
        is True
    )
    pending = client.get("/api/v1/portal/business-api", headers=mm).json()["generic_tools"]
    assert pending and {t["reason"] for t in pending} == {"not_synced"}  # có địa chỉ, chưa đồng bộ /meta
    _reset_workspace_cache(monkeypatch)
    _serve_agent_meta(monkeypatch, _meta_payload(MM), meta_status=503)

    agent = UC03Agent(MM)  # one long-lived agent, as chat.py keeps per workspace
    ctx = TurnContext(MM, "conv-1", 1, "chào")
    assert build_tools(ctx, agent.service) == []
    assert [t.name for t in build_ticket_tools(ctx, agent.tickets)] == list(TICKET_TOOLS)
    assert MM not in ws_module._loaded  # the offline fallback is never cached

    # The owner's system answers now: "check & sync" saves its /meta as meta.json (only /meta is what we ask).
    _use_business_api(monkeypatch, lambda request: httpx.Response(200, json=_meta_payload(MM)))
    res = client.post("/api/v1/portal/business-api/check", headers=mm)
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["ok"] is True, body
    assert [c["key"] for c in body["checks"]] == ["url_configured", "reachable", "contract_valid"]
    assert all(c["ok"] for c in body["checks"])
    caps = body["capabilities"]
    assert caps["has_order"] is True and caps["has_booking"] is False
    assert caps["has_product"] is True and "list_products" in caps["enabled_tools"]  # /meta khai báo product
    assert "get_order" in caps["enabled_tools"] and "create_order" in caps["enabled_tools"]
    assert "list_available_slots" not in caps["enabled_tools"]
    assert body["api_profile"]["name"]
    by_name = {t["name"]: t for t in body["generic_tools"]}
    assert by_name["get_order"]["enabled"] and by_name["create_order"]["enabled"]
    assert not by_name["create_booking"]["enabled"] and by_name["create_booking"]["reason"] == "not_declared"
    saved = json.loads(meta_path.read_text(encoding="utf-8"))
    assert saved["workspace_id"] == MM and saved["order"]["code_example"] == "MM10001"

    # No restart: the SAME agent's next turn picks up the synced /meta (nothing listening at the saved address,
    # so meta.json answers) and binds the business tools next to the 4 ticket tools.
    _serve_agent_meta(monkeypatch, _meta_payload(MM), meta_status=503)
    reloaded = ws_module.load_workspace(MM)
    assert reloaded.meta.workspace_id == MM and reloaded.meta.order is not None
    assert agent.service.arg_models == {}  # the agent still holds the service built before the sync

    bound: list[str] = []

    class QuietLLM:
        def bind_tools(self, tools, **_):
            bound.extend(t.name for t in tools)
            return self

        def invoke(self, messages, **_):
            from langchain_core.messages import AIMessage

            return AIMessage(content="Dạ em đã kiểm tra xong ạ.")

    agent._llm = QuietLLM()
    agent.run("Tra giúp em đơn hoa, chào ạ.", session_id="conv-sync")
    assert "get_order" in bound and "create_order" in bound
    assert set(TICKET_TOOLS) <= set(bound)
    assert "get_order" in agent.service.arg_models


def test_stale_cache_is_dropped_when_the_owner_saves_new_settings(client, mm, env, monkeypatch):
    """Saving settings drops the cached Workspace; the next turn reads /meta again instead of the stale client."""
    from tools import workspace as ws_module

    _reset_workspace_cache(monkeypatch)
    monkeypatch.setenv("WORKSPACE_API_URLS", f"{MM}=https://api-mocmien.invalid")
    assert _ws_file(env, MM, "agent.yaml").is_file()
    # First turn: the live /meta answers, so the description is cached together with its config fingerprint.
    _serve_agent_meta(monkeypatch, _meta_payload(MM))
    before = ws_module.load_workspace(MM)
    assert before.meta.order is not None and ws_module.load_workspace(MM) is before
    assert MM in ws_module._fingerprints

    # Saving another key for the same address: the cached Workspace (built with the old key) is dropped.
    saved = client.put(
        "/api/v1/portal/business-api",
        headers=mm,
        json={
            "business_api_url": "https://api-mocmien.invalid",
            "business_api_token": "key-2",  # pragma: allowlist secret
        },
    )
    assert saved.status_code == 200 and saved.json()["business_api_url"] == "https://api-mocmien.invalid"
    assert MM not in ws_module._loaded and MM not in ws_module._fingerprints

    # Next turn: /meta is read again (same description here, but from the new client), then cached again.
    _serve_agent_meta(monkeypatch, _meta_payload(MM))
    after = ws_module.load_workspace(MM)
    assert after is not before and after.meta.order is not None
    assert after.api_header_signature is not None  # (URL, short key digest) travels with the Workspace
    assert ws_module.load_workspace(MM) is after  # cached while the config does not change


def test_get_business_api_reports_synced_capabilities(client, mm):
    body = client.get("/api/v1/portal/business-api", headers=mm).json()
    # The sample workspace ships a meta.json: it is shown read-only, but there is no address yet.
    assert body["connected"] is False and body["meta_synced"] is True
    assert body["capabilities"]["has_order"] is True
    assert "get_order" in body["capabilities"]["enabled_tools"]
    assert body["api_profile"]["name"]


def test_get_business_api_lists_every_generic_tool(client, mm):
    from tools.langchain_tools import UC03_TOOLS

    tools = client.get("/api/v1/portal/business-api", headers=mm).json()["generic_tools"]
    assert [t["name"] for t in tools] == [str(e) for e in UC03_TOOLS]  # một nguồn: danh sách tool của contract
    by_name = {t["name"]: t for t in tools}
    for name in ("get_order", "create_order", "list_products", "check_stock"):
        assert by_name[name]["enabled"] and by_name[name]["reason"] is None
    for name in ("get_booking", "list_available_slots", "create_booking", "reschedule_booking", "cancel_booking"):
        assert not by_name[name]["enabled"] and by_name[name]["reason"] == "not_declared"
    assert by_name["list_products"]["label"] == "Danh mục & giá sản phẩm"
    assert by_name["get_order"]["endpoint"] == "POST /get_order" and by_name["get_order"]["capability"] == "order"
    assert by_name["create_booking"]["write"] is True and by_name["get_order"]["write"] is False


def test_generic_tools_say_why_a_tool_is_off():
    from business_api.contract import BusinessMeta

    payload = _meta_payload(MM)
    del payload["stock"], payload["product"]  # tiệm chưa cài tồn kho và danh mục sản phẩm
    tools = {t.name: t for t in portal_settings._generic_tools(BusinessMeta.model_validate(payload), connected=True)}
    assert tools["get_order"].enabled and tools["create_order"].enabled
    for name, capability in (("check_stock", "stock"), ("list_products", "product")):
        assert not tools[name].enabled and tools[name].reason == "not_declared"
        assert capability in tools[name].reason_text
    assert {t.reason for t in portal_settings._generic_tools(None, connected=False)} == {"not_connected"}
    assert {t.reason for t in portal_settings._generic_tools(None, connected=True)} == {"not_synced"}


def test_every_generic_tool_has_a_portal_label():
    from tools.langchain_tools import UC03_TOOLS

    assert set(UC03_TOOLS) <= set(portal_settings.TOOL_LABELS)  # thêm tool mới thì thêm cả tên hiển thị


# ---------------------------------------------------------------------------------------------- fresh workspace
@pytest.fixture
def fresh_ws(client, env):
    """A workspace provisioned by the portal: agent.yaml, policy.yaml, brand_voice.md, widget.json, NO meta.json."""
    from services.workspace_provisioning import WorkspaceProvisioner

    asyncio.run(WorkspaceProvisioner().provision(NEW_WS, "Tiệm Nông Trà"))
    assert not _ws_file(env, NEW_WS, "meta.json").exists()
    return NEW_WS


def test_fresh_workspace_classifies_faq_and_complaint_without_failure(fresh_ws, monkeypatch):
    import tools.workspace as ws_module
    from agents.uc01_intent_extraction.schemas import Intent, LLMIntentOutput
    from agents.uc01_intent_extraction.workflow import UC01Workflow

    monkeypatch.setattr(ws_module, "_loaded", {})
    monkeypatch.setattr(ws_module, "_fingerprints", {})

    class Classifier:
        def __init__(self, primary):
            self.primary = primary

        def classify(self, message, profile, *, history=None, previous=None, errors=None):
            return LLMIntentOutput.model_validate(
                {
                    "intents": [self.primary],
                    "primary_intent": self.primary,
                    "entities": {},
                    "sentiment": "neutral",
                    "confidence": 0.9,
                }
            )

    wf = UC01Workflow(classifier=Classifier(Intent.FAQ.value))
    out = wf.classify("Giờ mở cửa thế nào ạ?", fresh_ws)
    assert out.get("result") is not None, out
    assert out["result"]["primary_intent"] == Intent.FAQ.value
    assert out["plan"][0]["route"] == "answer"  # UC-02 (RAG) answers; _failure() never ran
    assert "classification_failed" not in json.dumps(out["trace"])

    wf = UC01Workflow(classifier=Classifier(Intent.COMPLAINT.value))
    out = wf.classify("Mình muốn phản ánh thái độ nhân viên.", fresh_ws)
    assert out.get("result") is not None, out
    assert out["plan"][0]["route"] == "ticket"  # UC-04 handles it


def test_fresh_workspace_uc03_starts_with_ticket_tools(fresh_ws, monkeypatch):
    import tools.workspace as ws_module
    from agents.uc03_agent.agent import UC03Agent
    from tools.confirmation import TurnContext
    from tools.langchain_tools import TICKET_TOOLS, build_ticket_tools, build_tools
    from tools.workspace import WorkspaceUnavailable

    monkeypatch.setattr(ws_module, "_loaded", {})
    monkeypatch.setattr(ws_module, "_fingerprints", {})

    agent = UC03Agent(fresh_ws)
    assert agent.workspace.workspace_id == fresh_ws
    assert agent.workspace.meta.order is None and agent.workspace.meta.booking is None
    ctx = TurnContext(fresh_ws, "conv-1", 1, "chào")
    assert build_tools(ctx, agent.service) == []
    assert [t.name for t in build_ticket_tools(ctx, agent.tickets)] == list(TICKET_TOOLS)

    with pytest.raises(WorkspaceUnavailable):  # an id nobody registered is still refused
        UC03Agent("khong-ton-tai-abc")


def test_orchestrator_degrades_gracefully_when_meta_stays_unreadable(fresh_ws):
    from agents.orchestrator import BizCareOrchestrator
    from agents.orchestrator.graph import WORKSPACE_UNAVAILABLE_REPLY
    from tools.workspace import WorkspaceUnavailable

    def boom(_workspace_id):
        raise WorkspaceUnavailable("/meta không đọc được (mô phỏng sự cố)")

    orch = BizCareOrchestrator(
        fresh_ws,
        enable_reviewer=False,
        uc03_factory=boom,
        trace_writer=lambda ws, record: None,
    )
    out = orch._uc03(
        {
            "workspace_id": fresh_ws,
            "session_id": "conv-fresh",
            "run_id": "run-fresh",
            "intent": {"primary_intent": "complaint"},
        }
    )
    assert out["handler"] == "uc03" and out["draft"] == WORKSPACE_UNAVAILABLE_REPLY
    assert out["details"]["workspace_unavailable"] is True
    assert out["details"]["tool_calls_count"] == 0
    assert "số điện thoại" in out["draft"]
    assert any(WORKSPACE_UNAVAILABLE_REPLY in str(m.content) for m in orch.memory.load_messages("conv-fresh"))


# ---------------------------------------------------------------------------------------------- UC-08 reviewer
def test_reviewer_reads_workspace_files_and_reflects_edits(client, mm, env):
    from agents.uc08_reviewer.prompt import (
        load_workspace_brand_voice,
        load_workspace_policy,
    )

    brand_path = _ws_file(env, MM, "brand_voice.md")
    brand_path.write_text("# Xưng hô\n- Dùng `dạ`, `ạ`, gọi khách là `anh/chị`.\n", encoding="utf-8")
    assert "`anh/chị`" in load_workspace_brand_voice(MM)

    # The owner saves a new voice through the portal: UC-08 sees it on the next call, no restart.
    client.put(
        "/api/v1/portal/assistant",
        headers=mm,
        json={
            "assistant_name": "Hoa Mai",
            "greeting": "Dạ, Mộc Miên xin chào! Em là trợ lý AI của tiệm.",
            "brand_voice": "# Xưng hô\n- Dùng `quý khách`, kết thúc bằng `trân trọng`.\n",
        },
    )
    voice2 = load_workspace_brand_voice(MM)
    assert "`quý khách`" in voice2 and "`anh/chị`" not in voice2

    policy = load_workspace_policy(MM)
    assert policy["workspace_meta"]["workspace_id"] == MM
    assert policy["booking_rules"]["default"]["min_hours_ahead"] == 24

    # policy.yaml edited on disk -> the next call reads the new value (no lru_cache)
    path = _ws_file(env, MM, "policy.yaml")
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["booking_rules"]["default"]["min_hours_ahead"] = 48
    path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
    assert load_workspace_policy(MM)["booking_rules"]["default"]["min_hours_ahead"] == 48


def test_reviewer_default_voice_and_unknown_workspace(client, mm, env):
    from agents.uc08_reviewer.prompt import (
        load_workspace_brand_voice,
        load_workspace_policy,
    )
    from core.config import DEFAULT_BRAND_VOICE

    _ws_file(env, MM, "brand_voice.md").unlink()
    assert load_workspace_brand_voice(MM) == DEFAULT_BRAND_VOICE
    # An id with no folder at all (e.g. a test id) never raises and has no voice
    assert load_workspace_brand_voice("khong-ton-tai") == ""
    assert load_workspace_policy("khong-ton-tai") == {"workspace_meta": {"workspace_id": "khong-ton-tai"}}
