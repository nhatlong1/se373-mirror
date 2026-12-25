"""Config is the single source of truth: change a value in .env / agent.yaml and the agent behaves differently.

Covers the DoD of the config audit task:
- BizCare defaults (5s / 2 retries / 6 tool calls / 2 repair rounds / 30 days) declared once in core/config.py;
- overriding the retrieval threshold, retries, timeout, tool-call limit, repair rounds, compaction threshold and
  retention changes behaviour (no code change);
- invalid config fails at startup; secrets in a workspace file must be sealed;
- brand voice / staff hours reach the prompts from the workspace files;
- no hardcoded value left in backend/src (scripts/check_hardcoded_config.py).
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import httpx
import pytest
from langchain_core.messages import AIMessage

from agents.uc02_faq.agent import FaqAgent
from agents.uc03_agent.agent import UC03Agent
from agents.uc03_agent.prompt import build_uc03_system_prompt
from business_api.contract import BusinessMeta
from core import config
from core.config import ConfigError, load_agent_config, validate_config_on_startup
from core.llm import build_chat_model
from memory.compaction import should_compact
from memory.customer_profile import get_workspace_profile_retention_days
from security.sealed import seal
from tools.api_client import BusinessApiClient
from tools.workspace import api_client_for

REPO_ROOT = Path(__file__).resolve().parents[2]
WS = "moc-mien-florist"
KNOBS = (
    "LLM_TIMEOUT_SECONDS",
    "LLM_MAX_RETRIES",
    "TOOL_TIMEOUT_SECONDS",
    "TOOL_MAX_RETRIES",
    "MAX_TOOL_CALLS",
    "MAX_REPAIR_ROUNDS",
    "KB_RELEVANCE_THRESHOLD",
    "COMPACTION_TURN_THRESHOLD",
    "COMPACTION_MESSAGE_THRESHOLD",
    "CUSTOMER_PROFILE_RETENTION_DAYS",
    "STAFF_HOURS",
)


@pytest.fixture(autouse=True)
def clean_knobs(monkeypatch):
    """Start every test from the BizCare defaults, whatever the developer's .env says."""
    for name in KNOBS:
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def ws_dir(monkeypatch, tmp_path):
    """An empty WORKSPACE_CONFIG_DIR; write(<ws>, <file>, <text>) adds a workspace file."""
    monkeypatch.setenv("WORKSPACE_CONFIG_DIR", str(tmp_path))

    def write(workspace_id: str, name: str, text: str) -> Path:
        path = tmp_path / workspace_id / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    return write


# ------------------------------------------------------------------------------------------- defaults
def test_bizcare_defaults_are_declared_once_in_core_config():
    cfg = load_agent_config()
    assert (cfg.llm_timeout_seconds, cfg.llm_max_retries) == (120.0, 2)
    assert (cfg.tool_timeout_seconds, cfg.tool_max_retries, cfg.max_tool_calls) == (
        5.0,
        2,
        6,
    )
    assert (cfg.max_repair_rounds, cfg.profile_retention_days) == (2, 30)
    assert cfg.kb_relevance_threshold == load_agent_config().kb_relevance_threshold


# ---------------------------------------------------------------------------- LLM timeout / retries
def test_build_chat_model_and_agent_factories_set_timeout_and_bounded_retries(monkeypatch):
    from agents.uc01_intent_extraction.classifier import IntentClassifier
    from agents.uc02_faq.agent import _default_llm
    from agents.uc08_reviewer.agent import make_reviewer_llm

    calls: list[dict] = []

    class FakeChatOpenAI:
        def __init__(self, **kwargs):
            calls.append(kwargs)

        def with_structured_output(self, schema):
            return MagicMock()

    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setitem(sys.modules, "langchain_openai", SimpleNamespace(ChatOpenAI=FakeChatOpenAI))

    build_chat_model()
    _default_llm()
    IntentClassifier()
    _ = UC03Agent(
        workspace_id=WS,
        service=MagicMock(),
        memory_manager=MagicMock(),
        ticket_service=MagicMock(),
        profile_store=MagicMock(),
    ).llm
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")  # pragma: allowlist secret
    make_reviewer_llm()

    assert len(calls) == 5
    for kwargs in calls:
        assert "timeout" in kwargs and kwargs["timeout"] == 120.0
        assert "max_retries" in kwargs and kwargs["max_retries"] == 2
        assert 1 <= kwargs["max_retries"] <= 3


