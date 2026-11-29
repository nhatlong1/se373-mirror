"""P3-T11 portal block: S6 assistant, S7 business, S8 widget allowlist, S9 fanpage, S10 dashboard/evals, S11 traces.

DoD checked here (the manual demo test is in docs/PORTAL_CONFIG_DEMO_SCRIPT.md):
- a config change reaches what the agent reads on the next message, no restart;
- allowlist add/remove takes effect on /chat/widget-config immediately;
- the page token never appears in an API response, in the DB file or in a request URL to Meta;
- the trace explorer of one owner refuses another workspace (403) and never serves its runs.

STRICT CONSTRAINT: No regular expressions are used in this test file.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import httpx
import pytest
import yaml
from fastapi.testclient import TestClient

import core.config as core_config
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
    monkeypatch.setenv(
        "MESSENGER_APP_SECRET", "test-app-secret"
    )  # pragma: allowlist secret
    monkeypatch.setenv(
        "MESSENGER_VERIFY_TOKEN", "test-verify-token"
    )  # pragma: allowlist secret
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://bizcare-test.example")
    monkeypatch.setattr(
        core_config, "_settings", None
    )  # rebuild Settings with the env above
    return tmp_path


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
            "password": "password123",
        },  # pragma: allowlist secret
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
    assert (
        client.get(
            "/api/v1/portal/assistant", headers={"X-Workspace-ID": MM}
        ).status_code
        == 401
    )
    staff = {
        "Authorization": f"Bearer {_login(client, 'staff_mocmien')}",
        "X-Workspace-ID": MM,
    }
    assert client.get("/api/v1/portal/assistant", headers=staff).status_code == 403
    cross = {**mm, "X-Workspace-ID": IV}
    for path in (
        "assistant",
        "business",
        "widget",
        "fanpage",
        "dashboard",
        "traces",
        "evals",
    ):
        assert (
            client.get(f"/api/v1/portal/{path}", headers=cross).status_code == 403
        ), path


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
    data["greeting"] = (
        "Dạ, Mộc Miên xin chào anh/chị ạ! Em có thể hỗ trợ gì cho mình ạ?"
    )
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    res = client.get("/api/v1/portal/assistant", headers=mm)
    assert res.status_code == 200 and res.json()["greeting_has_ai_notice"] is False


def test_assistant_change_reaches_the_agent_without_restart(client, mm, env):
    from agents.uc02_faq.agent import FaqAgent
    from core.config import load_agent_config, load_brand_voice

    faq = FaqAgent(
        MM, retriever=object(), business_name="Mộc Miên"
    )  # one instance, as the app keeps
    before = faq.brand_voice
    voice = (
        "- Luôn xưng 'Mộc Miên', gọi khách là 'quý khách', kết thúc bằng 'trân trọng'."
    )
    res = client.put(
        "/api/v1/portal/assistant",
        headers=mm,
        json={
            "assistant_name": "Hoa Mai",
            "greeting": "Dạ, Mộc Miên xin chào quý khách! Em là Hoa Mai, trợ lý AI của tiệm.",
            "brand_voice": voice,
            "staff_hours": "08:00-20:00",
        },
    )
    assert res.status_code == 200, res.text
    assert res.json()["assistant_name"] == "Hoa Mai"

    # What UC-02 / UC-03 put in the <brand_voice> block of the next prompt
    assert voice in load_brand_voice(MM) and "Hoa Mai" in load_brand_voice(MM)
    assert faq.brand_voice != before and voice in faq.brand_voice
    assert str(load_agent_config(MM).staff_hours) == "08:00-20:00"
    # Comments of agent.yaml are kept
    assert "# Điểm cosine tối thiểu" in _ws_file(env, MM, "agent.yaml").read_text(
        encoding="utf-8"
    )
    # The widget shows the new greeting (public profile on widget-config)
    key = json.loads(_ws_file(env, MM, "widget.json").read_text(encoding="utf-8"))[
        "public_key"
    ]
    cfg = client.get(
        "/api/v1/chat/widget-config",
        params={"workspace_id": MM, "public_key": key, "domain": "localhost"},
    )
    assert cfg.status_code == 200
    assert cfg.json()["profile"]["greeting"].endswith("trợ lý AI của tiệm.")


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
    prompt = build_uc03_system_prompt(
        meta, today="2026-11-28", brand_voice=load_brand_voice(MM)
    )
    assert "biểu tượng 🌸" in prompt and "Hoa Mai" in prompt


def _ws_file_meta(ws: str) -> str:
    return (SAMPLE_DATA / ws / "meta.json").read_text(encoding="utf-8")


# ---------------------------------------------------------------------------------------------- S7
def test_business_thresholds_apply_to_agent_config(client, mm, env):
    from core.config import load_agent_config, load_policy

    cur = client.get("/api/v1/portal/business", headers=mm).json()
    assert cur["api_profile"]["name"] == "Mộc Miên Florist"
    body = {
        "brand_name": "Mộc Miên Florist",
        "hotline": "0292 3 868 186",
        "zalo": "0939 868 186",
        "kb_relevance_threshold": 0.72,
        "profile_retention_days": 45,
        "approval_thresholds": [
            {"request_type": "refund", "auto_approve_max_vnd": 300000}
        ],
    }
    res = client.put("/api/v1/portal/business", headers=mm, json=body)
    assert res.status_code == 200, res.text
    cfg = load_agent_config(MM)
    assert cfg.kb_relevance_threshold == 0.72 and cfg.profile_retention_days == 45
    assert load_policy(MM)["request_rules"]["refund"]["auto_approve_max_vnd"] == 300000
    assert (
        load_policy(MM)["request_rules"]["discount"]["auto_approve_max_vnd"] == 100000
    )  # untouched

    bad = client.put(
        "/api/v1/portal/business", headers=mm, json={**body, "hotline": "gọi em nha"}
    )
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
    assert (
        FaqAgent(MM, retriever=object(), relevance_threshold=0.3).relevance_threshold
        == 0.3
    )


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

    client.put(
        "/api/v1/portal/widget", headers=mm, json={"allowed_domains": ["localhost"]}
    )
    assert _widget_ok(client, key, "shop-moi.vn") == 403

    for bad in ("*.shop.vn", "shop vn", "-shop.vn"):
        assert (
            client.put(
                "/api/v1/portal/widget", headers=mm, json={"allowed_domains": [bad]}
            ).status_code
            == 422
        )


def test_rotating_public_key_disables_old_embed(client, mm):
    old = client.get("/api/v1/portal/widget", headers=mm).json()["public_key"]
    new = client.post("/api/v1/portal/widget/rotate-key", headers=mm).json()[
        "public_key"
    ]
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
    widget = json.loads(
        _ws_file(env, "tiem-hoa-lan", "widget.json").read_text(encoding="utf-8")
    )
    assert widget["public_key"].startswith("pk_live_tiem_hoa_lan_")
    assert (
        "trợ lý AI" in widget["greeting"]
    )  # "Chào bạn!" has no AI notice, so the default is used
    # Empty allowlist: the widget is refused until the owner adds a domain (was a 500 before P3-T11)
    assert (
        client.get(
            "/api/v1/chat/widget-config",
            params={
                "workspace_id": "tiem-hoa-lan",
                "public_key": widget["public_key"],
                "domain": "localhost",
            },
        ).status_code
        == 403
    )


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
            return httpx.Response(
                400, json={"error": {"message": "Invalid OAuth access token"}}
            )
        path = request.url.path
        if path.endswith("/me"):
            return httpx.Response(
                200, json={"id": self.page_id, "name": "Mộc Miên Test Page"}
            )
        if path.endswith("/subscribed_apps") and request.method == "POST":
            self.subscribed = True
            return httpx.Response(200, json={"success": True})
        if path.endswith("/subscribed_apps"):
            data = (
                [{"id": "1", "name": "BizCare Dev", "subscribed_fields": ["messages"]}]
                if self.subscribed
                else []
            )
            return httpx.Response(200, json={"data": data})
        return httpx.Response(404, json={"error": {"message": "unknown"}})


def _use_graph(monkeypatch, graph: FakeGraph) -> None:
    monkeypatch.setattr(
        fanpage,
        "_make_client",
        lambda: httpx.Client(
            base_url="https://graph.test/v24.0", transport=httpx.MockTransport(graph)
        ),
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
    assert (
        client.put(
            "/api/v1/portal/fanpage", headers=mm, json={"page_id": "999888777666"}
        ).status_code
        == 400
    )


def test_same_page_cannot_be_connected_to_two_workspaces(client, mm, iv):
    body = {"page_id": PAGE_ID, "page_access_token": PAGE_TOKEN}
    assert (
        client.put("/api/v1/portal/fanpage", headers=mm, json=body).status_code == 200
    )
    assert (
        client.put("/api/v1/portal/fanpage", headers=iv, json=body).status_code == 400
    )


def test_connection_check_turns_green_after_webhook_and_subscription(
    client, mm, monkeypatch
):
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
    assert (
        res["ok"] is False
        and page_check["ok"] is False
        and "555" in page_check["detail"]
    )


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
                "retrieval": {
                    "documents": [
                        {"doc_id": "faq.md", "version": 3, "title": "FAQ", "score": 0.8}
                    ]
                },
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
    assert (
        next(r for r in res["runs"] if r["run_id"] == "run-mm-2")["status"]
        == "pending_review"
    )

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
    rag = client.get("/api/v1/portal/traces/run-mm-2", headers=mm).json()["retrieval"][
        "documents"
    ][0]
    assert rag["doc_id"] == "faq.md" and rag["version"] == 3

    filtered = client.get(
        "/api/v1/portal/traces", headers=mm, params={"use_case": "UC-02"}
    ).json()
    assert [r["run_id"] for r in filtered["runs"]] == ["run-mm-2"]


def test_trace_of_another_workspace_is_refused(client, mm, iv, env):
    _write_traces(env)
    # Other workspace in the header: 403 (owner of moc-mien is not a member of iron-viet)
    assert (
        client.get(
            "/api/v1/portal/traces", headers={**mm, "X-Workspace-ID": IV}
        ).status_code
        == 403
    )
    assert (
        client.get(
            "/api/v1/portal/traces/run-iv-secret", headers={**mm, "X-Workspace-ID": IV}
        ).status_code
        == 403
    )
    # Own workspace in the header but another workspace's run id: not found, nothing leaked
    res = client.get("/api/v1/portal/traces/run-iv-secret", headers=mm)
    assert res.status_code == 404 and "s-x" not in res.text
    # The right owner sees it
    assert (
        client.get("/api/v1/portal/traces/run-iv-secret", headers=iv).status_code == 200
    )


def test_dashboard_counts_runs_tickets_and_costs(client, mm, env):
    _write_traces(env)
    res = client.get("/api/v1/portal/dashboard", headers=mm, params={"days": 90}).json()
    # Fixture timestamps are in 2099 (always "recent"), so they are counted in the window
    assert res["totals"]["runs"] == 2 and res["totals"]["conversations"] == 2
    assert res["by_use_case"]["UC-04"] == 1 and res["uc08_verdicts"] == {"approve": 1}
    assert res["totals"]["pending_reviews"] == 1
    assert len(res["series"]) == 90


def test_eval_dashboard_reads_runner_output(client, mm, env):
    out = env / "evals" / "baseline" / "20261128_100000"
    out.mkdir(parents=True)
    (out / "results.json").write_text(
        json.dumps(
            {
                "meta": {
                    "tag": "baseline",
                    "mode": "offline",
                    "started_at": "2026-11-28T10:00:00+07:00",
                    "model": None,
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
                        "cases": [{"secret": "case data"}],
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
    runs = client.get("/api/v1/portal/evals", headers=mm).json()["runs"]
    assert (
        runs[0]["tag"] == "baseline"
        and runs[0]["passed"] == 1
        and runs[0]["not_measured"] == 1
    )
    detail = client.get(
        "/api/v1/portal/evals/baseline/20261128_100000", headers=mm
    ).json()
    assert detail["suites"][0]["checks"][0]["value"] == 0.95
    assert "case data" not in json.dumps(detail)  # aggregates only
    assert (
        client.get("/api/v1/portal/evals/..%2F..%2Fetc/x", headers=mm).status_code
        == 404
    )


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
    assert (
        out.count("profile_retention_days") == 1
        and "# profile_retention_days" not in out
    )
    assert (
        "# staff_hours" in out and "# Giờ nhân viên CSKH" in out
    )  # turned off, comments kept
    WorkspaceAgentFile.model_validate(data)