def _stub_chat_openai(monkeypatch: pytest.MonkeyPatch) -> dict[str, object]:
    captured: dict[str, object] = {}

    class FakeChatOpenAI:
        def __init__(self, **kwargs):
            captured.clear()
            captured.update(kwargs)

    monkeypatch.setitem(sys.modules, "langchain_openai", SimpleNamespace(ChatOpenAI=FakeChatOpenAI))
    return captured


def test_build_chat_model_follows_llm_timeout_and_retry_overrides(monkeypatch):
    captured = _stub_chat_openai(monkeypatch)
    monkeypatch.setenv("LLM_TIMEOUT_SECONDS", "45.5")
    monkeypatch.setenv("LLM_MAX_RETRIES", "3")
    build_chat_model()
    assert captured["timeout"] == 45.5
    assert captured["max_retries"] == 3

    monkeypatch.setenv("LLM_MAX_RETRIES", "1")
    build_chat_model()
    assert captured["max_retries"] == 1


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("LLM_TIMEOUT_SECONDS", "0"),
        ("LLM_TIMEOUT_SECONDS", "-5"),
        ("LLM_TIMEOUT_SECONDS", "not-a-num"),
        ("LLM_TIMEOUT_SECONDS", "nan"),
        ("LLM_TIMEOUT_SECONDS", "inf"),
        ("LLM_MAX_RETRIES", "0"),
        ("LLM_MAX_RETRIES", "-1"),
        ("LLM_MAX_RETRIES", "4"),
        ("LLM_MAX_RETRIES", "1.5"),
        ("LLM_MAX_RETRIES", "abc"),
    ],
)
def test_invalid_llm_timeout_and_retries_raise_value_error_before_model_init(monkeypatch, name, value):
    class RejectingChatOpenAI:
        def __init__(self, **kwargs):
            raise AssertionError("ChatOpenAI must not be initialized on invalid config")

    monkeypatch.setitem(
        sys.modules,
        "langchain_openai",
        SimpleNamespace(ChatOpenAI=RejectingChatOpenAI),
    )
    monkeypatch.setenv(name, value)
    assert issubclass(ConfigError, ValueError)
    with pytest.raises(ConfigError):
        build_chat_model()


@pytest.mark.parametrize("blank", ["", "   "])
def test_empty_llm_timeout_and_retries_fall_back_to_defaults(monkeypatch, blank):
    captured = _stub_chat_openai(monkeypatch)
    monkeypatch.setenv("LLM_TIMEOUT_SECONDS", blank)
    monkeypatch.setenv("LLM_MAX_RETRIES", blank)

    cfg = load_agent_config()
    assert (cfg.llm_timeout_seconds, cfg.llm_max_retries) == (120.0, 2)

    build_chat_model()
    assert captured["timeout"] == 120.0
    assert captured["max_retries"] == 2


# ------------------------------------------------------------------------------------- retries / timeout
def _always_503():
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(503)

    return httpx.Client(base_url="http://mock", transport=httpx.MockTransport(handler)), calls


@pytest.mark.parametrize(("retries", "expected_calls"), [(None, 3), ("0", 1), ("4", 5)])
def test_retry_count_follows_config(monkeypatch, retries, expected_calls):
    if retries is not None:
        monkeypatch.setenv("TOOL_MAX_RETRIES", retries)
    http, calls = _always_503()
    client = BusinessApiClient("http://mock", http_client=http, sleep=lambda _: None)
    resp = client.get("/meta")
    assert not resp.ok and resp.attempts == expected_calls
    assert len(calls) == expected_calls


def test_timeout_follows_config(monkeypatch):
    assert BusinessApiClient("http://mock").timeout == 5.0
    monkeypatch.setenv("TOOL_TIMEOUT_SECONDS", "1.5")
    client = BusinessApiClient("http://mock")
    assert client.timeout == 1.5 and client._http.timeout == httpx.Timeout(1.5)


def test_workspace_client_uses_config_limits_and_sealed_token(monkeypatch, ws_dir):
    monkeypatch.setenv("TOOL_MAX_RETRIES", "1")
    ws_dir(WS, "agent.yaml", f"business_api_token: sealed:{seal('tok-123')}\n")
    client = api_client_for(WS, "http://mock")
    assert client.max_retries == 1
    assert client._http.headers["X-Api-Key"] == "tok-123"


# ------------------------------------------------------------------------------ retrieval threshold
class ThresholdRetriever:
    """Fake retriever that records the threshold it receives; nothing passes it."""

    def __init__(self):
        self.thresholds: list[float] = []

    def query(self, *, workspace_id, query_text, top_k, relevance_threshold, **_):
        from services.knowledge.schemas import KnowledgeQueryResult, QueryStatus

        self.thresholds.append(relevance_threshold)
        return KnowledgeQueryResult(
            workspace_id=workspace_id,
            status=QueryStatus.INSUFFICIENT_KNOWLEDGE,
            relevance_threshold=relevance_threshold,
            chunks=[],
        )


class _OneShotSearchLLM:
    def __init__(self) -> None:
        self._step = 0

    def bind_tools(self, tools):
        return self

    def invoke(self, messages):
        if self._step == 0:
            self._step += 1
            return AIMessage(
                content="",
                tool_calls=[{"name": "search_kb", "args": {"query": "giờ mở cửa"}, "id": "c1"}],
            )
        return AIMessage(content="", tool_calls=[])


def _faq(retriever) -> FaqAgent:
    return FaqAgent(WS, None, _OneShotSearchLLM(), retriever=retriever, business_name="Demo")


def test_retrieval_threshold_comes_from_workspace_agent_yaml(ws_dir):
    retriever = ThresholdRetriever()
    assert _faq(retriever).relevance_threshold == load_agent_config().kb_relevance_threshold

    ws_dir(WS, "agent.yaml", "kb_relevance_threshold: 0.9\n")
    agent = _faq(retriever)
    assert agent.relevance_threshold == 0.9
    out = agent.answer("Giờ mở cửa?", [])
    assert retriever.thresholds[-1] == 0.9  # the owner's threshold reached the retriever
    assert out["no_info"] is True and out["reason"] == "below_threshold"


def test_env_threshold_applies_when_workspace_sets_none(monkeypatch, ws_dir):
    monkeypatch.setenv("KB_RELEVANCE_THRESHOLD", "0.8")
    assert _faq(ThresholdRetriever()).relevance_threshold == 0.8
    ws_dir(WS, "agent.yaml", "kb_relevance_threshold: 0.3\n")  # workspace beats .env
    assert _faq(ThresholdRetriever()).relevance_threshold == 0.3


def test_uc02_repair_rounds_follow_config(monkeypatch):
    assert _faq(ThresholdRetriever()).max_attempts == 3  # 1 draft + 2 repairs
    monkeypatch.setenv("MAX_REPAIR_ROUNDS", "0")
    assert _faq(ThresholdRetriever()).max_attempts == 1


# ---------------------------------------------------------------------------------- UC-01 repairs
class AlwaysInvalidClassifier:
    """Every classification fails validation, so the workflow repairs until the configured limit."""

    def __init__(self):
        self.calls = 0

    def classify(self, message, profile, **_):
        from agents.uc01_intent_extraction.classifier import ClassificationFailure

        self.calls += 1
        raise ClassificationFailure("bad")


@pytest.mark.parametrize(("rounds", "expected_calls"), [(None, 3), ("1", 2), ("0", 1)])
def test_uc01_repair_rounds_follow_config(monkeypatch, rounds, expected_calls):
    from agents.uc01_intent_extraction.tenant import TenantProfile
    from agents.uc01_intent_extraction.workflow import UC01Workflow

    if rounds is not None:
        monkeypatch.setenv("MAX_REPAIR_ROUNDS", rounds)
    profile = TenantProfile.from_meta(BusinessMeta(workspace_id="demo", name="Demo", industry="test"))
    clf = AlwaysInvalidClassifier()
    wf = UC01Workflow(
        classifier=clf,
        lookup=MagicMock(),
        profile_loader=lambda ws: profile,
        ticket_creator=lambda *a, **k: {
            "ok": True,
            "ticket_id": "TK0001",
            "status": "done",
        },
    )
    res = wf.invoke("không hiểu gì hết, sđt 0901234567", "demo")
    assert clf.calls == expected_calls  # 1 lần đầu + MAX_REPAIR_ROUNDS lần tự sửa
    assert res["route"] == "ticket"


# ----------------------------------------------------------------------------- UC-03 tool-call limit
def _looping_llm():
    """An LLM that asks for a tool on every turn."""
    llm, bound = MagicMock(), MagicMock()
    llm.bind_tools.return_value = bound
    bound.invoke.side_effect = lambda *a, **k: AIMessage(
        content="",
        tool_calls=[{"name": "check_stock", "args": {"query": "hoa"}, "id": "c"}],
    )
    return llm


@pytest.mark.parametrize(("limit", "expected"), [(None, 6), ("2", 2)])
def test_uc03_tool_call_limit_follows_config(monkeypatch, limit, expected):
    if limit is not None:
        monkeypatch.setenv("MAX_TOOL_CALLS", limit)
    agent = UC03Agent(workspace_id=WS, llm=_looping_llm())
    assert agent.max_tool_calls == expected
    assert agent.run("còn hoa không", session_id=f"cfg-{expected}")["tool_calls_count"] == expected


# ------------------------------------------------------------------------ compaction / retention
def test_compaction_threshold_per_workspace(monkeypatch, ws_dir):
    assert not should_compact(WS, turn_count=5, message_count=10)
    ws_dir(WS, "agent.yaml", "compaction_turn_threshold: 4\n")
    assert should_compact(WS, turn_count=5, message_count=10)
    assert not should_compact("iron-viet-fitness", turn_count=5, message_count=10)


def test_retention_per_workspace(monkeypatch, ws_dir):
    assert get_workspace_profile_retention_days(WS) == 30
    monkeypatch.setenv("CUSTOMER_PROFILE_RETENTION_DAYS", "45")
    ws_dir("iron-viet-fitness", "agent.yaml", "profile_retention_days: 90\n")
    assert get_workspace_profile_retention_days("iron-viet-fitness") == 90
    assert get_workspace_profile_retention_days(WS) == 45


# ------------------------------------------------------------------------------------- validation
@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("LLM_TIMEOUT_SECONDS", "0"),
        ("LLM_TIMEOUT_SECONDS", "-5"),
        ("LLM_TIMEOUT_SECONDS", "abc"),
        ("LLM_MAX_RETRIES", "0"),
        ("LLM_MAX_RETRIES", "4"),
        ("LLM_MAX_RETRIES", "abc"),
        ("TOOL_TIMEOUT_SECONDS", "abc"),
        ("TOOL_TIMEOUT_SECONDS", "0"),
        ("TOOL_MAX_RETRIES", "-1"),
        ("MAX_TOOL_CALLS", "0"),
        ("MAX_REPAIR_ROUNDS", "9"),
        ("KB_RELEVANCE_THRESHOLD", "1.5"),
        ("COMPACTION_TURN_THRESHOLD", "0"),
        ("COMPACTION_MESSAGE_THRESHOLD", "1"),
        ("CUSTOMER_PROFILE_RETENTION_DAYS", "365"),
        ("STAFF_HOURS", "21:00-08:00"),
        ("PII_TRACER_TIMEOUT", "0"),
        ("DEMO_ANCHOR_DATE", "19/10/2026"),
    ],
)
def test_invalid_env_fails_at_startup(monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    with pytest.raises(ConfigError):
        validate_config_on_startup()


@pytest.mark.parametrize(
    "text",
    [
        "kb_relevance_threshold: 2\n",
        "profile_retention_days: 120\n",
        "unknown_key: 1\n",
        "staff_hours: 8h-21h\n",
        "business_api_token: plain-text-token\n",  # pragma: allowlist secret
        "max_tool_calls: 50\n",  # a business cannot raise the platform tool-call limit
    ],
)
def test_invalid_workspace_file_fails_at_startup(ws_dir, text):
    ws_dir(WS, "agent.yaml", text)
    with pytest.raises(ConfigError):
        validate_config_on_startup()


def test_repo_workspace_config_is_valid():
    """The agent.yaml / policy.yaml files committed for the sample businesses pass validation."""
    configs = validate_config_on_startup()
    by_ws = {c.workspace_id: c for c in configs}
    assert {WS, "iron-viet-fitness"} <= set(by_ws)
    assert all(c.staff_hours is not None for ws, c in by_ws.items() if ws)


def test_secrets_never_appear_in_repr(monkeypatch, ws_dir):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-should-not-leak")  # pragma: allowlist secret
    ws_dir(WS, "agent.yaml", f"business_api_token: sealed:{seal('tok-secret')}\n")
    text = repr(load_agent_config(WS)) + str(load_agent_config(WS))
    assert "sk-should-not-leak" not in text and "tok-secret" not in text
    assert "test-mock-qdrant-key" not in repr(config.get_settings())


def test_workspace_id_cannot_escape_config_dir():
    with pytest.raises(ConfigError):
        load_agent_config("../secrets")


# ----------------------------------------------------------------------- brand voice / staff hours
def test_brand_voice_and_staff_hours_reach_the_prompts(ws_dir):
    ws_dir(WS, "brand_voice.md", "Xưng 'mình', gọi khách là 'bạn'.")
    ws_dir(WS, "agent.yaml", "staff_hours: '09:00-17:30'\n")
    cfg = load_agent_config(WS)
    meta = BusinessMeta(workspace_id=WS, name="Demo", industry="test")
    prompt = build_uc03_system_prompt(
        meta,
        today="2026-11-17",
        brand_voice=config.load_brand_voice(WS),
        staff_hours=cfg.staff_hours,
    )
    assert "Xưng 'mình'" in prompt and "09:00-17:30" in prompt

    llm = MagicMock()
    agent = FaqAgent(WS, None, llm, retriever=ThresholdRetriever(), business_name="Demo")
    assert agent.brand_voice == "Xưng 'mình', gọi khách là 'bạn'."


def test_missing_brand_voice_falls_back_to_platform_default(ws_dir):
    assert config.load_brand_voice(WS) == config.DEFAULT_BRAND_VOICE
    assert config.load_policy(WS) == {}


# ------------------------------------------------------------------------------ hardcode / skills check
def _load_script(name: str):
    path = REPO_ROOT / "backend" / "scripts" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def test_no_hardcoded_values_left_in_backend_src():
    findings = _load_script("check_hardcoded_config").run()
    assert findings == [], "\n".join(map(str, findings))


def test_hardcode_check_catches_each_rule(tmp_path):
    checker = _load_script("check_hardcoded_config")
    bad = tmp_path / "bad.py"
    bad.write_text(
        "ws = 'moc-mien-florist'\nURL = 'http://127.0.0.1:8001'\nMODEL = 'gpt-4o-mini'\n",
        encoding="utf-8",
    )
    rules = sorted(f.rule for f in checker.check_file(bad, checker.business_terms(), root=tmp_path))
    assert rules == ["model", "url", "workspace"]


def test_skills_pass_contract_and_business_data_check():
    problems = _load_script("check_skills").run()
    assert problems == [], "\n".join(problems)


@pytest.mark.parametrize("script_name", ["check_hardcoded_config", "check_skills"])
def test_audit_scripts_fail_closed_on_missing_or_empty_metadata(script_name, tmp_path, monkeypatch, capsys):
    checker = _load_script(script_name)

    missing_dir = tmp_path / "does-not-exist"
    with pytest.raises(RuntimeError, match=str(missing_dir).replace("\\", "\\\\")):
        checker.business_terms(missing_dir)

    empty_dir = tmp_path / "empty-data"
    empty_dir.mkdir()
    with pytest.raises(RuntimeError, match=str(empty_dir).replace("\\", "\\\\")):
        checker.business_terms(empty_dir)

    short_dir = tmp_path / "no-terms"
    (short_dir / "ab").mkdir(parents=True)
    (short_dir / "ab" / "meta.json").write_text("{}", encoding="utf-8")
    with pytest.raises(RuntimeError, match=str(short_dir).replace("\\", "\\\\")):
        checker.business_terms(short_dir)

    with pytest.raises(RuntimeError):
        checker.run(data_dir=empty_dir)

    monkeypatch.setattr(checker, "BUSINESS_DATA", empty_dir)
    exit_code = checker.main()
    captured = capsys.readouterr()
    assert exit_code == 1
    assert str(empty_dir) in captured.err


def _make_skill_script(tmp_path, code: str):
    skill_dir = tmp_path / "demo-skill"
    scripts_dir = skill_dir / "scripts"
    scripts_dir.mkdir(parents=True, exist_ok=True)
    (scripts_dir / "helper.py").write_text(code, encoding="utf-8")
    return skill_dir


@pytest.mark.parametrize(
    ("label", "code"),
    [
        ("builtins.open", "import builtins\nbuiltins.open('/etc/passwd')\n"),
        ("io.open", "import io\nio.open('/etc/passwd')\n"),
        ("sys.modules", "import sys\nx = sys.modules['os']\n"),
        ("sqlite3.connect", "import sqlite3\nsqlite3.connect(':memory:')\n"),
        ("asyncio", "import asyncio\nasyncio.run(None)\n"),
        ("builtins.getattr", "import builtins\nbuiltins.getattr(object, '__subclasses__')\n"),
        ("sys alias", "import sys as s\nx = s.modules['os']\n"),
        ("sys rebind", "import sys\ns = sys\nx = s.modules['os']\n"),
        ("from sys import modules", "from sys import modules\n"),
        ("from sys wildcard", "from sys import *\n"),
        ("relative import", "from . import other\n"),
        ("wildcard import", "from json import *\n"),
        ("attribute open call", "def f(obj):\n    return obj.open('/etc/passwd')\n"),
        ("attribute getattr call", "def f(obj):\n    return obj.getattr(obj, 'x')\n"),
        ("attribute compile call", "def f(obj):\n    return obj.compile('1', '<x>', 'exec')\n"),
        ("reassigned re.compile", "import re\nre = object()\nre.compile('1')\n"),
        ("setattr call", "def f(obj):\n    setattr(obj, 'x', 1)\n"),
        ("delattr call", "def f(obj):\n    delattr(obj, 'x')\n"),
        ("locals call", "def f():\n    return locals()\n"),
        ("vars call", "def f():\n    return vars()\n"),
        ("dunder __subclasses__", "x = ().__class__.__base__.__subclasses__()\n"),
        ("dunder __globals__", "def f():\n    return f.__globals__\n"),
        ("dunder __builtins__ attr", "def f(obj):\n    return obj.__builtins__\n"),
        ("dunder __builtins__ name", "x = __builtins__['open']\n"),
        ("dunder __import__", "def f(obj):\n    return obj.__import__('os')\n"),
        ("dunder __loader__", "def f(obj):\n    return obj.__loader__\n"),
        ("dunder __spec__", "def f(obj):\n    return obj.__spec__\n"),
        ("dunder __code__", "def f():\n    return f.__code__\n"),
        ("syntax error", "def broken(:\n    pass\n"),
    ],
)
def test_check_skills_rejects_script_bypasses_and_syntax_errors(tmp_path, label, code):
    checker = _load_script("check_skills")
    skill_dir = _make_skill_script(tmp_path, code)
    problems = checker.check_scripts(skill_dir)
    assert problems, f"Expected check_scripts() to reject {label!r}"


def test_check_skills_allows_pure_helpers_and_existing_skill_scripts(tmp_path):
    checker = _load_script("check_skills")
    safe_skill = _make_skill_script(
        tmp_path,
        "from __future__ import annotations\n"
        "import argparse\n"
        "import json\n"
        "import re\n"
        "import sys\n"
        "from sys import argv, exit\n"
        "if hasattr(sys.stdout, 'reconfigure'):\n"
        "    sys.stdout.reconfigure(encoding='utf-8')\n"
        "assert isinstance(argv, list)\n"
        "exit(0)\n",
    )
    assert checker.check_scripts(safe_skill) == []

    for skill_name in ("intent-extraction", "order-lookup", "reply-review", "ticket-triage"):
        skill_dir = REPO_ROOT / "skills" / skill_name
        assert checker.check_scripts(skill_dir) == [], f"Existing skill {skill_name} should pass check_scripts()"


def test_empty_primary_env_falls_back_to_secondary_env(monkeypatch):
    monkeypatch.setenv("OPENAI_MODEL", "")
    monkeypatch.setenv("MODEL_ID", "gpt-4.1-mini")
    monkeypatch.setenv("OPENAI_BASE_URL", "")
    monkeypatch.setenv("OPENAI_API_BASE", "http://fallback:11434/v1")

    cfg = load_agent_config()

    assert cfg.llm_model == "gpt-4.1-mini"
    assert cfg.llm_base_url == "http://fallback:11434/v1"


@pytest.mark.parametrize("blank", ["", "   "])
def test_empty_optional_agent_env_vars_fall_back_to_defaults(monkeypatch, blank):
    optional_keys = (
        "LLM_TIMEOUT_SECONDS",
        "LLM_MAX_RETRIES",
        "TOOL_TIMEOUT_SECONDS",
        "TOOL_MAX_RETRIES",
        "MAX_TOOL_CALLS",
        "MAX_REPAIR_ROUNDS",
        "KB_RELEVANCE_THRESHOLD",
        "COMPACTION_TURN_THRESHOLD",
        "COMPACTION_MESSAGE_THRESHOLD",
        "CUSTOMER_PROFILE_RETENTION_DAYS",
        "STAFF_HOURS",
        "PII_TRACER_URL",
        "PII_TRACER_TIMEOUT",
        "LANGFUSE_ENABLED",
        "LANGFUSE_PUBLIC_KEY",
        "LANGFUSE_SECRET_KEY",
        "LANGFUSE_HOST",
        "UC02_MODEL",
    )
    for key in optional_keys:
        monkeypatch.setenv(key, blank)

    # Legacy LangSmith env vars must be ignored cleanly (AgentConfig uses extra="forbid")
    monkeypatch.setenv("LANGCHAIN_ENDPOINT", "https://api.smith.langchain.com")
    monkeypatch.setenv("LANGCHAIN_PROJECT", "legacy-project")
    monkeypatch.setenv("LANGCHAIN_TRACING_V2", "true")
    monkeypatch.setenv("LANGCHAIN_API_KEY", "lsv2_pt_legacy_ignored_key_12345")  # pragma: allowlist secret

    cfg = load_agent_config()

    assert cfg.llm_timeout_seconds == 120.0
    assert cfg.llm_max_retries == 2
    assert cfg.tool_timeout_seconds == 5.0
    assert cfg.tool_max_retries == 2
    assert cfg.max_tool_calls == 6
    assert cfg.max_repair_rounds == 2
    assert cfg.kb_relevance_threshold == 0.65
    assert cfg.compaction_turn_threshold == 30
    assert cfg.compaction_message_threshold == 40
    assert cfg.profile_retention_days == 30
    assert cfg.staff_hours is None
    assert cfg.pii_tracer_url == "http://oracle-vps-arm-1:8980"
    assert cfg.pii_tracer_timeout_seconds == 3.0
    assert cfg.langfuse_enabled is False
    assert cfg.langfuse_public_key is None
    assert cfg.langfuse_secret_key is None
    assert cfg.langfuse_host == "https://cloud.langfuse.com"
    assert not hasattr(cfg, "langsmith_endpoint")
    assert not hasattr(cfg, "langsmith_project")
    assert cfg.uc02_model is None
    assert validate_config_on_startup()[0] == cfg


def test_workspace_config_dir_empty_falls_back_to_default(monkeypatch, tmp_path):
    default_dir = config.DEFAULT_WORKSPACE_CONFIG_DIR.resolve()
    monkeypatch.delenv("WORKSPACE_CONFIG_DIR", raising=False)
    assert config.workspace_config_dir() == default_dir

    for blank in ("", "   "):
        monkeypatch.setenv("WORKSPACE_CONFIG_DIR", blank)
        assert config.workspace_config_dir() == default_dir

    monkeypatch.setenv("WORKSPACE_CONFIG_DIR", str(tmp_path))
    assert config.workspace_config_dir() == tmp_path.resolve()


def test_require_configured_workspace_accepts_dir_and_api_urls_without_scanning(monkeypatch, tmp_path):
    monkeypatch.setenv("WORKSPACE_CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("WORKSPACE_API_URLS", "env-only-shop=http://127.0.0.1:8009, other-ws=http://127.0.0.1:8010")
    (tmp_path / "dir-backed-shop").mkdir()
    # A plain file with a valid workspace name must not be treated as a workspace directory.
    (tmp_path / "file-not-dir").write_text("not a dir", encoding="utf-8")

    def _forbid_scan() -> list[str]:
        raise AssertionError("require_configured_workspace must not call configured_workspaces()")

    monkeypatch.setattr(config, "configured_workspaces", _forbid_scan)

    config.require_configured_workspace("dir-backed-shop")
    config.require_configured_workspace("env-only-shop")
    config.require_configured_workspace("other-ws")

    for bad_ws in (
        "unknown-workspace",
        "file-not-dir",
        "",
        "a",
        "../secrets",
        "Bad-Upper-Case",
        "has/slash",
    ):
        with pytest.raises(ConfigError):
            config.require_configured_workspace(bad_ws)


def test_require_configured_workspace_rejects_malformed_id_even_if_in_api_urls(monkeypatch, tmp_path):
    monkeypatch.setenv("WORKSPACE_CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("WORKSPACE_API_URLS", "../escape=http://127.0.0.1:8009,UPPER_WS=http://127.0.0.1:8010")

    for malformed in ("../escape", "UPPER_WS"):
        with pytest.raises(ConfigError):
            config.require_configured_workspace(malformed)
